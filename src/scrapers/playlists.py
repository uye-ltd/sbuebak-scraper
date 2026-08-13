"""Scroll the community playlists page, download playlist pages, parse track lists.

The playlists page lives at an opaque per-community URL (see ``Config.resolve_playlists_url``)
and lists playlists as ``MusicPlaylistItem_Cell`` elements carrying
``data-id="{owner_id}_{playlist_id}"``. It appends ~20 more items per scroll.

Each playlist's own page is then downloaded: a page renders only 5 track rows until
"Показать все" is clicked, and VK fetches the rows by XHR rather than prefetching them,
so the tracks can only be read from the expanded DOM.
"""

import logging
import time
from collections.abc import Iterable
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import (
    ElementNotInteractableException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from src.browser import drain_api_capture
from src.capture import append_capture
from src.config import Config
from src.helpers.io import list_pages, list_snapshots, page_exists, page_stem, read_page
from src.models import Playlist
from src.parsers.audios import collection_url, playlists_total
from src.parsers.playlists import (
    is_complete_playlist_page,
    parse_playlist_page,
    parse_playlists_page,
    playlist_id_from_stem,
    playlist_page_state,
)
from src.scrapers.common import download_pages, navigate, open_music_page, scroll_loop

log = logging.getLogger(__name__)

_TRACK_ROW = '[data-testid="MusicTrackRow"]'
_EXPAND_BUTTON = '[data-testid="audiolistitems-expandbutton"]'
_PLAYLIST_ITEM = '[data-testid="MusicPlaylistItem_Cell"]'
_EMPTY_TRACKS = '[data-testid="musicplaylisttracks-emptyactionbutton"]'
_UNAVAILABLE = '[data-testid="MusicPlaylistPage_Fallback_AccessDenied"]'


# ---------------------------------------------------------------------------
# Playlist page cache — shared by the `playlists` and `posts` commands
# ---------------------------------------------------------------------------


def playlist_html_path(playlist_key: str, config: Config) -> Path:
    """Cache path for a playlist page, keyed on "{owner_id}_{playlist_id}".

    The access_key is deliberately excluded: the playlists page and a post attachment can
    carry different keys for the same playlist, which would otherwise download it twice.
    """
    return config.playlists_cache_dir() / f"music_playlist_{playlist_key}.html"


def has_playlist_tracks(path: Path) -> bool:
    """True only if the cached page holds a *complete* track list.

    Three states must be re-fetched, so none counts as cached: a page saved before the
    rows rendered, one saved before "Показать все" took effect (a truncated 5-row list),
    and one showing VK's "playlist unavailable" fallback — that one is cheap to retry and
    caching a momentary fallback would drop a real tracklist silently.  A genuinely empty
    playlist *is* complete — see ``playlist_page_state``.
    """
    if not page_exists(path):
        return False
    try:
        return is_complete_playlist_page(read_page(path))
    except OSError:
        return False


def expand_playlist(config: Config):
    """Return an after_navigate hook that renders a playlist's full track list.

    Required, not optional: the driver uses ``page_load_strategy="none"``, so without
    an explicit wait ``driver.page_source`` returns the *previous* page.
    """

    pause = config.expand_pause_sec

    def _count_rows(driver: webdriver.Chrome) -> int:
        return len(driver.find_elements(By.CSS_SELECTOR, _TRACK_ROW))

    def _after(driver: webdriver.Chrome) -> None:
        # Three outcomes are terminal and all three have to be waited for together, or the
        # two that render no rows burn the full timeout before being recognised: the rows
        # themselves, VK's empty-playlist placeholder (0 tracks is a legitimate answer),
        # and its "playlist unavailable" fallback.
        try:
            WebDriverWait(driver, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, f"{_TRACK_ROW}, {_EMPTY_TRACKS}, {_UNAVAILABLE}"))
            )
        except TimeoutException:
            log.warning("No tracks, empty marker or unavailable notice appeared on %s", driver.current_url)
            return

        # Deleted, or belonging to an account we cannot see. Warned rather than logged
        # quietly because the playlist was listed as existing, and the resulting record
        # will have no title and no tracks.
        if notice := driver.find_elements(By.CSS_SELECTOR, _UNAVAILABLE):
            log.warning(
                "Playlist unavailable — %s: %s",
                " ".join(notice[0].text.split()) or "no explanation given",
                driver.current_url,
            )
            return

        if not driver.find_elements(By.CSS_SELECTOR, _TRACK_ROW):
            log.info("Playlist is empty (0 tracks): %s", driver.current_url)
            return

        # Click "Показать все", then wait on an actual signal — the button going away
        # or the row count growing.  Sleeping a fixed interval is not enough: the
        # expansion regularly takes longer than a few seconds, and a page saved early
        # keeps exactly 5 rows while looking perfectly valid.
        before = _count_rows(driver)
        buttons = driver.find_elements(By.CSS_SELECTOR, _EXPAND_BUTTON)
        for button in buttons:
            try:
                driver.execute_script("arguments[0].scrollIntoView(true);", button)
                driver.execute_script("arguments[0].click();", button)
            except (ElementNotInteractableException, StaleElementReferenceException):
                # the list re-rendered under us; the next iteration re-reads it
                continue

        if buttons:
            try:
                WebDriverWait(driver, 30).until(
                    lambda d: (_count_rows(d) > before or not d.find_elements(By.CSS_SELECTOR, _EXPAND_BUTTON))
                )
            except TimeoutException:
                log.warning("Track list did not expand on %s", driver.current_url)

        # Long lists keep appending as they render; wait for the count to settle.
        previous, stable = -1, 0
        for _ in range(60):
            rows = _count_rows(driver)
            if rows == previous:
                stable += 1
                if stable >= 3:
                    break
            else:
                stable = 0
            previous = rows
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(pause)

        if driver.find_elements(By.CSS_SELECTOR, _EXPAND_BUTTON):
            log.warning("Saving %s still collapsed — it will be retried.", driver.current_url)

    return _after


