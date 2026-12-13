"""Parse the community playlists page and individual playlist pages."""

import logging
import re
import unicodedata

from bs4 import BeautifulSoup

from src.helpers.dates import parse_vk_datetime
from src.helpers.text import get_text, image_src
from src.helpers.vktext import normalize
from src.models import Playlist, Track
from src.parsers.apicapture import walk_audios
from src.parsers.posts import audio_to_track
from src.parsers.prefetch import extract_prefetch

log = logging.getLogger(__name__)

_PLAYLIST_ID_RE = re.compile(r"(-?\d+_\d+)")
# rendered in place of the track rows when a playlist genuinely has none
_EMPTY_TRACKS = "musicplaylisttracks-emptyactionbutton"
# rendered instead of the whole playlist when it is deleted or not visible to us
_UNAVAILABLE = "MusicPlaylistPage_Fallback_AccessDenied"
_EXPAND_BUTTON = "audiolistitems-expandbutton"
_TRACK_ROW = "MusicTrackRow"
# "Плейлист · обновлён <time>" in the header — the only date VK renders on a playlist page
_UPDATED_SUBTITLE = "MusicPlaylist_UpdatableDateSubtitle"


def playlist_url(playlist_id: str) -> str:
    """Canonical page URL for a "{owner_id}_{playlist_id}" pair.

    The access_key suffix VK sometimes appends is optional for public community
    playlists — verified against ``/music/playlist/-109302706_67755819``.
    """
    return f"https://vk.com/music/playlist/{playlist_id}"


def playlist_id_from_url(url: str | None) -> str | None:
    """Extract "{owner_id}_{playlist_id}" from a playlist URL, dropping any access key."""
    if not url or "/music/playlist/" not in url:
        return None
    m = _PLAYLIST_ID_RE.search(url.rsplit("/music/playlist/", 1)[1])
    return m.group(1) if m else None


def playlist_id_from_stem(stem: str) -> str | None:
    """Extract "{owner_id}_{playlist_id}" from a cached page filename.

    Tolerates both the canonical ``music_playlist_-109302706_85333704`` and the older
    key-bearing ``music_playlist_-109302706_85333704_fbbb59c93a5abb7575``.
    """
    if not stem.startswith("music_playlist_"):
        return None
    m = _PLAYLIST_ID_RE.search(stem.removeprefix("music_playlist_"))
    return m.group(1) if m else None


def parse_playlists_page(html: str) -> list[Playlist]:
    """Return the playlists listed on a playlists-page snapshot.

    Each entry is a ``MusicPlaylistItem_Cell`` carrying ``data-id="{owner}_{id}"``;
    the page appends items as it scrolls, so later snapshots are supersets.
    """
    soup = BeautifulSoup(html, "lxml")
    playlists: list[Playlist] = []

    for cell in soup.find_all(attrs={"data-testid": "MusicPlaylistItem_Cell"}):
        playlist_key = cell.get("data-id")
        if not playlist_key:
            continue

        block = cell.find_parent(attrs={"data-testid": "music_playlist_item_block"}) or cell
        title_el = block.find(attrs={"data-testid": "MusicPlaylistItem_Title"})
        author_el = block.find(attrs={"data-testid": "MusicPlaylistItem_AuthorLink"})

        playlists.append(
            Playlist(
                id=playlist_key,
                url=playlist_url(playlist_key),
                title=normalize(get_text(title_el)) or None,
                author=normalize(get_text(author_el)) or None,
                image_url=image_src(block),
            )
        )

    return playlists


# ---------------------------------------------------------------------------
# Title matching
# ---------------------------------------------------------------------------

_DASHES = "—–‒−"
_SEPARATORS = re.compile(r"[\-:/,.]")
_TRAILING_FORMAT = re.compile(r"\s+(ep|lp)$")
_PARENTHETICAL = re.compile(r"\(([^)]*)\)")
_VOLUME = re.compile(r"\bvolume\b")
_STOPWORDS = re.compile(r"\b(the|and)\b")


