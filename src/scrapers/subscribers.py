"""Collect VK community members by recording the site's own ``groups.getMembers`` calls.

The community page embeds only the *first* page of members in its prefetch cache; the
followers modal fetches the rest by XHR as it is scrolled.  No access token is
recoverable from the page, so we cannot issue those calls ourselves — instead
``browser.install_api_recorder`` wraps ``fetch``/``XMLHttpRequest`` and we scroll the
modal to make the page fetch every page of members on our behalf.

The record on disk is ``pages/subscribers/{slug}/api/capture.jsonl``, one JSON object per
recorded response, appended as the scroll progresses.  The HTML snapshots ``scroll_loop``
writes alongside it are kept only as a debugging artefact and a degraded DOM fallback —
unlike the wall, they are *not* the authoritative record here.

There are no individual profile pages: everything in the ``Subscriber`` model comes from
the API items, so there is nothing to download per member.
"""

import logging

from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from src.browser import drain_api_capture
from src.capture import SEED_URL, append_capture, load_captured_members
from src.config import Config
from src.helpers.io import list_snapshots, read_page
from src.js import read_js
from src.models import Subscriber
from src.parsers.subscribers import (
    members_count,
    parse_members_capture,
    parse_members_payload,
    parse_subscribers_page,
    subscriber_from_api_item,
)
from src.scrapers.common import navigate, scroll_loop

log = logging.getLogger(__name__)


def _seed_entries(html: str) -> list[dict]:
    """Wrap the page's prefetched members as capture entries, if it has any."""
    members, count = parse_members_payload(html)
    if not members:
        return []

    return [
        {
            "url": SEED_URL,
            "body": "",
            "response": {
                "count": count,
                "items": [
                    {
                        "id": sub.id,
                        "domain": sub.domain,
                        "first_name": sub.first_name,
                        "last_name": sub.last_name,
                        "is_closed": sub.is_closed,
                        "can_access_closed": sub.can_access_closed,
                        "photo_200": sub.photo,
                    }
                    for sub in members
                ],
            },
        }
    ]


# ---------------------------------------------------------------------------
# Scrape phase
# ---------------------------------------------------------------------------


def _open_followers_modal(driver: webdriver.Chrome) -> None:
    """Click the followers widget on the community page to open the members modal."""
    try:
        button = WebDriverWait(driver, 20).until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, "[data-testid='group-followers'] [role='button']"))
        )
        driver.execute_script("arguments[0].click();", button)
    except TimeoutException:
        log.warning("Could not click the group-followers widget – proceeding anyway.")


def _wait_for_capture(driver: webdriver.Chrome, timeout: int = 20) -> bool:
    """Wait for the modal to fetch a members page.

    Keyed on the capture buffer rather than on a DOM selector: VK's class names are
    generated hashes and the modal's testids are not stable enough to gate on.
    """
    try:
        WebDriverWait(driver, timeout).until(
            lambda d: d.execute_script("return (window.__vkCapture || []).length > 0;")
        )
        return True
    except TimeoutException:
        log.warning("No members API response seen within %d s.", timeout)
        return False


def scroll_subscribers(driver: webdriver.Chrome, config: Config) -> None:
    """Scroll the members modal, appending every recorded members response to disk."""
    capture_path = config.capture_path("subscribers")

    navigate(driver, f"https://vk.com/{config.community_slug}")

    # page_load_strategy="none" returns from get() before anything has loaded, and VK's
    # React bootstrap takes ~20 s, so wait for the two things actually needed: the prefetch
    # blob (read below for members_count) and the widget that opens the modal. Waiting on
    # only one of them reads page_source while the document tail is still arriving.
    try:
        WebDriverWait(driver, 90).until(lambda d: d.execute_script(read_js("community_page_ready")))
    except TimeoutException:
        log.warning("Community page was still loading after 90 s – results may be incomplete.")

    # The page's own prefetch gives the authoritative total and the first 40 members free.
    html = driver.page_source
    expected = members_count(html)
    if expected is not None:
        log.info("Community reports %d members.", expected)
    else:
        log.warning("Could not read members_count from the page – completeness unknown.")

    seen: dict[str, Subscriber] = {sub.key: sub for sub in load_captured_members(config)[0]}
    if seen:
        log.info("%d members already in %s.", len(seen), capture_path)

    # Only seed once: re-appending the same 40 members on every run would grow the log
    # without adding anything, since a later run's capture already contains them.
    seed = _seed_entries(html) if not seen else []
    if seed:
        append_capture(capture_path, seed)
        for item in seed[0]["response"]["items"]:
            sub = subscriber_from_api_item(item)
            if sub is not None:
                seen.setdefault(sub.key, sub)
        log.info("Seeded %d members from the page payload.", len(seen))

    if expected is not None and len(seen) >= expected:
        log.info("Capture already complete (%d/%d) – skipping the scroll.", len(seen), expected)
        return

    _open_followers_modal(driver)
    _wait_for_capture(driver)

    scroll_el = driver.execute_script(read_js("modal_scroll_host"))
    if scroll_el is None:
        log.warning("Modal scroll container not found – scrolling the window instead.")

    def _on_html(_html: str) -> int:
        # The snapshot HTML is irrelevant here — the members arrive over the wire, and the
        # recorder has them. scroll_loop only needs the count of newly-seen members.
        before = len(seen)

        entries = drain_api_capture(driver)
        append_capture(capture_path, entries)
        members, _ = parse_members_capture(entries)
        for sub in members:
            seen.setdefault(sub.key, sub)

        return len(seen) - before

    stop_fn = (lambda: len(seen) >= expected) if expected is not None else None

    log.info("Scrolling the members modal…")
    scroll_loop(
        driver,
        config.scrolls_dir("subscribers"),
        config,
        _on_html,
        scroll_el=scroll_el,
        stop_fn=stop_fn,
        # The capture log, not the snapshots, is this pipeline's record — a finalized
        # scroll that nonetheless left the capture short has to be redone.
        force=True,
    )

    # scroll_loop grabs page_source before its final callback, so drain once more.
    append_capture(capture_path, drain_api_capture(driver))

    total = len(load_captured_members(config)[0])
    if expected is not None and total < expected:
        log.warning("Captured only %d of %d members.", total, expected)
    else:
        log.info("Captured %d members.", total)


# ---------------------------------------------------------------------------
# Parse phase
# ---------------------------------------------------------------------------


def parse_subscribers_from_capture(config: Config) -> tuple[list[Subscriber], int | None]:
    """Members from the capture log, falling back to DOM-parsing the scroll snapshots.

    The fallback yields names and URLs only — it exists for the case where VK changes its
    network layer and nothing is recorded, not as an equal alternative.
    """
    subscribers, total = load_captured_members(config)
    if subscribers:
        log.info("Parsed %d members from %s.", len(subscribers), config.capture_path("subscribers"))
        return subscribers, total

    snapshots = list_snapshots(config.scrolls_dir("subscribers"))
    if not snapshots:
        return [], None

    log.warning(
        "Capture log empty – falling back to DOM-parsing %d snapshot(s); records will have no ids.",
        len(snapshots),
    )
    seen: dict[str, Subscriber] = {}
    for snapshot in snapshots:
        for sub in parse_subscribers_page(read_page(snapshot)):
            seen.setdefault(sub.key, sub)

    return list(seen.values()), None
