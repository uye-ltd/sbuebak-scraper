"""Download the images the scraped records point at.

Every command's parse phase ends with a list of records that already carry image URLs —
post photos, video thumbnails and link previews from the wall payload, comment attachments
from the DOM, playlist covers from the playlist page, member avatars from the API items.
This module turns those URLs into files under ``pages/{name}/{scope}/images/`` and stamps
the saved location back onto the record as ``image_path``.

Three things are worth knowing before changing any of it.

**No credentials are involved.** VK's image CDN (``*.vkuserphoto.ru`` / ``*.userapi.com``)
serves these URLs to anyone — verified 2026-08-10 against a post photo, a link preview, a
playlist cover, a member avatar and a comment attachment, none of which needed a cookie or
the logged-in session.  So images are fetched with a plain HTTP client rather than through
Selenium, which is what lets ``--no-scraping`` re-runs download them with no browser at all.

**The URL in the record is not always the largest size available** — see
:func:`largest_variant`.

**An image that fails to download must not leave a file behind.**  VK answers an expired or
malformed image URL with an HTML error page, and a saved error page under a ``.jpg`` name
would be treated as cached forever — the same trap as ``has_post_payload`` for post pages
and ``is_complete_playlist_page`` for playlists.  Hence the content-type check and the
write-to-``.part``-then-rename in :func:`_fetch_one`: a file exists only once its bytes are
known to be an image.
"""

import hashlib
import logging
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import parse_qsl, urlparse

import httpx

from src.config import Config
from src.models import Comment, Playlist, Post, Subscriber

log = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
    ),
    "Referer": "https://vk.com/",
}

_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
_RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


@runtime_checkable
class ImageHolder(Protocol):
    """Anything a downloaded image can be stamped onto (Attachment, Playlist, Subscriber)."""

    image_path: str | None


@dataclass(frozen=True)
class ImageRef:
    """One image to fetch: where from, where to, and which record it belongs to."""

    url: str
    path: Path
    target: ImageHolder | None = None


@dataclass
class ImageStats:
    downloaded: int = 0
    cached: int = 0
    failed: int = 0
    bytes: int = 0

    def __str__(self) -> str:
        return (
            f"{self.downloaded} downloaded ({self.bytes / 1_048_576:.1f} MB), "
            f"{self.cached} already on disk, {self.failed} failed"
        )


# ---------------------------------------------------------------------------
# URL handling
# ---------------------------------------------------------------------------


def largest_variant(url: str) -> str:
    """Rewrite a VK image URL to the largest size it is willing to serve.

    Newer VK image URLs carry the rendition they were requested at in ``cs=WxH`` and the
    whole menu of available renditions in ``as=``, e.g.::

        …?quality=96&as=32x32,…,720x720&u=<token>&cs=200x200   → 240x240 delivered
        …?quality=96&as=32x32,…,720x720&u=<token>&cs=720x720   → 720x720 delivered

    Both forms are signed by the same ``u=`` token, so raising ``cs`` needs no new
    signature.  This is what makes "largest available" reachable for the two sources that
    hand us a thumbnail rather than a choice of sizes:

    - **member avatars**, where ``photo_200`` is the biggest key the API item carries but
      the URL behind it lists sizes up to 720x720 (measured: 240x240 / 34 KB before,
      720x720 / 212 KB after);
    - **comment attachments**, read off a rendered ``<img src>`` at ``cs=108x0``
      (measured: 108x192 before, 540x960 after).

    A zero in ``cs`` means "scale to fit", and is preserved.

    Older URLs instead carry ``size=270x270`` plus a per-size ``sign=`` — those are left
    alone, because changing the size invalidates the signature.  URLs picked out of an API
    ``sizes`` array are already the largest offered and have neither parameter.
    """
    query = dict(parse_qsl(urlparse(url).query))
    available, current = query.get("as"), query.get("cs")
    if not available or not current:
        return url

    try:
        widths = [tuple(int(n) for n in size.split("x")) for size in available.split(",")]
        current_w, current_h = (int(n) for n in current.split("x"))
    except ValueError:
        return url

    best_w, best_h = max(widths, key=lambda wh: wh[0])
    if best_w <= current_w:
        return url

    # cs=WxH with H=0 asks VK to scale height to fit; keep that shape rather than pinning
    # a height the source aspect ratio may not have.
    replacement = f"{best_w}x{0 if current_h == 0 else best_h}"

    return url.replace(f"cs={current}", f"cs={replacement}")