def _fold(text: str) -> str:
    """Reduce a title to a comparison key: case, separators and punctuation removed."""
    folded = unicodedata.normalize("NFKC", text).lower()
    for dash in _DASHES:
        folded = folded.replace(dash, "-")
    folded = _SEPARATORS.sub(" ", folded)
    folded = re.sub(r"[^\w\s]", "", folded)
    folded = re.sub(r"\s+", " ", folded).strip()

    return _TRAILING_FORMAT.sub("", folded)


def title_keys(title: str | None) -> set[str]:
    """Every normalized form an "Artist - Album" title may legitimately take.

    Indexing under all of them keeps matching exact (plain string equality) while
    absorbing VK's real-world spelling variance, measured on this community:
    ``VA`` for ``Various Artists``, ``S/T`` for a self-titled record, a trailing
    ``EP``/``LP``, and parenthesised translations such as
    ``Masumi Hara - 夢の4倍 (4 X A Dream)``.
    """
    if not title:
        return set()

    variants = {title}
    if "(" in title:
        head = title.split(" - ")[0]
        variants.add(_PARENTHETICAL.sub("", title))
        for inner in _PARENTHETICAL.findall(title):
            variants.add(inner)
            variants.add(f"{head} - {inner}")

    keys: set[str] = set()
    for variant in variants:
        folded = _fold(variant)
        if not folded:
            continue
        keys.add(folded)
        if folded.startswith("va "):
            keys.add(f"various artists {folded[3:]}")
        if folded.endswith(" s t") or folded.endswith(" st"):
            head = variant.split(" - ")[0]
            keys.add(_fold(f"{head} - {head}"))

    # Same record, one token apart: "Volume 2"/"Vol. 2", "X & Y"/"X and Y",
    # "Last Signs"/"The Last Signs".  Safe because the artist stays in the key.
    for key in list(keys):
        reduced = _STOPWORDS.sub("", _VOLUME.sub("vol", key))
        reduced = re.sub(r"\s+", " ", reduced).strip()
        if reduced:
            keys.add(reduced)

    return keys


def parse_duration(raw: str) -> int | None:
    """Convert a "M:SS" / "H:MM:SS" duration label to seconds."""
    parts = raw.strip().split(":")
    if not all(p.isdigit() for p in parts) or not 2 <= len(parts) <= 3:
        return None

    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)

    return seconds


def parse_track_rows(html: str) -> list[Track]:
    """Read every rendered ``MusicTrackRow`` on a page.

    Not playlist-specific — the same component renders an audio collection, so the
    ``audios`` parser uses this too.

    A playlist page does *not* prefetch its tracks — VK fetches them by XHR — so the
    rows in the DOM are the only source.  The list renders 5 rows until the
    "Показать все" button is clicked, which the scraper does before saving.
    """
    soup = BeautifulSoup(html, "lxml")
    tracks: list[Track] = []

    for row in soup.find_all(attrs={"data-testid": _TRACK_ROW}):
        title_el = row.find(attrs={"data-testid": "MusicTrackRow_Title"})
        artist_el = row.find(attrs={"data-testid": "MusicTrackRow_Authors"})
        duration_el = row.find(attrs={"data-testid": "MusicTrackRow_Duration"})

        # the audio id lives on the row's list-item wrapper
        holder = row.find_parent(attrs={"data-audio-id": True})

        tracks.append(
            Track(
                artist=normalize(get_text(artist_el)) or None,
                title=normalize(get_text(title_el)) or None,
                duration=parse_duration(get_text(duration_el)),
                id=holder.get("data-audio-id") if holder else None,
            )
        )

    return tracks