def download_playlists(
    driver: webdriver.Chrome,
    playlist_keys: list[str],
    config: Config,
    limit: int | None = None,
    access_keys: dict[str, str] | None = None,
) -> None:
    """Download each playlist's page, expanding its track list before saving.

    ``access_keys`` supplies the ``_{access_key}`` suffix for playlists that need one —
    optional for public community playlists, but a private or followed playlist in a
    personal collection will not open without it. It affects the URL only: the cache path
    stays access-key-free so one playlist is still one file (see ``playlist_html_path``).
    """
    keys = access_keys or {}

    def _url(key: str) -> str:
        suffix = f"_{keys[key]}" if key in keys else ""
        return f"https://vk.com/music/playlist/{key}{suffix}"

    download_pages(
        driver,
        playlist_keys,
        get_url=_url,
        get_path=lambda key: playlist_html_path(key, config),
        after_navigate=expand_playlist(config),
        config=config,
        label="playlist pages",
        limit=limit,
        is_cached=has_playlist_tracks,
    )


# ---------------------------------------------------------------------------
# Phase 1: scroll a listing. Two sources, two snapshot directories.
# ---------------------------------------------------------------------------


def owner_scrolls_dir(config: Config, owner: str) -> Path:
    """Snapshots of an owner's ``?section=playlists`` listing.

    Deliberately *not* ``config.scrolls_dir("playlists")``: that holds the community
    catalog listing for the same scope, and both sources save byte-similar
    ``MusicPlaylistItem_Cell`` snapshots. Sharing one directory means whichever source ran
    first leaves a ``scroll_*_final`` marker, the other skips its scroll entirely, and the
    parse then reports the wrong listing with no error at all.
    """
    return config.scrolls_dir("playlists").parent / f"scrolls_audios{owner}"


def scroll_owner_playlists(driver: webdriver.Chrome, config: Config, owner: str) -> list[Playlist]:
    """Scroll ``/audios{owner}?section=playlists``, saving snapshots of the listing.

    Works for a person (``79176324``) or a community (``-109302706``) alike. The recorded
    ``catalog.*`` responses go to the capture log because they are the only source of each
    playlist's ``access_key``, which a private playlist needs in its page URL.
    """
    capture_path = config.capture_path("playlists")
    html = open_music_page(driver, collection_url(owner, "playlists"))

    expected = playlists_total(html)
    if expected is not None:
        log.info("Listing reports %d playlists.", expected)
    else:
        log.info("No playlist total on the page – scrolling until it stops growing.")

    append_capture(capture_path, drain_api_capture(driver))
    seen: dict[str, Playlist] = {}

    def _on_html(page: str) -> int:
        before = len(seen)
        append_capture(capture_path, drain_api_capture(driver))
        for playlist in parse_playlists_page(page):
            seen.setdefault(playlist.id, playlist)
        return len(seen) - before

    stop_fn = (lambda: expected is not None and len(seen) >= expected) if expected else None

    log.info("Scrolling the playlists listing of %s…", owner)
    scroll_loop(
        driver,
        owner_scrolls_dir(config, owner),
        config,
        _on_html,
        stop_fn=stop_fn,
        # the capture log and the newest snapshot are the record, as for the collection
        force=True,
    )
    append_capture(capture_path, drain_api_capture(driver))

    if not seen:
        seen.update(extract_playlists_from_scrolls(config, owner_scrolls_dir(config, owner)))

    # A short listing looks exactly like a complete one, so say it plainly. Measured on
    # owner 79176324: the section header claims 365 while the listing stalls at 22.
    if expected is not None and len(seen) < expected:
        log.warning(
            "INCOMPLETE: listed %d of the %d playlists the page reports for %s.",
            len(seen),
            expected,
            owner,
        )
    else:
        log.info("Listing holds %d playlists.", len(seen))

    return list(seen.values())


