"""Scroll wall, download post pages, and parse posts with comments.

The wall scroll is a discovery step only: it saves snapshots, and the post ids are
re-read from those snapshots by ``extract_post_ids_from_scrolls``.  Everything after
that is keyed on the bare id, exactly as the playlists pipeline is keyed on
``{owner_id}_{playlist_id}``.
"""

import logging
import time
from collections.abc import Iterator
from pathlib import Path

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from src.config import Config
from src.helpers.io import (
    list_pages,
    list_snapshots,
    page_exists,
    page_stem,
    read_page,
)
from src.models import Post, Track
from src.parsers.playlists import (
    parse_playlist_tracks,
    playlist_id_from_stem,
    playlist_id_from_url,
    playlist_url,
    title_keys,
)
from src.parsers.posts import (
    parse_comments,
    parse_post_ids,
    parse_post_page,
    parse_posts_payload,
    post_url,
)
from src.parsers.prefetch import has_post_payload, wall_get_by_id
from src.scrapers.common import download_pages, navigate, scroll_loop
from src.scrapers.playlists import (
    download_playlists,
    extract_playlists_from_scrolls,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Browser wait helpers
# ---------------------------------------------------------------------------


def _wait_for_wall(driver: webdriver.Chrome) -> None:
    log.info("Waiting for post elements (up to 30 s)…")
    try:
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.CSS_SELECTOR, "div[data-post-id]")))
        log.info("Wall ready.")
    except TimeoutException:
        log.warning("No post elements found after 30 s – proceeding anyway.")


def _wait_for_comments(driver: webdriver.Chrome, timeout: float = 8) -> bool:
    try:
        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, '[data-testid="wall_comments_comment_root"]'))
        )
        return True
    except TimeoutException:
        return False


# ---------------------------------------------------------------------------
# Comment expansion helpers
# ---------------------------------------------------------------------------


def _click_show_more_comments(driver: webdriver.Chrome, pause: float) -> int:
    """Repeatedly click 'show next comments' until none remain. Returns clicks made."""
    clicked = 0
    seen: set[str] = set()

    while clicked < 50:
        btns = driver.find_elements(By.CSS_SELECTOR, '[data-testid="show_next_comments"]')
        if not btns:
            break

        btn_id = driver.execute_script("return arguments[0].outerHTML.substring(0, 80)", btns[0])
        if btn_id in seen:
            break

        seen.add(btn_id)

        try:
            driver.execute_script("arguments[0].scrollIntoView(true);", btns[0])
            btns[0].click()
            time.sleep(pause)
            clicked += 1
        except (
            ElementClickInterceptedException,
            ElementNotInteractableException,
            StaleElementReferenceException,
        ):
            break

    return clicked


def _click_collapsed_threads(driver: webdriver.Chrome, pause: float) -> int:
    """Click collapsed reply-thread indicators so inline replies are rendered."""
    clicked = 0
    attempted: set[str] = set()

    while clicked < 100:
        threads = driver.find_elements(By.CSS_SELECTOR, '[data-testid="wall_comments_layout_thread"]')
        expanded_one = False
        for thread in threads:
            if (fingerprint := thread.text[:60]) in attempted:
                continue

            inner = thread.find_elements(By.CSS_SELECTOR, '[data-testid="wall_comments_comment_root"]')
            if inner:
                attempted.add(fingerprint)
                continue

            attempted.add(fingerprint)

            try:
                driver.execute_script("arguments[0].scrollIntoView(true);", thread)
                thread.click()
                time.sleep(pause)
                clicked += 1
                expanded_one = True
                break
            except (
                ElementClickInterceptedException,
                ElementNotInteractableException,
                StaleElementReferenceException,
            ):
                continue

        if not expanded_one:
            break

    return clicked


# ---------------------------------------------------------------------------
# Phase 1: scroll wall
# ---------------------------------------------------------------------------


def scroll_wall(driver: webdriver.Chrome, config: Config) -> None:
    """Scroll the community wall, saving snapshots to scrolls_dir("posts").

    Discovery only — the ids are read back off disk by
    ``extract_post_ids_from_scrolls``, so an interrupted or already-finalized
    scroll needs no special handling here.
    """
    navigate(driver, f"https://vk.com/{config.community_slug}")
    _wait_for_wall(driver)

    seen: set[str] = set()

    def _on_html(html: str) -> int:
        before = len(seen)
        seen.update(parse_post_ids(html))
        return len(seen) - before

    _max_posts = config.max_posts
    stop_fn = (lambda: len(seen) >= _max_posts) if _max_posts is not None else None

    log.info("Starting infinite scroll…")
    scroll_loop(driver, config.scrolls_dir("posts"), config, _on_html, stop_fn=stop_fn)


