from dataclasses import dataclass, field
from pathlib import Path

# Playlists-page tokens are per-community and opaque — there is no way to build one from
# a slug, so known ones are recorded here and anything else comes from --playlists-url.
KNOWN_PLAYLISTS_URLS = {
    "uyebark": (
        "https://vk.com/music/catalog/PUlQVA8GR0R3W0tMF1MZCTMbNgZZVRIKLxgdBRcYSV5kUURH"
        "BQ1YVnRcWUAZFl5EfEkOBFpBG0RqSV1UDwVHRHdeS0wEGElUcElTWwQEUlV2WV5GA0k"
    ),
}


LOGIN_URL = "https://vk.com/login"


class ConfigError(ValueError):
    """A problem with what the user asked for, not a bug — reported as exit 2, no traceback.

    Narrow on purpose. ``main`` used to catch bare ``ValueError``, which meant an ``int()``
    failing deep inside a parser forty minutes into a run was presented to the user as a
    mistyped flag.
    """


def check_dir_name(label: str, value: str | None) -> None:
    """Reject a name that would not stay put as a single directory.

    ``scope`` and ``entity_name`` are interpolated straight into paths under ``pages/`` and
    ``data/``, and both can originate in user input (``--entity-name``, and ``--owner-id``
    by way of ``audios{owner}``), so a separator or a ``..`` would write outside the tree
    the run was pointed at.
    """
    if value is None:
        return
    if not value.strip() or value in (".", "..") or value != Path(value).name:
        raise ConfigError(f"{label} must be a single directory name, got {value!r}")


@dataclass
class Config:
    community_slug: str = "uyebark"
    base_pages_dir: Path = field(default_factory=lambda: Path("pages"))
    base_data_dir: Path = field(default_factory=lambda: Path("data"))

    scroll_pause_sec: float = 4.0
    max_unchanged_scrolls: int = 6
    # Pause after each click that expands a comment thread (`posts`). Matches the
    # --comment-pause default; the two used to disagree (0.8 here, 1.5 on the flag).
    comment_pause_sec: float = 1.5
    # Pause between the scroll-and-recount steps that settle a long playlist tracklist.
    # Its own field because it is not a comment pause: `expand_playlist` used to borrow
    # comment_pause_sec, so tuning one silently retimed the other.
    expand_pause_sec: float = 1.0
    max_posts: int | None = None
    gzip_pages: bool = False
    headless: bool = False
    window_size: tuple[int, int] = (1440, 900)
    implicit_wait_sec: int = 0
    download_limit: int | None = None
    chrome_profile: Path | None = None
    playlists_url: str | None = None

    # Image downloading (see src/images.py). Images are fetched over plain HTTP, not
    # through the browser, so these apply equally to a --no-scraping re-run.
    image_workers: int = 8
    image_timeout_sec: float = 30.0
    image_retries: int = 3

    # Scrapes that are not community-scoped set this instead — e.g. "audios79176324" for a
    # personal audio collection. Every path below keys on `scope_key`, so leaving it None
    # keeps the community-slug layout exactly as it was.
    scope: str | None = None

    # --entity-name: what the output directories are called, decoupled from *what* is being
    # scraped. Overrides both of the above, and unlike `scope` it also moves the playlist
    # page cache, so a run under a given name keeps everything it produces in one place.
    entity_name: str | None = None

    # API method names the browser-side recorder should keep (see browser.install_api_recorder).
    # None → the members default. The recorder is installed once per driver, so this has to be
    # decided before create_driver rather than switched later.
    recorder_patterns: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        check_dir_name("--entity-name", self.entity_name)
        check_dir_name("scope", self.scope)

    @property
    def scope_key(self) -> str:
        """Directory key for this scrape: --entity-name, else the scope, else the slug."""
        return self.entity_name or self.scope or self.community_slug

    def resolve_playlists_url(self) -> str | None:
        """URL of the community's playlists ("Плейлисты") page.

        The page lives behind an opaque per-community token that cannot be derived
        from the slug, so it is either passed via --playlists-url or looked up among the
        known defaults below.
        """
        url = self.playlists_url or KNOWN_PLAYLISTS_URLS.get(self.community_slug)
        # the token is domain-agnostic; keep vk.com so page slugs stay consistent
        return url.replace("//vk.ru/", "//vk.com/") if url else None

    def scrolls_dir(self, name: str) -> Path:
        return self.base_pages_dir / name / self.scope_key / "scrolls"

    def individual_pages_dir(self, name: str) -> Path:
        return self.base_pages_dir / name / self.scope_key

    def playlists_cache_dir(self) -> Path:
        """Playlist page cache — deliberately **not** keyed on ``scope_key``.

        Playlist keys are ``{owner_id}_{playlist_id}`` and globally unique, so one page per
        playlist is shared by every command that needs one: `playlists`, `posts` (which also
        fetches playlists owned by other communities) and `audios`. Routing this through
        `scope_key` would give an owner-scoped run its own empty cache and re-download pages
        it already has — 2000+ pages and several GB for uyebark.

        ``--entity-name`` is the one thing that *does* move it, because it is an explicit
        request to keep a run's output together under one name; asking for that and then
        finding the playlist pages filed under a different directory would be worse than
        re-downloading them. Nothing sets it implicitly, so the sharing above is unaffected.
        """
        return self.base_pages_dir / "playlists" / (self.entity_name or self.community_slug)

    def capture_path(self, name: str) -> Path:
        """Append-only log of API responses recorded by the browser interceptor."""
        return self.base_pages_dir / name / self.scope_key / "api" / "capture.jsonl"

    def images_dir(self, name: str) -> Path:
        """Where this command's downloaded images live.

        Deliberately *per command*, unlike ``playlists_cache_dir``: a playlist cover is
        available at 270x270 from a playlist page but up to 300x300 from a post's payload,
        so one shared file would let whichever command ran first pin the smaller version
        for good.  Duplicating a few hundred KB of cover art is the cheaper mistake.
        """
        return self.base_pages_dir / name / self.scope_key / "images"

    @property
    def data_dir(self) -> Path:
        return self.base_data_dir / self.scope_key

    def json_path(self, name: str) -> Path:
        return self.data_dir / f"{name}.json"

    def csv_path(self, name: str) -> Path:
        return self.data_dir / f"{name}.csv"