def image_extension(url: str) -> str:
    """File extension for an image URL, defaulting to ``.jpg``."""
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if suffix in _EXTENSIONS else ".jpg"


def _hashed(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]


def _url_key(url: str) -> str:
    """A stable key for a URL that carries no VK id.

    Hashes the path only: VK's query strings hold per-request signatures and expiry
    tokens that change between scrapes, so hashing the whole URL would re-download
    every image on every run.
    """
    parsed = urlparse(url)
    return _hashed(parsed.path or url)


def make_ref(directory: Path, stem: str, url: str, target: ImageHolder | None = None) -> ImageRef:
    """An ImageRef for *url*, saved as ``{stem}{ext}`` inside *directory*."""
    return ImageRef(
        url=largest_variant(url),
        path=directory / f"{stem}{image_extension(url)}",
        target=target,
    )


# ---------------------------------------------------------------------------
# Collecting refs from parsed records
# ---------------------------------------------------------------------------


def _attachment_stem(attachment) -> str:
    """Filename stem for an attachment's image, preferring VK's own ids.

    ``https://vk.com/photo-109302706_456239125`` → ``photo-109302706_456239125``, which
    keeps the file recognisable and stable across re-scrapes.  Link previews and the
    comment attachments VK renders without a usable href have no id to key on, so they
    fall back to a hash (of the target URL for a link — stable — and of the image path
    for everything else).
    """
    url = attachment.url or ""
    path = urlparse(url).path.strip("/") if url.startswith("http") else url.strip("/")

    if attachment.type in ("photo", "video") and path.startswith(attachment.type):
        return path.replace("/", "_")
    if attachment.type == "playlist" and "music/playlist/" in url:
        # match the page cache's naming: music_playlist_{owner}_{id}, access key dropped
        key = url.rsplit("/music/playlist/", 1)[1]
        return f"music_playlist_{'_'.join(key.split('_')[:2])}"
    if attachment.type == "link" and url:
        return f"link_{_hashed(url)}"

    return f"{attachment.type}_{_url_key(attachment.image_url or url)}"


def _attachment_refs(attachments, directory: Path) -> Iterator[ImageRef]:
    for attachment in attachments:
        if attachment.image_url:
            yield make_ref(directory, _attachment_stem(attachment), attachment.image_url, attachment)


def _walk_comments(comments: Iterable[Comment]) -> Iterator[Comment]:
    for comment in comments:
        yield comment
        yield from _walk_comments(comment.replies)


def post_image_refs(posts: Iterable[Post], config: Config) -> list[ImageRef]:
    """Every image referenced by a post: its attachments and its comments' attachments."""
    directory = config.images_dir("posts")
    refs: list[ImageRef] = []

    for post in posts:
        refs.extend(_attachment_refs(post.attachments, directory))
        for comment in _walk_comments(post.comment_list):
            refs.extend(_attachment_refs(comment.attachments, directory))

    return refs


def playlist_image_refs(playlists: Iterable[Playlist], config: Config) -> list[ImageRef]:
    """Cover art for each playlist, named like its cached page (``music_playlist_{id}``)."""
    directory = config.images_dir("playlists")

    return [
        make_ref(directory, f"music_playlist_{playlist.id}", playlist.image_url, playlist)
        for playlist in playlists
        if playlist.image_url
    ]


def subscriber_image_refs(subscribers: Iterable[Subscriber], config: Config) -> list[ImageRef]:
    """Avatar for each member, keyed on the numeric user id where there is one."""
    directory = config.images_dir("subscribers")
    refs: list[ImageRef] = []

    for subscriber in subscribers:
        if not subscriber.photo:
            continue
        # the DOM fallback recovers members without ids; key those on the profile URL
        stem = f"id{subscriber.id}" if subscriber.id is not None else _url_key(subscriber.url or "")
        refs.append(make_ref(directory, stem, subscriber.photo, subscriber))

    return refs


# ---------------------------------------------------------------------------
# Downloading
# ---------------------------------------------------------------------------


