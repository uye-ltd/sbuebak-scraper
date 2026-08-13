"""Shared scraping utilities."""

import logging
import random
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from selenium import webdriver
from selenium.common.exceptions import (
    InvalidSessionIdException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.support.ui import WebDriverWait

from src.config import Config
from src.helpers.io import (
    has_final_snapshot,
    list_snapshots,
    next_snapshot_index,
    page_exists,
    unfinalize_snapshots,
    write_page,
)
from src.js import read_js

log = logging.getLogger(__name__)
T = TypeVar("T")


def wait_for_music_page(driver: webdriver.Chrome, timeout: int = 90) -> bool:
    """Wait for a music page to actually render rows or playlist cells.

    ``page_load_strategy="none"`` means ``driver.get()`` proves nothing, and VK's React
    bootstrap on these pages runs for several seconds after ``readyState=complete``.
    """
    try:
        WebDriverWait(driver, timeout).until(lambda d: d.execute_script(read_js("music_ready")))
        return True
    except TimeoutException:
        log.warning("Music page still had no rows or cells after %d s.", timeout)
        return False


def navigate(driver: webdriver.Chrome, url: str) -> None:
    """``driver.get`` that tolerates the navigation timing out.

    With ``page_load_strategy="none"`` a timeout here means the *request* stalled, not
    that the page is unusable — the caller waits on real content afterwards either way.
    A dead session is a different matter and is left to propagate.
    """
    log.info("Navigating to %s", url)
    try:
        driver.get(url)
    except InvalidSessionIdException:
        raise
    except WebDriverException:
        log.warning("Page load timed out for %s – continuing.", url)


def open_music_page(driver: webdriver.Chrome, url: str) -> str:
    """Navigate to a music page and return its source once something has rendered.

    Shared by the audio collection scroll and the owner playlists scroll — both are
    ``/audios{owner}?section=…`` pages with the same bootstrap behaviour.
    """
    navigate(driver, url)
    wait_for_music_page(driver)

    return driver.page_source


def download_pages(
    driver: webdriver.Chrome,
    items: list[T],
    get_url: Callable[[T], str | None],
    get_path: Callable[[T], Path],
    after_navigate: Callable[[webdriver.Chrome], None] | None,
    config: Config,
    label: str = "pages",
    limit: int | None = None,
    is_cached: Callable[[Path], bool] = page_exists,
) -> None:
    """Generic individual-page downloader. Skips already-cached pages.

    *is_cached* decides what counts as already downloaded; pass a stricter predicate
    to re-fetch pages that exist on disk but hold no usable content.

    *limit* caps the number of pages actually **fetched**, applied after the cached ones
    are filtered out. Applying it before — as this used to — meant a re-run whose first
    N pages were already on disk downloaded nothing at all, while ``--limit N`` is
    documented as a pilot that fetches N pages.

    Raises InvalidSessionIdException on browser session death (caller handles restart).
    """
    eligible = [item for item in items if get_url(item)]
    to_download = [item for item in eligible if not is_cached(get_path(item))]
    if limit is not None:
        to_download = to_download[:limit]

    log.info(
        "Downloading %d %s (%d already cached, %d to fetch)…",
        len(eligible),
        label,
        len(eligible) - len(to_download),
        len(to_download),
    )

    for fetch_i, item in enumerate(to_download, start=1):
        path = get_path(item)
        url = get_url(item)
        log.info("[%d/%d] %s", fetch_i, len(to_download), url)
        try:
            driver.get(url)
        except InvalidSessionIdException:
            raise
        except WebDriverException:
            log.warning("Page load timed out for %s – saving partial.", url)
        if after_navigate is not None:
            after_navigate(driver)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_page(path, driver.page_source, config)

    if eligible:
        log.info("Done → %s/", get_path(eligible[0]).parent)


def scroll_loop(
    driver: webdriver.Chrome,
    scrolls_dir: Path,
    config: Config,
    on_html: Callable[[str], int],
    scroll_el: object = None,
    stop_fn: Callable[[], bool] | None = None,
    force: bool = False,
) -> None:
    """Generic infinite-scroll loop. Saves snapshots, calls on_html(html)->new_count each step.

    Skips entirely if a finalized scroll marker (scroll_*_final.*) already exists,
    unless *force* is set — the subscribers and audios pipelines have to be able to scroll
    a directory again, the first because its real record is the API capture log, the second
    because a collection grows and a re-run is how new tracks are picked up.

    **Snapshots are never deleted.** They are the only record of what a virtualized page
    ever showed, so an interrupted scroll resumes by numbering past what is already there
    rather than starting from scratch — a Ctrl-C used to cost the entire scroll (431
    snapshots, ~40 minutes, on the uyebark wall). Every extractor dedupes by id, so the
    overlap between the old snapshots and the new pass is harmless.

    Renames the last snapshot to scroll_*_final.* on clean completion.
    """
    if scrolls_dir.exists():
        if has_final_snapshot(scrolls_dir):
            if not force:
                log.info("Scrolls already finalized in %s – skipping.", scrolls_dir)
                return
            # Clear the "complete" marker, keep the snapshot it was attached to.
            log.info("Re-scrolling %s despite the finalized marker (force).", scrolls_dir)
            unfinalize_snapshots(scrolls_dir)

    scroll_index = next_snapshot_index(scrolls_dir)
    if scroll_index:
        log.info(
            "Resuming in %s: %d snapshot(s) already there, continuing at scroll_%04d.",
            scrolls_dir,
            len(list_snapshots(scrolls_dir)),
            scroll_index,
        )
    first_index = scroll_index
    no_new_at_bottom = 0

    while True:
        html = driver.page_source
        write_page(scrolls_dir / f"scroll_{scroll_index:04d}.html", html, config)
        new_count = on_html(html)

        if stop_fn is not None and stop_fn():
            log.info("Stop condition met. Stopping.")
            break

        if scroll_el is not None:
            at_bottom: bool = driver.execute_script(
                "return arguments[0].scrollTop + arguments[0].clientHeight >= arguments[0].scrollHeight - 50;",
                scroll_el,
            )
        else:
            at_bottom = driver.execute_script(
                "return (window.scrollY + window.innerHeight) >= (document.body.scrollHeight - 200);"
            )

        log.info("Scroll %d: +%d%s", scroll_index, new_count, " [bottom]" if at_bottom else "")

        # Both conditions have to hold, as --max-unchanged advertises: at the bottom *and*
        # bringing nothing new. Counting bottom-hits alone would end a scroll that is still
        # yielding items, because the loop moves 3-4 viewports a step and can arrive back at
        # the bottom before VK has appended the next page — silent truncation, indis-
        # tinguishable from a complete scrape.
        if at_bottom and not new_count:
            no_new_at_bottom += 1
            if no_new_at_bottom >= config.max_unchanged_scrolls:
                log.info("Page end detected. Stopping.")
                break
            time.sleep(config.scroll_pause_sec + random.uniform(0, 1.0))
        else:
            no_new_at_bottom = 0

        if scroll_el is not None:
            driver.execute_script("arguments[0].scrollTop += arguments[0].clientHeight * 3;", scroll_el)
        else:
            driver.execute_script("window.scrollBy(0, window.innerHeight * 4);")

        time.sleep(config.scroll_pause_sec + random.uniform(0, 1.0))
        scroll_index += 1

    # Mark last snapshot as finalized
    ext = ".html.gz" if config.gzip_pages else ".html"
    last = scrolls_dir / f"scroll_{scroll_index:04d}{ext}"
    if last.exists():
        last.rename(scrolls_dir / f"scroll_{scroll_index:04d}_final{ext}")

    log.info("Scroll done. %d snapshots saved this pass.", scroll_index - first_index + 1)