def extract_post_ids_from_scrolls(config: Config) -> list[str]:
    """Return every post id found in the saved wall snapshots, first-seen order.

    Unlike the playlists page, the wall is virtualized: VK unmounts posts once they
    scroll out of view, so a snapshot holds only the handful on screen and no
    snapshot is a superset of its predecessors.  Every one has to be read.
    """
    snapshots = list_snapshots(config.scrolls_dir("posts"))
    if not snapshots:
        log.warning("No wall snapshots in %s", config.scrolls_dir("posts"))
        return []

    seen: dict[str, None] = {}
    for snapshot in snapshots:
        for post_id in parse_post_ids(read_page(snapshot)):
            seen.setdefault(post_id, None)

    log.info("Extracted %d post ids from %d snapshots.", len(seen), len(snapshots))
    return list(seen)


# ---------------------------------------------------------------------------
# Phase 3: download individual post pages
# ---------------------------------------------------------------------------


def post_html_path(post_id: str, config: Config) -> Path:
    """Cache path for a post page, keyed on "{owner_id}_{post_id}"."""
    return config.individual_pages_dir("posts") / f"wall{post_id}.html"


def _has_usable_post(path: Path) -> bool:
    """True only if the cached page actually holds a post payload.

    A page saved while VK served a captcha or error is ~27 KB of chrome with no
    prefetch cache; treating it as cached would keep it broken forever.
    """
    if not page_exists(path):
        return False
    try:
        return has_post_payload(read_page(path))
    except OSError:
        return False


def _expand_comments(config: Config):
    """Return an after_navigate hook that expands all comment threads on a post page."""

    def _after(driver: webdriver.Chrome) -> None:
        if not _wait_for_comments(driver, timeout=12):
            log.debug("No comment section – saving page as-is.")
            return
        try:
            WebDriverWait(driver, 2).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, '[data-testid="wall_comments_layout_thread"]'))
            )
        except TimeoutException:
            pass  # no threads to expand — the clicks below simply find nothing
        more = _click_show_more_comments(driver, config.comment_pause_sec)
        threads = _click_collapsed_threads(driver, config.comment_pause_sec)
        if more or threads:
            log.debug("Expanded: %d pages, %d threads", more, threads)

    return _after


def download_post_pages(
    driver: webdriver.Chrome, post_ids: list[str], config: Config, limit: int | None = None
) -> None:
    """Download and save HTML for every post, skipping cached files."""
    download_pages(
        driver,
        post_ids,
        get_url=post_url,
        get_path=lambda post_id: post_html_path(post_id, config),
        after_navigate=_expand_comments(config),
        config=config,
        label="post pages",
        limit=limit,
        is_cached=_has_usable_post,
    )


# ---------------------------------------------------------------------------
# Phase 4: download the playlist pages posts link to
# ---------------------------------------------------------------------------


def playlist_keys_from_pages(config: Config) -> list[str]:
    """Playlist ids ("{owner}_{id}") referenced by cached post pages, first-seen order.

    Reads only each page's embedded payload — no DOM parsing — so this stays cheap
    enough to run over the whole corpus before downloading.
    """
    keys: dict[str, None] = {}
    for page_path in list_pages(config.individual_pages_dir("posts")):
        for post in parse_posts_payload(wall_get_by_id(read_page(page_path)) or {}):
            for att in post.attachments:
                if att.type == "playlist" and (key := playlist_id_from_url(att.url)):
                    keys.setdefault(key, None)

    return list(keys)


def download_playlist_pages(driver: webdriver.Chrome, config: Config, limit: int | None = None) -> None:
    """Download the page of every playlist attached to a post.

    A post page prefetches only the first 3 tracks of an attached playlist, so the full
    track list has to come from the playlist's own page.  Complements the `playlists`
    command, which covers the community's own playlists — this also catches playlists
    owned by other communities, which that listing does not include.
    """
    keys = playlist_keys_from_pages(config)
    log.info("Found %d distinct playlists across cached post pages.", len(keys))
    download_playlists(driver, keys, config, limit=limit)


