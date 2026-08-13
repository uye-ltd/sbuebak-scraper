"""Output-directory resolution, and the guard that keeps user input inside the tree.

``scope`` and ``entity_name`` are interpolated straight into filesystem paths and both can
come from a flag, so ``check_dir_name`` is a boundary, not a nicety.
"""

from dataclasses import replace
from pathlib import Path

import pytest
from src.browser import recorder_source
from src.config import Config, ConfigError, check_dir_name


class TestCheckDirName:
    @pytest.mark.parametrize("value", ["../../etc", "a/b", "/abs", ".", "..", "", "   ", "sub/dir/"])
    def test_rejects_anything_that_is_not_one_directory_name(self, value):
        with pytest.raises(ConfigError):
            check_dir_name("--entity-name", value)

    @pytest.mark.parametrize("value", ["uyebark", "audios-109302706", "igor_music", None])
    def test_accepts_a_plain_name_or_nothing(self, value):
        check_dir_name("--entity-name", value)

    def test_a_config_validates_on_construction(self):
        with pytest.raises(ConfigError):
            Config(entity_name="../escape")

    def test_replace_revalidates(self):
        """Why the audios command uses `replace` rather than assigning `scope`."""
        config = Config()

        with pytest.raises(ConfigError):
            replace(config, scope="../escape")


class TestScopeKey:
    def test_defaults_to_the_community_slug(self):
        assert Config(community_slug="uyebark").scope_key == "uyebark"

    def test_scope_beats_the_slug(self):
        assert Config(community_slug="uyebark", scope="audios79176324").scope_key == "audios79176324"

    def test_entity_name_beats_everything(self):
        config = Config(community_slug="uyebark", scope="audios79176324", entity_name="igor")

        assert config.scope_key == "igor"


class TestPaths:
    def test_output_paths_key_on_the_scope(self):
        config = Config(community_slug="uyebark", scope="audios79176324")

        assert config.data_dir == Path("data/audios79176324")
        assert config.json_path("audios") == Path("data/audios79176324/audios.json")
        assert config.scrolls_dir("audios") == Path("pages/audios/audios79176324/scrolls")
        assert config.images_dir("audios") == Path("pages/audios/audios79176324/images")

    def test_the_playlist_cache_is_shared_across_scopes(self):
        """An audio collection reuses the community's 2000 cached pages rather than
        re-downloading several GB — playlist keys are globally unique."""
        community = Config(community_slug="uyebark")
        collection = Config(community_slug="uyebark", scope="audios79176324")

        assert community.playlists_cache_dir() == collection.playlists_cache_dir()

    def test_entity_name_is_the_one_thing_that_moves_the_playlist_cache(self):
        config = Config(community_slug="uyebark", entity_name="igor")

        assert config.playlists_cache_dir() == Path("pages/playlists/igor")

    def test_images_are_per_command_not_shared(self):
        """A playlist cover is 270x270 from a playlist page and 300x300 from a post
        payload; one shared file would let whichever ran first pin the smaller one."""
        config = Config()

        assert config.images_dir("posts") != config.images_dir("playlists")


class TestResolvePlaylistsUrl:
    def test_an_explicit_url_wins(self):
        config = Config(community_slug="uyebark", playlists_url="https://vk.com/music/catalog/X")

        assert config.resolve_playlists_url() == "https://vk.com/music/catalog/X"

    def test_falls_back_to_a_known_community(self):
        assert Config(community_slug="uyebark").resolve_playlists_url().startswith("https://vk.com/music/catalog/")

    def test_an_unknown_community_has_none(self):
        assert Config(community_slug="somebodyelse").resolve_playlists_url() is None

    def test_vk_ru_is_normalised_to_vk_com(self):
        """The domains are interchangeable and VK redirects freely; normalising keeps the
        derived page slugs stable."""
        config = Config(playlists_url="https://vk.ru/music/catalog/TOKEN")

        assert config.resolve_playlists_url() == "https://vk.com/music/catalog/TOKEN"


class TestRecorderSource:
    def test_bakes_the_patterns_in_as_json(self):
        source = recorder_source(("catalog.", "audio."))

        assert '["catalog.", "audio."]' in source
        assert "__VK_CAPTURE_PATTERNS__" not in source

    def test_a_pattern_with_a_dot_is_not_a_wildcard(self):
        """It is matched as a literal substring, as the old escaped regex also was."""
        source = recorder_source(("catalog.",))

        assert "indexOf" in source
