"""Playlist page states, title matching, and the DOM parsers — against real VK markup.

``playlist_page_state`` is the one that has to stay exactly this shape: four of its five
answers render zero track rows, and they call for opposite handling (CLAUDE.md trap 2). A
page cached in the wrong state either freezes a truncated 5-track list forever or discards a
real tracklist for a fallback VK served for a moment.
"""

import pytest
from src.parsers.playlists import (
    is_complete_playlist_page,
    parse_duration,
    parse_playlist_page,
    parse_playlists_page,
    parse_track_rows,
    playlist_id_from_stem,
    playlist_id_from_url,
    playlist_page_state,
    title_keys,
)


def page_with(*testids: str) -> str:
    body = "".join(f'<div data-testid="{t}"></div>' for t in testids)
    return f"<html><body>{body}</body></html>"


class TestPlaylistPageState:
    def test_rows_and_no_expand_button_is_complete(self):
        assert playlist_page_state(page_with("MusicTrackRow")) == "tracks"

    def test_rows_with_an_expand_button_are_truncated(self):
        # 5 rows and "Показать все" still present: valid-looking, and wrong.
        state = playlist_page_state(page_with("MusicTrackRow", "audiolistitems-expandbutton"))

        assert state == "collapsed"

    def test_the_empty_marker_is_a_real_answer(self):
        assert playlist_page_state(page_with("musicplaylisttracks-emptyactionbutton")) == "empty"

    def test_the_access_denied_fallback_wins_over_everything(self):
        # It replaces the track area outright, so it must be tested first or every other
        # check just reports "nothing here yet" and the caller waits out the full timeout.
        state = playlist_page_state(page_with("MusicPlaylistPage_Fallback_AccessDenied", "MusicTrackRow"))

        assert state == "unavailable"

    def test_nothing_yet_is_loading_not_empty(self):
        assert playlist_page_state(page_with()) == "loading"

    @pytest.mark.parametrize(
        ("state", "complete"),
        [("tracks", True), ("empty", True), ("collapsed", False), ("loading", False)],
    )
    def test_only_tracks_and_empty_count_as_cached(self, state, complete):
        markers = {
            "tracks": ("MusicTrackRow",),
            "empty": ("musicplaylisttracks-emptyactionbutton",),
            "collapsed": ("MusicTrackRow", "audiolistitems-expandbutton"),
            "loading": (),
        }[state]

        assert is_complete_playlist_page(page_with(*markers)) is complete

    def test_an_unavailable_page_is_never_cached(self):
        """Cheap to retry; caching a momentary fallback drops a real tracklist for good."""
        html = page_with("MusicPlaylistPage_Fallback_AccessDenied")

        assert is_complete_playlist_page(html) is False


class TestRealMarkup:
    def test_reads_rows_with_the_id_from_the_ancestor(self, playlist_page):
        tracks = parse_track_rows(playlist_page)

        assert [t.title for t in tracks][:2] == [
            "Love Is a Hurtin' Thing (7\" Version)",
            "How Can You Say It",
        ]
        assert tracks[0].artist == "Gloria Ann Taylor"
        assert tracks[0].duration == 202
        assert tracks[0].id == "-109302706_419294959"

    def test_builds_a_playlist_with_its_cover_from_a_css_background(self, playlist_page):
        record = parse_playlist_page(playlist_page, "-109302706_67754248")

        assert record.title == "Gloria Ann Taylor - Love Is a Hurting Thing"
        assert record.count == 3
        assert record.image_url.startswith("https://")
        assert record.url == "https://vk.com/music/playlist/-109302706_67754248"

    def test_reads_the_updated_date_from_the_time_attribute(self, playlist_page):
        # "обновлён 17 апреля 2017 4:28" — seconds come from <time datetime>, not the label
        record = parse_playlist_page(playlist_page, "-109302706_67754248")

        assert record.update_time == 1492392511

    def test_reads_a_listing_cell(self, playlists_listing):
        [listed] = parse_playlists_page(playlists_listing)

        assert listed.id == "-109302706_85333884"
        assert listed.title == "Sign Libra - Sea To Sea"
        assert listed.author == "UYEBAR"
        assert listed.image_url.startswith("https://")


