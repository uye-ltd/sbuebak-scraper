import json
import logging
from collections.abc import Sequence

from selenium import webdriver
from selenium.common.exceptions import (
    InvalidSessionIdException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait

from src.config import Config, ConfigError
from src.js import read_js

log = logging.getLogger(__name__)


def create_driver(config: Config) -> webdriver.Chrome:
    options = Options()

    if config.headless:
        options.add_argument("--headless=new")

    w, h = config.window_size
    options.add_argument(f"--window-size={w},{h}")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--lang=ru")

    if config.chrome_profile is not None:
        options.add_argument(f"--user-data-dir={config.chrome_profile}")

    # Reduce bot-detection signals
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument("--disable-blink-features=AutomationControlled")

    # "none" returns immediately after the request is sent, without waiting for
    # DOMContentLoaded or any resources. VK's React bootstrap alone takes ~20s
    # before DOMContentLoaded fires, so "eager" still blocks for that full time.
    # With "none" we wait only for the specific DOM elements we actually need
    # via explicit WebDriverWait calls in scraper.py.
    options.page_load_strategy = "none"

    driver = webdriver.Chrome(options=options)
    driver.implicitly_wait(config.implicit_wait_sec)

    # Patch navigator.webdriver to undefined
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"},
    )

    install_api_recorder(driver, config.recorder_patterns or MEMBER_METHODS)

    return driver


MEMBER_METHODS = ("getMembers",)


def recorder_source(patterns: Sequence[str] = MEMBER_METHODS) -> str:
    """The recorder JS with its match patterns baked in (exposed for probes/tests).

    The patterns go in as a JSON array and are matched as plain case-insensitive
    substrings. They were previously spliced in as a regex alternation, which bought
    nothing — every pattern was ``re.escape``d to a literal anyway — while carrying the
    hazard that a ``g`` flag would make ``.test()`` stateful and drop every other match.
    """
    return read_js("api_recorder").replace("__VK_CAPTURE_PATTERNS__", json.dumps(list(patterns)))


def install_api_recorder(driver: webdriver.Chrome, patterns: Sequence[str] = MEMBER_METHODS) -> None:
    """Record the API responses VK's own frontend receives, for the given method names.

    Some VK resources are API-only and are *not* embedded in the page: the member list
    past the first 40, and an audio collection past the first page, are both fetched by
    XHR as you scroll.  No access token is recoverable from the HTML, so we cannot issue
    those calls ourselves; instead we wrap ``fetch`` and ``XMLHttpRequest`` and keep every
    matching response the page receives.

    *patterns* are matched case-insensitively against the request URL **and** body — the
    body matters because VK batches several calls into one ``batch.call`` request whose
    URL names no method.

    Injected via ``Page.addScriptToEvaluateOnNewDocument`` so it runs before VK's own
    scripts and survives SPA navigation.  Drain the buffer with ``drain_api_capture``.
    """
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": recorder_source(patterns)})


def drain_api_capture(driver: webdriver.Chrome) -> list[dict]:
    """Remove and return everything buffered by the recorder.

    ``splice(0)`` is atomic, so responses arriving mid-drain are simply picked up by the
    next call — nothing is lost and nothing is returned twice.

    A page mid-navigation can refuse the script; that is worth a warning and no more.
    A *dead session* is not — returning an empty list there would let the scroll run on
    silently recording nothing, so it is left to propagate to the restart loop.
    """
    try:
        captured = driver.execute_script("return (window.__vkCapture || []).splice(0);")
    except InvalidSessionIdException:
        raise
    except WebDriverException:
        log.warning("Could not drain the API capture buffer.")
        return []

    return captured if isinstance(captured, list) else []


def is_logged_in(driver: webdriver.Chrome) -> bool:
    """True if VK considers this browser authenticated.

    ``window.vk.id`` is the logged-in user's own id; it is absent (or 0) for an anonymous
    visitor. The same oracle the `audios` command uses to work out whose collection to open.
    """
    try:
        return bool(driver.execute_script("return !!(window.vk && window.vk.id);"))
    except WebDriverException:
        return False


def wait_for_manual_login(driver: webdriver.Chrome, login_url: str, probe_sec: float = 0) -> None:
    """Navigate to VK and block until the browser is logged in.

    With *probe_sec* > 0 the session is given that long to prove itself already
    authenticated, and the prompt is skipped if it does. That is what makes
    ``--chrome-profile`` mean what its help says — before, a profile with perfectly valid
    cookies still stopped for a human, on the first run *and* on every mid-run session
    restart, which put unattended runs out of reach. The probe is only worth its wall-clock
    where there are cookies to find, so callers pass 0 for a throwaway profile.

    A negative or ambiguous probe always falls through to the prompt: nothing here decides
    the run is authenticated on its own.
    """
    driver.get(login_url)

    if probe_sec > 0:
        try:
            WebDriverWait(driver, probe_sec).until(lambda d: is_logged_in(d))
            log.info("Existing VK session detected – skipping the manual login prompt.")
            return
        except TimeoutException:
            log.info("No existing VK session found in %.0f s – asking for a manual login.", probe_sec)

    log.info("Browser opened. Please log in to VK manually.")

    print("Press ENTER here once you are logged in and see your feed… ", end="", flush=True)
    try:
        input()
    except EOFError:
        # No terminal to prompt on (cron, a pipe, CI). Say what to do rather than dying on a
        # bare EOFError traceback from deep inside the browser setup.
        raise ConfigError(
            "Manual VK login is required but there is no terminal to prompt on. "
            "Re-run with --chrome-profile pointing at a Chrome profile that is already "
            "logged in to VK."
        ) from None
    log.info("Login confirmed. Continuing.")
