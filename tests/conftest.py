import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    """Read a fixture file. These are real markup cut from cached VK pages."""
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def playlist_page() -> str:
    """A playlist page reduced to its title, cover and first three track rows.

    Cut from ``music_playlist_-109302706_67754248`` — real VK markup, so the awkward parts
    are preserved: the audio id lives on an ancestor of the row, and the cover is a CSS
    ``background-image`` rather than an ``<img>``.
    """
    return fixture("playlist_page.html")


@pytest.fixture
def playlists_listing() -> str:
    """One ``music_playlist_item_block`` from a real catalog scroll snapshot."""
    return fixture("playlists_listing.html")


@pytest.fixture
def wall_snapshot() -> str:
    """Two top-level posts cut from a real wall scroll snapshot; one contains a repost.

    The repost is the point: it carries a ``data-post-id`` of another community, and
    discovery must not follow it (CLAUDE.md trap 7).
    """
    return fixture("wall_snapshot.html")


@pytest.fixture
def post_payload() -> dict:
    """A real ``wall.getById`` response — one post, a photo and a playlist attachment.

    Trimmed to a single item and its lookups, with the profiles replaced by invented people:
    fixtures are committed, and the signer of a real post is a real person. Everything the
    parser reads — attachment shapes, ``count`` against a 3-track preview, the service block
    in the text — is exactly as VK served it.
    """
    return json.loads(fixture("post_payload.json"))


@pytest.fixture
def post_comments() -> BeautifulSoup:
    """A real comments block: two top-level comments, one in-thread reply, one attachment.

    Names and profile links are invented for the same reason as above.
    """
    return BeautifulSoup(fixture("post_comments.html"), "lxml")