def playlist_page_state(html: str) -> str:
    """Which of five states a saved playlist page is in.

    Four of them look identical to a bare row count — zero rows — and they call for
    opposite handling, so they are named rather than re-inferred at each call site:

    - ``"tracks"`` — rows present, nothing still collapsed. Complete.
    - ``"collapsed"`` — 5 rows with "Показать все" still there. Incomplete; saving it
      caches a truncated list that looks perfectly valid.
    - ``"empty"`` — VK renders ``musicplaylisttracks-emptyactionbutton`` in place of the
      rows. A playlist really can have 0 tracks, and that is a **complete** page.
      Measured: 6 of the 2070 pages cached here.
    - ``"unavailable"`` — VK replaced the whole page with "Плейлист недоступен / Такого
      плейлиста не существует или он был удалён автором": deleted, or invisible to this
      account. Nothing to wait for and nothing to parse — but *not* the same as empty.
    - ``"loading"`` — none of the above, because the rows arrive by XHR after the header.
      Incomplete; treating it as empty would cache a playlist whose tracks had simply not
      arrived yet.
    """
    soup = BeautifulSoup(html, "lxml")

    # tested first: this fallback replaces the track area outright, so every check below
    # would just report "nothing here yet" and send the caller back to waiting
    if soup.find(attrs={"data-testid": _UNAVAILABLE}):
        return "unavailable"
    if soup.find(attrs={"data-testid": _EXPAND_BUTTON}):
        return "collapsed"
    if soup.find(attrs={"data-testid": _TRACK_ROW}):
        return "tracks"
    if soup.find(attrs={"data-testid": _EMPTY_TRACKS}):
        return "empty"

    return "loading"


def is_complete_playlist_page(html: str) -> bool:
    """True if a saved playlist page shows its *whole* track list.

    An empty playlist counts — 0 tracks is a real answer. An unavailable one deliberately
    does **not**: re-fetching one page per run is cheap, while caching a fallback VK served
    only momentarily would drop a real tracklist from the output for good and say nothing.
    """
    return playlist_page_state(html) in ("tracks", "empty")


def parse_playlist_tracks(html: str) -> list[Track]:
    """Return the full track list of a playlist page, in order, deduplicated."""
    tracks = parse_track_rows(html)

    if not tracks:
        # Fallback: harvest any audio-shaped object from an embedded API cache. Safe to
        # over-harvest here — this is one playlist's own page, so everything on it belongs
        # to that playlist (unlike a catalog response; see apicapture.walk_audios).
        tracks = [audio_to_track(a) for a in walk_audios(extract_prefetch(html) or {})]

    unique: list[Track] = []
    seen: set[str] = set()
    for track in tracks:
        key = track.id or f"{track.artist}|{track.title}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(track)

    return unique


def parse_playlist_page(html: str, playlist_key: str) -> Playlist:
    """Build a Playlist from its own page: title from the header, tracks from the rows.

    The cover is DOM-only for the same reason the tracks are (trap 3: a playlist page
    prefetches nothing but ``account.getLeftAds``), and VK draws it as a
    ``background-image`` on a div inside ``MusicPlaylistPage_Cover`` — at 270x270, with a
    per-size ``sign``, so that is the largest form obtainable from this page.

    The header's date is *edit* time, never creation time: VK renders "Плейлист · обновлён
    <time>" and nothing else, and the ``create_time`` the API knows is not in the payload
    this page ships. It is read from the ``<time datetime>`` attribute, which is exact to the
    second and machine-readable, unlike the "4:28" label beside it.
    """
    soup = BeautifulSoup(html, "lxml")
    title_el = soup.find(attrs={"data-testid": "MusicPlaylistPage_Title"})
    cover_el = soup.find(attrs={"data-testid": "MusicPlaylistPage_Cover"})
    subtitle = soup.find(attrs={"data-testid": _UPDATED_SUBTITLE})
    time_el = subtitle.find("time") if subtitle else None
    tracks = parse_playlist_tracks(html)

    return Playlist(
        id=playlist_key,
        url=playlist_url(playlist_key),
        title=normalize(get_text(title_el)) or None,
        count=len(tracks),
        update_time=parse_vk_datetime(time_el.get("datetime")) if time_el else None,
        image_url=image_src(cover_el),
        tracks=tracks,
    )