class PlaylistIndex:
    """Lookup of known playlists, by id and by normalized title.

    Built once per parse run from the cached playlist pages, with titles taken from the
    community playlists snapshots.  The title index exists for pre-2017 posts, whose album
    is attached as loose audio and carries no playlist id at all.
    """

    def __init__(self, config: Config) -> None:
        self.by_id: dict[str, list[Track]] = {}
        self.by_title: dict[str, str] = {}
        self.titles: dict[str, str] = {}
        self.covers: dict[str, str] = {}
        self.ambiguous: set[str] = set()

        for page_path in list_pages(config.playlists_cache_dir()):
            key = playlist_id_from_stem(page_stem(page_path))
            if not key:
                continue
            tracks = parse_playlist_tracks(read_page(page_path))
            if tracks:
                self.by_id[key] = tracks

        for key, playlist in extract_playlists_from_scrolls(config).items():
            # covers come from the listing rather than the playlist pages: the listing is
            # already being read here, and re-souping 2000 cached pages for one CSS
            # background costs far more than the 270x270 image is worth
            if playlist.image_url:
                self.covers[key] = playlist.image_url
            if not playlist.title:
                continue
            self.titles[key] = playlist.title
            for title_key in title_keys(playlist.title):
                if self.by_title.get(title_key, key) != key:
                    # two playlists normalise the same — refuse to guess between them
                    self.ambiguous.add(title_key)
                self.by_title[title_key] = key

        for title_key in self.ambiguous:
            self.by_title.pop(title_key, None)

        log.info(
            "Playlist index: %d with tracks, %d known titles (%d ambiguous keys dropped).",
            len(self.by_id),
            len(self.titles),
            len(self.ambiguous),
        )

    def lookup(self, playlist_key: str | None) -> list[Track]:
        return self.by_id.get(playlist_key, []) if playlist_key else []

    def lookup_by_title(self, title: str | None) -> tuple[str | None, list[Track]]:
        for title_key in title_keys(title):
            if (key := self.by_title.get(title_key)) and (tracks := self.by_id.get(key)):
                return key, tracks
        return None, []


def enrich_playlist_tracks(post: Post, index: PlaylistIndex) -> tuple[int, int]:
    """Fill in full track lists from the playlist index.

    Matches on the playlist id when the attachment has one, otherwise on the post's
    "artist - album" against the known playlists.  Tracks are only ever replaced by a *longer*
    list, so a bad match can never shrink good data.

    Returns (enriched_by_id, enriched_by_title).
    """
    by_id = by_title = 0

    for att in post.attachments:
        if att.type != "playlist":
            continue

        matched_by_title = False
        if key := playlist_id_from_url(att.url):
            tracks = index.lookup(key)
        elif post.artist and post.album:
            key, tracks = index.lookup_by_title(f"{post.artist} - {post.album}")
            matched_by_title = bool(key)
        else:
            continue

        # A pre-2017 album arrives as loose audio with no playlist object and therefore no
        # cover; the matched playlist is the only place its artwork exists.
        if key and not att.image_url:
            att.image_url = index.covers.get(key)

        if len(tracks) <= len(att.tracks):
            continue

        att.tracks = list(tracks)
        att.count = max(att.count or 0, len(tracks))
        if matched_by_title and key:
            att.url = playlist_url(key)
            by_title += 1
        else:
            by_id += 1

    return by_id, by_title


# ---------------------------------------------------------------------------
# Phase 5: parse posts from individual pages
# ---------------------------------------------------------------------------


def parse_posts_from_pages(config: Config) -> Iterator[Post]:
    """Generator: for each HTML in individual_pages_dir("posts"), parse post metadata + comments.

    Metadata comes from the page's own embedded API payload, with the page's DOM as a
    fallback (both inside ``parse_post_page``); the playlist track lists are filled in
    from the cached playlist pages, and the comments are DOM-parsed.

    The wall snapshots are deliberately not consulted: they are a discovery listing and
    a strictly worse source than the payload for every field.
    """
    pages = list_pages(config.individual_pages_dir("posts"))
    log.info("Parsing comments from %d individual pages…", len(pages))

    index = PlaylistIndex(config)
    skipped = enriched_by_id = enriched_by_title = 0
    unmatched: list[str] = []
    for page_path in pages:
        html = read_page(page_path)
        soup = BeautifulSoup(html, "lxml")

        comments = parse_comments(soup)

        post = parse_post_page(html)
        if post is None:
            skipped += 1
            log.warning(
                "No post payload in %s — page is likely a saved error page; "
                "re-run without --no-scraping to refetch it.",
                page_path.name,
            )
            continue

        by_id, by_title = enrich_playlist_tracks(post, index)
        enriched_by_id += by_id
        enriched_by_title += by_title
        if any(a.type == "playlist" and not a.tracks for a in post.attachments):
            unmatched.append(post.id)

        post.comment_list = comments
        post.comments_fetched = True

        # One line per page is 1582 lines that bury the enrichment summary below; the
        # per-page detail is a --verbose concern.
        total_c = sum(1 + len(c.replies) for c in comments)
        log.debug(
            "%s — %d comments (%d top-level, %d replies)",
            page_path.name,
            total_c,
            len(comments),
            total_c - len(comments),
        )

        yield post

    log.info(
        "Playlist enrichment: %d by id, %d by title, %d attachment(s) with no tracks.",
        enriched_by_id,
        enriched_by_title,
        len(unmatched),
    )
    if unmatched:
        log.info("Posts with an empty playlist: %s", ", ".join(unmatched[:20]))

    if skipped:
        log.warning("%d page(s) held no post payload and were skipped.", skipped)