def _fetch_one(client: httpx.Client, ref: ImageRef, retries: int) -> int | None:
    """Save one image; return its size in bytes, or None on failure.

    Nothing is left at ``ref.path`` unless the response really was an image: VK answers a
    dead image URL with an HTML error page, and that page saved under a ``.jpg`` name would
    count as cached on every later run.
    """
    for attempt in range(retries + 1):
        if attempt:
            time.sleep(0.5 * 2 ** (attempt - 1))
        try:
            response = client.get(ref.url)
            if response.status_code in _RETRY_STATUS and attempt < retries:
                continue
            response.raise_for_status()

            content_type = response.headers.get("content-type", "")
            if not content_type.startswith("image/"):
                log.warning("Not an image (%s): %s", content_type or "no content-type", ref.url)
                return None
            if not response.content:
                log.warning("Empty response: %s", ref.url)
                return None

            partial = ref.path.with_name(ref.path.name + ".part")
            partial.write_bytes(response.content)
            partial.replace(ref.path)

            return len(response.content)
        except httpx.HTTPError as exc:
            if attempt >= retries:
                # a connect/read timeout stringifies to "", so name the class as well or
                # the log line says only "Failed <url>:"
                log.warning("Failed %s: %s %s", ref.url, type(exc).__name__, exc)
                return None
        except Exception as exc:  # noqa: BLE001
            # Anything else — a malformed URL VK rendered, an unwritable path — is this one
            # image's problem. Letting it out of the worker would abort the whole phase
            # after thousands of successful downloads.
            log.warning("Failed %s: %s %s", ref.url, type(exc).__name__, exc)
            return None

    return None


def download_images(refs: Iterable[ImageRef], config: Config, label: str = "images") -> ImageStats:
    """Fetch every referenced image that is not already on disk.

    Refs are deduplicated by destination path — a playlist attached to thirty posts is one
    file and one request — and already-present files are skipped, so an interrupted run
    resumes by simply being run again.
    """
    unique: dict[Path, ImageRef] = {}
    for ref in refs:
        unique.setdefault(ref.path, ref)

    stats = ImageStats(cached=sum(1 for path in unique if path.exists()))
    pending = [ref for path, ref in unique.items() if not path.exists()]

    log.info(
        "Downloading %d %s (%d already on disk, %d to fetch)…",
        len(unique),
        label,
        stats.cached,
        len(pending),
    )
    if not pending:
        return stats

    for directory in {ref.path.parent for ref in pending}:
        directory.mkdir(parents=True, exist_ok=True)

    with httpx.Client(
        headers=_HEADERS,
        follow_redirects=True,
        timeout=config.image_timeout_sec,
        limits=httpx.Limits(max_connections=config.image_workers),
    ) as client:
        with ThreadPoolExecutor(max_workers=config.image_workers) as pool:
            results = pool.map(lambda ref: _fetch_one(client, ref, config.image_retries), pending)
            for i, size in enumerate(results, start=1):
                if size is None:
                    stats.failed += 1
                else:
                    stats.downloaded += 1
                    stats.bytes += size
                if i % 200 == 0:
                    log.info("  [%d/%d] %s", i, len(pending), stats)

    log.info("Images: %s → %s", stats, next(iter(unique.values())).path.parent)

    # Failures are silent by nature — the record simply has no image_path — so say it once,
    # loudly. Re-running retries only what is missing.
    if stats.failed:
        log.warning(
            "%d of %d %s could not be downloaded. Re-run to retry just those.",
            stats.failed,
            len(pending),
            label,
        )

    return stats


def stamp_image_paths(refs: Iterable[ImageRef], config: Config) -> int:
    """Record on each source record where its image ended up.

    The path is stored relative to the pages directory (``posts/uyebark/images/…``) so the
    exported JSON stays portable, and only when the file is actually there — a record with
    no ``image_path`` means the download failed or was skipped, never that it silently
    landed somewhere else.
    """
    stamped = 0
    for ref in refs:
        if ref.target is None or not ref.path.exists():
            continue
        try:
            relative = ref.path.relative_to(config.base_pages_dir)
        except ValueError:
            relative = ref.path
        ref.target.image_path = str(relative)
        stamped += 1

    return stamped


def download_and_stamp(refs: list[ImageRef], config: Config, label: str = "images") -> ImageStats:
    """Download *refs* and record the resulting paths on their records."""
    stats = download_images(refs, config, label)
    stamp_image_paths(refs, config)

    return stats
