"""Scrape the track list of a VK audio collection — ``/audios{owner}?section=all``.

Tracks only. The collection's **playlists are the `playlists` command's job**, reachable
with the same audios link (``playlists --audios-url https://vk.com/audios{owner}``); this
module used to scrape both, which made it impossible to ask for one without the other.

Snapshots go to ``pages/audios/{scope}/scrolls/`` and every recorded ``catalog.*`` response
to ``pages/audios/{scope}/api/capture.jsonl``.

Neither the bare ``/audios{id}`` URL nor ``?section=albums`` shows the collection — both
render VK's music home (recommendations). Only ``?section=all`` and ``?section=playlists``
are real.

Unlike the wall, this page **appends** as it scrolls rather than virtualizing, so the last
snapshot is a superset and the extractor reads newest-first with an early stop — the same
rule as the playlists listing (CLAUDE.md trap 6).
"""

import logging

from selenium import webdriver

from src.browser import drain_api_capture
from src.capture import append_capture
from src.config import Config
from src.helpers.io import list_snapshots, read_page
from src.models import Track
from src.parsers.apicapture import read_capture
from src.parsers.audios import (
    audio_pool,
    audios_total,
    collection_url,
    merge_tracks,
    parse_collection_rows,
)
from src.scrapers.common import open_music_page, scroll_loop

log = logging.getLogger(__name__)

# Music pages fetch everything through the catalog namespace: catalog.getAudio on load, and
# sibling catalog.* calls for each page of scroll. Matching the namespace rather than one
# method name is what keeps pagination captured. The `playlists` command imports this too,
# for the owner-based listing.
AUDIO_RECORDER_PATTERNS = ("catalog.", "audio.")


# ---------------------------------------------------------------------------
# Scrape phase: the track list
# ---------------------------------------------------------------------------


def scroll_audios(driver: webdriver.Chrome, config: Config, owner: str) -> None:
    """Scroll ?section=all, saving snapshots and every recorded catalog response."""
    capture_path = config.capture_path("audios")
    html = open_music_page(driver, collection_url(owner, "all"))

    expected = audios_total(html)
    if expected is not None:
        log.info("Collection reports %d tracks.", expected)
    else:
        # A user's own collection states no total; only community pages do. Without an
        # oracle the scroll simply runs to exhaustion.
        log.info("No track total on the page – scrolling until it stops growing.")

    append_capture(capture_path, drain_api_capture(driver))
    seen: set[str] = set()

    def _on_html(page: str) -> int:
        before = len(seen)
        append_capture(capture_path, drain_api_capture(driver))
        seen.update(track.id for track in parse_collection_rows(page) if track.id)
        return len(seen) - before

    stop_fn = (lambda: expected is not None and len(seen) >= expected) if expected else None

    log.info("Scrolling the collection…")
    scroll_loop(
        driver,
        config.scrolls_dir("audios"),
        config,
        _on_html,
        stop_fn=stop_fn,
        # A collection grows, and there is often no completeness oracle here, so a finalized
        # marker must not freeze this directory forever. Safe because `scroll_loop` keeps the
        # existing snapshots and numbers past them — this membership record is only ever
        # added to. It used to delete them first, so a re-run threw the collection away and
        # rebuilt it from whatever the new pass happened to reach.
        force=True,
    )
    append_capture(capture_path, drain_api_capture(driver))
    log.info("Collected %d tracks.", len(seen))


def extract_tracks_from_scrolls(config: Config) -> list[Track]:
    """Rendered tracks from the snapshots, newest-first with an early stop.

    The list appends rather than virtualizing, so the newest snapshot normally carries
    everything and reading the rest is wasted work.
    """
    snapshots = list_snapshots(config.scrolls_dir("audios"))
    if not snapshots:
        log.warning("No audio snapshots in %s", config.scrolls_dir("audios"))
        return []

    seen: dict[str, Track] = {}
    read = 0
    for snapshot in reversed(snapshots):
        read += 1
        before = len(seen)
        for track in parse_collection_rows(read_page(snapshot)):
            seen.setdefault(track.id, track)
        if seen and len(seen) == before:
            break

    log.info("Extracted %d tracks from %d of %d snapshots.", len(seen), read, len(snapshots))
    return list(seen.values())


# ---------------------------------------------------------------------------
# Parse phase
# ---------------------------------------------------------------------------


def parse_audios_from_pages(config: Config) -> tuple[list[Track], int | None]:
    """Merge the rendered collection with the captured API pool.

    The DOM decides membership; the API only fills in fields the rows cannot express.
    """
    rows = extract_tracks_from_scrolls(config)
    entries = list(read_capture(config.capture_path("audios")))
    pool = audio_pool(entries)

    merged = merge_tracks(rows, pool)
    enriched = sum(1 for track in merged if track.date is not None)
    log.info(
        "Merged %d tracks (%d enriched from %d captured audio objects).",
        len(merged),
        enriched,
        len(pool),
    )

    snapshots = list_snapshots(config.scrolls_dir("audios"))
    total = audios_total(read_page(snapshots[-1])) if snapshots else None

    return merged, total
