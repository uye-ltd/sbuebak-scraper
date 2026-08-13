"""Argument groups and run-time plumbing shared by every command.

The four scraping commands used to open, drive and close the browser with four copies of the
same code, and two of them carried a verbatim copy of the session-restart loop. That is what
`browser_session` and `run_with_session_retry` replace.
"""

import logging
from argparse import ArgumentParser, ArgumentTypeError, Namespace
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import InvalidSessionIdException

from src.browser import create_driver, wait_for_manual_login
from src.config import LOGIN_URL, Config, ConfigError
from src.parsers.audios import owner_from_url

log = logging.getLogger(__name__)

# How many times `run_with_session_retry` will reopen a dead browser before giving up.
MAX_SESSION_RESTARTS = 3

# How long a reused Chrome profile gets to prove it is already logged in to VK. Generous
# because page_load_strategy="none" returns before anything has rendered.
LOGIN_PROBE_SEC = 20.0


def add_owner_args(parser: ArgumentParser) -> None:
    """Flags naming whose music to scrape, shared by `audios` and `playlists`.

    Both commands take the same audios link — ``https://vk.com/audios79176324`` for a
    person, ``https://vk.com/audios-109302706`` for a community — and then scrape their own
    half of it: `audios` the tracks, `playlists` the playlists.
    """
    parser.add_argument(
        "--owner-id",
        default=None,
        metavar="ID",
        help="Collection owner; negative for a community (default: the logged-in user)",
    )
    parser.add_argument(
        "--audios-url",
        default=None,
        metavar="URL",
        help="Collection URL, e.g. https://vk.com/audios79176324 (owner is parsed out)",
    )


def window_size(value: str) -> tuple[int, int]:
    """``--window-size`` parser: "1440x900" → (1440, 900).

    Raises ArgumentTypeError rather than ConfigError so argparse reports it with the usage
    line, the way it does every other malformed flag.
    """
    width, _, height = value.lower().partition("x")
    if not width.isdigit() or not height.isdigit():
        raise ArgumentTypeError(f"expected WxH, e.g. 1440x900, got {value!r}")

    return int(width), int(height)


def owner_from_args(args: Namespace) -> str | None:
    """Owner id named by the flags, without a browser: --audios-url wins, else --owner-id.

    None means no owner was given — for `playlists` that selects the community catalog, for
    `audios` it means "ask the page whose collection this is", and for `status` it means the
    community layout rather than ``audios{owner}``. One copy because all three had their own.
    """
    if getattr(args, "audios_url", None) and (owner := owner_from_url(args.audios_url)):
        return owner
    owner_id = getattr(args, "owner_id", None)

    return str(owner_id) if owner_id else None


def add_scope_args(parser: ArgumentParser) -> None:
    """Flags naming *what* is scraped and *where* its output goes.

    Separate from `add_common_args` because `status` needs exactly these and none of the
    scraping knobs — it used to re-declare all four with its own help text.
    """
    parser.add_argument(
        "--community-slug",
        default="uyebark",
        metavar="SLUG",
        help="VK community slug (default: %(default)s)",
    )
    parser.add_argument(
        "--entity-name",
        default=None,
        metavar="NAME",
        help=(
            "Name the output directories data/NAME/ and pages/*/NAME/ instead of deriving "
            "them (default: the community slug, or audios{owner} for the audios command)"
        ),
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        metavar="DIR",
        help="Base data directory (default: %(default)s)",
    )
    parser.add_argument(
        "--pages-dir",
        type=Path,
        default=Path("pages"),
        metavar="DIR",
        help="Base pages directory (default: %(default)s)",
    )


def add_common_args(parser: ArgumentParser) -> None:
    add_scope_args(parser)
    parser.add_argument(
        "--gzip",
        action="store_true",
        help="Save pages as .html.gz",
    )
    parser.add_argument(
        "--no-scraping",
        action="store_true",
        help="Skip browser phases; parse from existing pages",
    )
    parser.add_argument(
        "--no-parsing",
        action="store_true",
        help="Skip parsing phases; only download pages",
    )
    parser.add_argument(
        "--no-images",
        action="store_true",
        help="Skip downloading the images the parsed records point at",
    )
    parser.add_argument(
        "--image-workers",
        type=int,
        default=8,
        metavar="N",
        help="Parallel image downloads (default: %(default)s)",
    )
    parser.add_argument(
        "--scroll-pause",
        type=float,
        default=4.0,
        metavar="SEC",
        help="Seconds between scrolls (default: %(default)s)",
    )
    parser.add_argument(
        "--max-unchanged",
        type=int,
        default=6,
        metavar="N",
        help="Stop after N scrolls with no new content (default: %(default)s)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Download at most N individual pages (default: no limit)",
    )
    parser.add_argument(
        "--chrome-profile",
        type=Path,
        default=None,
        metavar="DIR",
        help="Chrome user-data-dir to reuse (skips manual login if cookies are valid)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help=(
            "Run Chrome with no visible window. Only usable together with a "
            "--chrome-profile that is already logged in — there is no way to log in by hand"
        ),
    )
    parser.add_argument(
        "--window-size",
        type=window_size,
        default=Config.window_size,
        metavar="WxH",
        help="Browser window size, e.g. 1440x900 (default: %(default)s)",
    )


