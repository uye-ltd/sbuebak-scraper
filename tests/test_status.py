"""Counting records for the `status` table."""

import json

from src.cli.commands.status import _count_json_entries


def write(tmp_path, name: str, payload) -> object:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestCountJsonEntries:
    def test_counts_the_array_under_the_pipelines_own_key(self, tmp_path):
        path = write(tmp_path, "posts.json", {"community_slug": "x", "posts": [1, 2, 3]})

        assert _count_json_entries(path, "posts") == "3 entries"

    def test_ignores_another_pipelines_key_in_the_same_file(self, tmp_path):
        # An audios.json written before the audios/playlists split still carries a
        # `playlists` array; a first-match scan reported 22 playlists as 22 tracks.
        path = write(tmp_path, "audios.json", {"audios": list(range(5156)), "playlists": [1] * 22})

        assert _count_json_entries(path, "audios") == "5,156 entries"

    def test_counts_a_bare_array(self, tmp_path):
        assert _count_json_entries(write(tmp_path, "a.json", [1, 2]), "posts") == "2 entries"

    def test_a_missing_file_is_a_dash(self, tmp_path):
        assert _count_json_entries(tmp_path / "nope.json", "posts") == "-"

    def test_malformed_json_says_so_rather_than_raising(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text("{not json", encoding="utf-8")

        assert _count_json_entries(path, "posts") == "? (parse error)"

    def test_an_unrecognised_shape_says_so(self, tmp_path):
        path = write(tmp_path, "posts.json", {"community_slug": "x"})

        assert _count_json_entries(path, "posts") == "? (unknown fmt)"