class TestPlaylistUpdateTime:
    """The header's "обновлён" date — the only date a playlist page renders.

    VK never renders a creation date here, and the page prefetches no playlist object, so
    there is nothing else to read. A page VK served wrong (or an older layout) must yield
    ``None`` rather than a guess: an absent date is honest, a wrong one is not.
    """

    def test_reads_the_machine_readable_attribute(self):
        html = (
            '<span data-testid="MusicPlaylist_UpdatableDateSubtitle">Плейлист · обновлён'
            '<time datetime="11/09/2019, 17:47:12"> 11 сентября 2019 17:47 </time></span>'
        )

        assert parse_playlist_page(html, "-109302706_1").update_time == 1568213232

    @pytest.mark.parametrize(
        "html",
        [
            page_with("MusicPlaylistPage_Title"),
            '<span data-testid="MusicPlaylist_UpdatableDateSubtitle">Плейлист · обновлён</span>',
            '<span data-testid="MusicPlaylist_UpdatableDateSubtitle">обновлён'
            '<time datetime="вчера"> вчера </time></span>',
        ],
        ids=["no subtitle", "no time element", "unparseable attribute"],
    )
    def test_a_page_without_a_usable_date_is_none(self, html):
        assert parse_playlist_page(html, "-109302706_1").update_time is None


class TestIdExtraction:
    def test_from_a_url(self):
        url = "https://vk.com/music/playlist/-109302706_85333704"

        assert playlist_id_from_url(url) == "-109302706_85333704"

    def test_drops_an_access_key(self):
        url = "https://vk.com/music/playlist/-109302706_85333704_fbbb59c93a5abb7575"

        assert playlist_id_from_url(url) == "-109302706_85333704"

    def test_a_non_playlist_url_is_none(self):
        assert playlist_id_from_url("https://vk.com/wall-109302706_1000") is None
        assert playlist_id_from_url(None) is None

    def test_from_a_cache_filename(self):
        assert playlist_id_from_stem("music_playlist_-109302706_85333704") == "-109302706_85333704"

    def test_from_a_key_bearing_cache_filename(self):
        stem = "music_playlist_-109302706_85333704_fbbb59c93a5abb7575"

        assert playlist_id_from_stem(stem) == "-109302706_85333704"

    def test_an_unrelated_filename_is_none(self):
        # The shared cache holds retired `audios-109302706_album_id=...` pages too.
        assert playlist_id_from_stem("audios-109302706_album_id=70060917") is None


class TestTitleKeys:
    def test_a_title_matches_itself_case_and_punctuation_insensitively(self):
        assert title_keys("Boards of Canada - Music Has the Right") & title_keys(
            "boards of canada – music has the right"
        )

    def test_va_and_various_artists_meet(self):
        assert title_keys("VA - Chill Sessions") & title_keys("Various Artists - Chill Sessions")

    def test_a_trailing_format_marker_is_ignored(self):
        assert title_keys("Aphex Twin - Cheetah EP") & title_keys("Aphex Twin - Cheetah")

    def test_a_parenthesised_translation_matches_either_way(self):
        keys = title_keys("Masumi Hara - 夢の4倍 (4 X A Dream)")

        assert keys & title_keys("Masumi Hara - 4 X A Dream")

    def test_volume_and_vol_meet(self):
        assert title_keys("Artist - Volume 2") & title_keys("Artist - Vol. 2")

    def test_a_leading_the_is_optional(self):
        assert title_keys("Artist - The Last Signs") & title_keys("Artist - Last Signs")

    def test_different_artists_sharing_an_album_word_never_meet(self):
        """Why the artist stays in every key — album-only matching pairs these two up."""
        assert not (title_keys("Julianna Barwick - Will") & title_keys("Matt Karmil - Will"))

    def test_no_title_gives_no_keys(self):
        assert title_keys(None) == set()
        assert title_keys("") == set()


class TestParseDuration:
    @pytest.mark.parametrize(("raw", "seconds"), [("3:22", 202), ("1:02:03", 3723), ("0:07", 7)])
    def test_reads_a_duration_label(self, raw, seconds):
        assert parse_duration(raw) == seconds

    @pytest.mark.parametrize("raw", ["", "—", "12", "1:2:3:4", "a:bb"])
    def test_anything_else_is_none(self, raw):
        assert parse_duration(raw) is None
