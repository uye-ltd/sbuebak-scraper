"""Parse a VK audio collection — ``https://vk.com/audios{owner_id}?section=all``.

**The DOM is the membership record here, and the API is only enrichment.** That is the
opposite of the posts and subscribers pipelines, and it is what the page actually supports:

* The collection list is **not virtualized** — rows accumulate as you scroll (measured:
  118 → 278 over 10 scrolls with the first row still mounted), so the *last* snapshot holds
  every track and later snapshots are supersets of earlier ones.
* The API responses do carry the tracks, but they arrive inside ``catalog.getAudio``, whose
  payload is a *catalog*: alongside the collection it holds recommendation blocks, playlist
  previews and each playlist's own tracks. Harvesting audio-shaped objects out of it wholesale
  would silently mix recommended tracks into "my music" — the same class of mistake as letting
  ``filter=friends`` into the member list.

So: take the ordered set of ``data-audio-id`` from the rendered rows as the definition of
what is in the collection, then look each one up in the API pool to add what the DOM cannot
express — the exact unnormalised artist/title and the ``date`` the track was added. Over-
harvesting the pool is then harmless, because anything not in the DOM set is discarded.

``?section=all`` is the collection; ``?section=playlists`` is its playlists. The bare
``/audios{id}`` URL and ``?section=albums`` both render VK's music *home* (recommendations),
not the collection — do not scrape either.
"""

import logging
import re
from collections.abc import Iterator

from bs4 import BeautifulSoup

from src.helpers.text import get_text
from src.helpers.vktext import normalize
from src.models import Track
from src.parsers.apicapture import iter_api_calls, walk_audios
from src.parsers.playlists import parse_track_rows

log = logging.getLogger(__name__)

# The catalog endpoint the music pages use. Pagination during scroll goes through sibling
# `catalog.*` methods, so the recorder matches the whole namespace rather than this one name.
CATALOG_METHOD = "catalog.getAudio"

_COUNT_RE = re.compile(r"([\d   ]+)\s*(?:трек|плейлист|аудиозапис)", re.IGNORECASE)


def collection_url(owner_id: str | int, section: str = "all") -> str:
    return f"https://vk.com/audios{owner_id}?section={section}"


def owner_from_url(url: str) -> str | None:
    """Pull the owner id out of an audios URL — negative ids (communities) included."""
    match = re.search(r"/audios(-?\d+)", url or "")
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# API pool (enrichment)
# ---------------------------------------------------------------------------


def audio_pool(entries: list[dict]) -> dict[str, Track]:
    """Every audio object seen in the capture, keyed ``{owner_id}_{id}``.

    Deliberately indiscriminate: recommendations and playlist tracks land here too. The
    caller intersects it with the DOM row set, which is what makes that safe.
    """
    pool: dict[str, Track] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        # Any catalog.* call may carry audios; walk the whole recorded response.
        for item in walk_audios(entry.get("response")):
            owner, audio_id = item.get("owner_id"), item.get("id")
            if owner is None or audio_id is None:
                continue
            duration, date = item.get("duration"), item.get("date")
            pool[f"{owner}_{audio_id}"] = Track(
                artist=normalize(str(item.get("artist") or "")) or None,
                title=normalize(str(item.get("title") or "")) or None,
                duration=duration if isinstance(duration, int) else None,
                id=f"{owner}_{audio_id}",
                date=date if isinstance(date, int) else None,
            )

    return pool


def iter_captured_playlists(entries: list[dict]) -> Iterator[tuple[str, dict]]:
    """Yield ``({owner}_{id}, playlist_object)`` for every playlist in the capture.

    A music page's ``catalog.getAudio`` response is the only place a playlist's
    ``access_key`` appears, and a private or followed playlist will not open without one
    in its URL.
    """
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for _params, envelope in iter_api_calls(entry, CATALOG_METHOD):
            inner = envelope.get("response") if isinstance(envelope, dict) else None
            for item in (inner or {}).get("playlists") or []:
                if not isinstance(item, dict):
                    continue
                owner, playlist_id = item.get("owner_id"), item.get("id")
                if owner is not None and playlist_id is not None:
                    yield f"{owner}_{playlist_id}", item


def access_keys(entries: list[dict]) -> dict[str, str]:
    """``{owner}_{id}`` → access_key for captured playlists, for private-playlist URLs."""
    return {key: str(item["access_key"]) for key, item in iter_captured_playlists(entries) if item.get("access_key")}


# ---------------------------------------------------------------------------
# DOM (membership)
# ---------------------------------------------------------------------------


def parse_collection_rows(html: str) -> list[Track]:
    """The collection's tracks as rendered — the authoritative membership list."""
    return [track for track in parse_track_rows(html) if track.id]


def merge_tracks(rows: list[Track], pool: dict[str, Track]) -> list[Track]:
    """Fill each rendered row from the API pool, keeping the DOM's order and membership."""
    merged: dict[str, Track] = {}
    for row in rows:
        # `parse_collection_rows` filters these out, but merge_tracks is called with a bare
        # list and an id-less row would key the whole dict on None.
        if row.id is None or row.id in merged:
            continue
        api = pool.get(row.id)
        merged[row.id] = (
            Track(
                artist=api.artist or row.artist,
                title=api.title or row.title,
                duration=api.duration if api.duration is not None else row.duration,
                id=row.id,
                date=api.date,
            )
            if api is not None
            else row
        )

    return list(merged.values())


def parse_header_count(html: str, testids: tuple[str, ...]) -> int | None:
    """Read a total out of a catalog header, e.g. "365 плейлистов", "10 000 треков"."""
    soup = BeautifulSoup(html, "lxml")
    for testid in testids:
        for el in soup.find_all(attrs={"data-testid": testid}):
            match = _COUNT_RE.search(get_text(el))
            if match:
                digits = re.sub(r"\D", "", match.group(1))
                if digits:
                    return int(digits)
    return None


def audios_total(html: str) -> int | None:
    """Collection track count, when the page states one.

    Community audio pages do ("UYEBAR 10 000 треков"); a user's own collection does not, so
    there is often no completeness oracle here and the scroll has to run to exhaustion.
    """
    return parse_header_count(html, ("AudioCatalog_Header", "AudioCatalog_BlockHeaderTracks"))


def playlists_total(html: str) -> int | None:
    """Playlist count from the playlists section header ("365 плейлистов")."""
    return parse_header_count(html, ("AudioCatalog_BlockHeader", "AudioCatalog_Header"))
