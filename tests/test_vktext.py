"""``normalize`` and ``split_service_info`` — the two functions every post's text goes through."""

from src.helpers.vktext import normalize, split_service_info

REVIEW = """Мягенький ретро-привет от канадского дуэта.

полный альбом:
https://vk.com/audios-109302706?album_id=74705550

American Music Club
Mercury, 1993
(Virgin/Reprise)

#mope_rock #slowcore"""


class TestNormalize:
    def test_resolves_alias_markup_to_the_real_url(self):
        raw = "[#alias|vk.com/audios-109302…|https://vk.com/audios-109302706?album_id=74705550]"
        assert normalize(raw) == "https://vk.com/audios-109302706?album_id=74705550"

    def test_resolves_mentions_to_the_display_name(self):
        assert normalize("спасибо [id79176324|Игорю] и [club123|УEBAR]") == "спасибо Игорю и УEBAR"

    def test_unescapes_html_entities(self):
        assert normalize("&#923;&#941;&#957;&#945; &amp; co") == "Λένα & co"

    def test_keeps_newlines_but_drops_invisibles(self):
        # NBSP becomes a space; zero-width space and BOM vanish; \n survives
        assert normalize("a b​c﻿\nd") == "a bc\nd"

    def test_collapses_runs_of_blank_lines_to_one(self):
        assert normalize("a\n\n\n\n\nb") == "a\n\nb"

    def test_empty_input(self):
        assert normalize("") == ""


class TestSplitServiceInfo:
    def test_peels_the_whole_block_off_the_body(self):
        body, release = split_service_info(REVIEW)

        assert body == "Мягенький ретро-привет от канадского дуэта."
        assert release.artist == "American Music Club"
        assert release.album == "Mercury"
        assert release.year == 1993
        assert release.label == "Virgin/Reprise"
        assert release.tags == ["mope_rock", "slowcore"]
        assert release.album_url == "https://vk.com/audios-109302706?album_id=74705550"

    def test_text_without_a_block_is_returned_whole(self):
        # ~13% of posts legitimately have no service block — announcements, podcasts.
        text = "Завтра в 19:00 стрим.\n\nПриходите."
        body, release = split_service_info(text)

        assert body == text
        assert release.artist is None and release.album is None and release.tags == []

    def test_every_part_below_the_album_line_is_optional(self):
        body, release = split_service_info("Обзор.\n\nArtist\nAlbum, 2016")

        assert body == "Обзор."
        assert (release.artist, release.album, release.year) == ("Artist", "Album", 2016)
        assert release.label is None and release.tags == []

    def test_album_line_anchors_the_block(self):
        # Tags and a label alone are not enough — without "Album, YYYY" nothing is peeled.
        text = "Обзор.\n\n(Some Label)\n\n#tag"
        body, release = split_service_info(text)

        assert body == text
        assert release.label is None and release.tags == []

    def test_year_must_be_plausible(self):
        text = "Обзор.\n\nArtist\nAlbum, 12"
        body, _ = split_service_info(text)

        assert body == text

    def test_album_keeps_a_trailing_parenthetical_reissue_note(self):
        _, release = split_service_info("x\n\nArtist\nAlbum, 1993 (+1995/2005 reissues)")

        assert (release.album, release.year) == ("Album", 1993)

    def test_strips_every_trailing_label_and_link_pair(self):
        # the first is the album link, later ones are mirrors
        text = (
            "Обзор.\n\nполный альбом:\nhttps://vk.com/a\n\nApple Music:\n"
            "https://music.apple.com/b\n\nArtist\nAlbum, 2020"
        )
        body, release = split_service_info(text)

        assert body == "Обзор."
        # the *last* pair stripped wins the attribute, both are gone from the body
        assert release.album_url in ("https://vk.com/a", "https://music.apple.com/b")
        assert "apple" not in body.lower()

    def test_a_long_line_ending_in_a_colon_is_body_not_a_link_label(self):
        long_label = "и вот что он сказал об этой пластинке в интервью журналу Wire:"
        text = f"Обзор.\n{long_label}\nhttps://vk.com/a\n\nArtist\nAlbum, 2020"
        body, _ = split_service_info(text)

        assert long_label in body