def scrape_playlists(driver: webdriver.Chrome, config: Config) -> list[Playlist]:
    """Scroll the community catalog playlists page, saving snapshots; return what it lists."""
    playlists_url = config.resolve_playlists_url()
    if not playlists_url:
        log.error(
            "No playlists URL for community %r. Pass --playlists-url with the community's "
            "https://vk.com/music/catalog/... address.",
            config.community_slug,
        )
        return []

    navigate(driver, playlists_url)

    try:
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.CSS_SELECTOR, _PLAYLIST_ITEM)))
    except TimeoutException:
        log.warning("No playlist items found after 30 s – proceeding anyway.")

    seen: dict[str, Playlist] = {}

    def _on_html(html: str) -> int:
        new = 0
        for playlist in parse_playlists_page(html):
            if playlist.id not in seen:
                seen[playlist.id] = playlist
                new += 1
        return new

    log.info("Starting playlists scroll…")
    scroll_loop(driver, config.scrolls_dir("playlists"), config, _on_html)

    if not seen:
        # scroll_loop was skipped (already finalized) — read the saved snapshots
        log.info("Parsing playlists from existing snapshots…")
        seen.update(extract_playlists_from_scrolls(config))

    log.info("Playlists page lists %d playlists.", len(seen))
    return list(seen.values())


def extract_playlists_from_scrolls(config: Config, scrolls_dir: Path | None = None) -> dict[str, Playlist]:
    """Return every playlist found in the saved playlists snapshots, keyed by id.

    Read newest-first and stop as soon as a snapshot adds nothing: this page appends
    to the DOM instead of virtualizing it, so each snapshot is a superset of the one
    before and the last one alone normally carries the whole listing.  (The wall does
    *not* work this way — see ``extract_post_ids_from_scrolls``.)

    *scrolls_dir* selects which listing to read; it defaults to the community catalog's.
    The owner-based listing keeps its snapshots elsewhere (``owner_scrolls_dir``) because
    both sources produce ``MusicPlaylistItem_Cell`` snapshots under the same scope, and
    mixing them in one directory means the finalized marker of whichever ran first makes
    the other skip its scroll and silently parse the wrong listing.
    """
    directory = scrolls_dir or config.scrolls_dir("playlists")
    snapshots = list_snapshots(directory)
    if not snapshots:
        log.warning("No playlists snapshots in %s", directory)
        return {}

    seen: dict[str, Playlist] = {}
    read = 0
    for snapshot in reversed(snapshots):
        read += 1
        before = len(seen)
        for playlist in parse_playlists_page(read_page(snapshot)):
            seen.setdefault(playlist.id, playlist)
        if seen and len(seen) == before:
            break

    log.info("Extracted %d playlists from %d of %d snapshots.", len(seen), read, len(snapshots))
    return seen


# ---------------------------------------------------------------------------
# Phase 3: parse the downloaded playlist pages
# ---------------------------------------------------------------------------


def parse_playlists_from_pages(
    config: Config,
    listed_playlists: dict[str, Playlist] | None = None,
    keys: Iterable[str] | None = None,
) -> list[Playlist]:
    """Parse cached playlist pages into Playlists, titles merged from the listing.

    Pass ``listed_playlists`` to reuse an already-extracted listing instead of reading
    the snapshots a second time.

    ``keys`` restricts the result to those playlist keys. The page cache is **shared** by
    every command (see ``Config.playlists_cache_dir``), so a caller that wants only *its*
    playlists — an audio collection's albums, say — must say so, or it gets the whole
    catalogue of whatever else has been scraped.
    """
    if listed_playlists is None:
        listed_playlists = extract_playlists_from_scrolls(config)

    wanted = set(keys) if keys is not None else None

    records: list[Playlist] = []
    unavailable = 0
    for page_path in list_pages(config.playlists_cache_dir()):
        playlist_key = playlist_id_from_stem(page_stem(page_path))
        if not playlist_key:
            continue
        if wanted is not None and playlist_key not in wanted:
            continue

        html = read_page(page_path)
        record = parse_playlist_page(html, playlist_key)

        # the playlists page is the better source for title/author
        if (listed := listed_playlists.get(playlist_key)) is not None:
            record.title = listed.title or record.title
            record.author = listed.author
            # both render the cover at 270x270; the listing is the fallback for a page
            # saved before the cover mounted
            record.image_url = record.image_url or listed.image_url

        # "no tracks" has four causes and they are not equally benign, so name the one
        # that applies. Only reached for the handful of pages with no rows, so the extra
        # pass costs nothing at 2000 pages.
        if not record.tracks:
            state = playlist_page_state(html)
            if state == "unavailable":
                log.warning("Playlist %s is unavailable (deleted or private).", playlist_key)
                unavailable += 1
            elif state == "empty":
                log.info("Playlist %s is empty (0 tracks).", playlist_key)
            else:
                log.warning(
                    "Playlist %s has no tracks and its page is %s — it will be re-fetched.",
                    playlist_key,
                    state,
                )

        records.append(record)

    log.info(
        "Parsed %d playlist records%s.",
        len(records),
        f" ({unavailable} unavailable)" if unavailable else "",
    )
    return records