# ---------------------------------------------------------------------------
# Building a Config, and driving a browser with one
# ---------------------------------------------------------------------------


def config_from_args(args: Namespace, **overrides) -> Config:
    """The Config every scraping command builds, plus whatever that command adds.

    *overrides* carries the per-command fields — ``max_posts`` for `posts`,
    ``playlists_url`` for `playlists`, ``recorder_patterns`` where a non-default recorder
    is needed. Raises ConfigError for a directory name that would escape the output tree.
    """
    if args.headless and not args.chrome_profile:
        # There is no way to log in to an invisible browser, and VK needs a login for every
        # page phase — the run would stop at a prompt nobody can answer.
        raise ConfigError("--headless needs --chrome-profile: a logged-in profile to reuse.")

    return Config(
        community_slug=args.community_slug,
        entity_name=args.entity_name,
        base_pages_dir=args.pages_dir,
        base_data_dir=args.data_dir,
        scroll_pause_sec=args.scroll_pause,
        max_unchanged_scrolls=args.max_unchanged,
        gzip_pages=args.gzip,
        download_limit=args.limit,
        chrome_profile=args.chrome_profile,
        headless=args.headless,
        window_size=args.window_size,
        image_workers=args.image_workers,
        **overrides,
    )


class BrowserSession:
    """A logged-in Chrome that can be replaced in place when VK kills the session.

    ``driver`` is re-bound by `restart`, so callers must read it through the session rather
    than holding on to the object — that is the whole point of the indirection.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self.driver: webdriver.Chrome = self._open()

    def _open(self) -> webdriver.Chrome:
        driver = create_driver(self.config)
        # Only a reused profile can carry cookies; a fresh temporary one never will, so
        # probing it would just add dead wall-clock in front of an unavoidable prompt.
        wait_for_manual_login(driver, LOGIN_URL, probe_sec=LOGIN_PROBE_SEC if self.config.chrome_profile else 0)
        return driver

    def restart(self) -> None:
        log.warning("Browser session died — restarting…")
        self.close()
        self.driver = self._open()

    def close(self) -> None:
        # Quitting a driver whose browser is already gone raises; there is nothing to do
        # about it and nothing worth saying, so this is the one deliberately blind catch.
        try:
            self.driver.quit()
        except Exception:  # noqa: BLE001
            pass


@contextmanager
def browser_session(config: Config) -> Iterator[BrowserSession]:
    """Open a logged-in browser, and close it however the block ends.

    KeyboardInterrupt is *not* swallowed. Each command used to catch it here and then fall
    through to its parse phase, so Ctrl-C during a forty-minute scroll silently turned into
    "parse whatever exists" — which `--no-scraping` already expresses, on purpose.
    """
    session = BrowserSession(config)
    try:
        yield session
    finally:
        session.close()


def run_with_session_retry(
    session: BrowserSession,
    phase: Callable[[webdriver.Chrome], None],
    max_restarts: int = MAX_SESSION_RESTARTS,
) -> None:
    """Run *phase*, reopening the browser and retrying if VK kills the session.

    A download phase can run for hours; VK drops the connection well inside that. The
    phases are all resumable — they skip whatever is already cached — so a restart costs
    only the page that was in flight.

    Bounded on purpose: an unbounded loop meant a browser that could not be reopened at all
    (Chrome gone, profile locked, the window closed by hand) span forever, re-prompting for
    login on every pass. After *max_restarts* the exception is left to propagate — the run
    is resumable, so stopping loses nothing but the page in flight.
    """
    for restart in range(max_restarts + 1):
        try:
            phase(session.driver)
            return
        except InvalidSessionIdException:
            if restart >= max_restarts:
                log.error(
                    "Browser session died %d times in a row – giving up. "
                    "Re-run the same command to resume from what is already on disk.",
                    restart + 1,
                )
                raise
            session.restart()
