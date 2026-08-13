"""Page I/O: the gzip-transparency rules and the finalized-scroll marker.

``has_final_snapshot`` is what makes ``scroll_loop`` skip a directory and what `status`
reports as "scroll finalized" — one function so the two can never disagree about what
finished means.
"""

import gzip

from src.config import Config
from src.helpers.io import (
    compress_pages,
    decompress_pages,
    has_final_snapshot,
    list_pages,
    list_snapshots,
    next_snapshot_index,
    page_exists,
    page_stem,
    read_page,
    snapshot_index,
    unfinalize_snapshots,
    write_page,
)


def touch(directory, name: str, content: str = "<html></html>") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    if name.endswith(".gz"):
        with gzip.open(directory / name, "wt", encoding="utf-8") as f:
            f.write(content)
    else:
        (directory / name).write_text(content, encoding="utf-8")


class TestPageStem:
    def test_strips_both_extensions(self, tmp_path):
        assert page_stem(tmp_path / "scroll_0001.html") == "scroll_0001"
        assert page_stem(tmp_path / "scroll_0001.html.gz") == "scroll_0001"

    def test_leaves_anything_else_alone(self, tmp_path):
        assert page_stem(tmp_path / "capture.jsonl") == "capture.jsonl"


class TestWriteAndRead:
    def test_round_trips_plain(self, tmp_path):
        config = Config(gzip_pages=False)
        path = tmp_path / "a.html"
        write_page(path, "<html>привет</html>", config)

        assert path.exists()
        assert read_page(path) == "<html>привет</html>"

    def test_round_trips_gzipped_under_the_plain_name(self, tmp_path):
        """Callers always name the plain path; compression is a Config detail."""
        config = Config(gzip_pages=True)
        path = tmp_path / "a.html"
        write_page(path, "<html>привет</html>", config)

        assert not path.exists()
        assert (tmp_path / "a.html.gz").exists()
        assert read_page(path) == "<html>привет</html>"

    def test_page_exists_accepts_either_form(self, tmp_path):
        touch(tmp_path, "a.html.gz")

        assert page_exists(tmp_path / "a.html")
        assert not page_exists(tmp_path / "b.html")

    def test_creates_missing_parent_directories(self, tmp_path):
        path = tmp_path / "deep" / "deeper" / "a.html"
        write_page(path, "x", Config())

        assert path.read_text(encoding="utf-8") == "x"


class TestListing:
    def test_snapshots_are_sorted_by_stem(self, tmp_path):
        for name in ("scroll_0010.html", "scroll_0002.html", "scroll_0001.html"):
            touch(tmp_path, name)

        assert [p.name for p in list_snapshots(tmp_path)] == [
            "scroll_0001.html",
            "scroll_0002.html",
            "scroll_0010.html",
        ]

    def test_the_compressed_copy_wins_when_both_exist(self, tmp_path):
        # `compress` writes the .gz before deleting the original, so both can be present.
        touch(tmp_path, "scroll_0001.html")
        touch(tmp_path, "scroll_0001.html.gz")

        assert [p.name for p in list_snapshots(tmp_path)] == ["scroll_0001.html.gz"]

    def test_the_final_snapshot_is_part_of_the_listing(self, tmp_path):
        touch(tmp_path, "scroll_0000.html")
        touch(tmp_path, "scroll_0001_final.html")

        assert len(list_snapshots(tmp_path)) == 2

    def test_list_pages_takes_direct_children_only(self, tmp_path):
        touch(tmp_path, "wall-1_2.html")
        touch(tmp_path / "sub", "wall-1_3.html")

        assert [p.name for p in list_pages(tmp_path)] == ["wall-1_2.html"]

    def test_listing_a_missing_directory_is_empty(self, tmp_path):
        assert list_snapshots(tmp_path / "nope") == []
        assert list_pages(tmp_path / "nope") == []


def read_gz(path) -> str:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return f.read()


class TestCompressPages:
    def test_replaces_the_original_by_default(self, tmp_path):
        touch(tmp_path, "a.html", "<html>привет</html>")

        assert compress_pages(tmp_path) == (1, 0)
        assert not (tmp_path / "a.html").exists()
        assert read_gz(tmp_path / "a.html.gz") == "<html>привет</html>"

    def test_no_delete_keeps_both_forms(self, tmp_path):
        touch(tmp_path, "scroll_0001.html", "<html>привет</html>")

        assert compress_pages(tmp_path, delete_originals=False) == (1, 0)
        assert (tmp_path / "scroll_0001.html").exists()
        assert read_gz(tmp_path / "scroll_0001.html.gz") == "<html>привет</html>"
        # The pair collapses onto the compressed copy, exactly as mid-run (see TestListing).
        assert [p.name for p in list_snapshots(tmp_path)] == ["scroll_0001.html.gz"]

    def test_an_existing_counterpart_is_skipped_not_rewritten(self, tmp_path):
        touch(tmp_path, "a.html", "plain")
        touch(tmp_path, "a.html.gz", "already compressed")

        assert compress_pages(tmp_path) == (0, 1)
        assert read_gz(tmp_path / "a.html.gz") == "already compressed"
        assert (tmp_path / "a.html").exists()  # a skip never deletes either

    def test_no_delete_skips_the_same_way(self, tmp_path):
        touch(tmp_path, "a.html", "plain")
        touch(tmp_path, "a.html.gz", "already compressed")

        assert compress_pages(tmp_path, delete_originals=False) == (0, 1)
        assert read_gz(tmp_path / "a.html.gz") == "already compressed"

    def test_recurses_into_subdirectories(self, tmp_path):
        touch(tmp_path, "a.html")
        touch(tmp_path / "posts" / "deeper", "b.html")

        assert compress_pages(tmp_path, delete_originals=False) == (2, 0)
        assert (tmp_path / "posts" / "deeper" / "b.html.gz").exists()
        assert (tmp_path / "posts" / "deeper" / "b.html").exists()


class TestDecompressPages:
    def test_replaces_the_original_by_default(self, tmp_path):
        touch(tmp_path, "a.html.gz", "<html>привет</html>")

        assert decompress_pages(tmp_path) == (1, 0)
        assert not (tmp_path / "a.html.gz").exists()
        assert (tmp_path / "a.html").read_text(encoding="utf-8") == "<html>привет</html>"

    def test_no_delete_keeps_both_forms(self, tmp_path):
        touch(tmp_path, "scroll_0001.html.gz", "<html>привет</html>")

        assert decompress_pages(tmp_path, delete_originals=False) == (1, 0)
        assert (tmp_path / "scroll_0001.html.gz").exists()
        assert (tmp_path / "scroll_0001.html").read_text(encoding="utf-8") == "<html>привет</html>"
        assert [p.name for p in list_snapshots(tmp_path)] == ["scroll_0001.html.gz"]

    def test_an_existing_counterpart_is_skipped_not_rewritten(self, tmp_path):
        touch(tmp_path, "a.html.gz", "compressed")
        touch(tmp_path, "a.html", "already plain")

        assert decompress_pages(tmp_path) == (0, 1)
        assert (tmp_path / "a.html").read_text(encoding="utf-8") == "already plain"
        assert (tmp_path / "a.html.gz").exists()

    def test_no_delete_skips_the_same_way(self, tmp_path):
        touch(tmp_path, "a.html.gz", "compressed")
        touch(tmp_path, "a.html", "already plain")

        assert decompress_pages(tmp_path, delete_originals=False) == (0, 1)
        assert (tmp_path / "a.html").read_text(encoding="utf-8") == "already plain"

    def test_recurses_into_subdirectories(self, tmp_path):
        touch(tmp_path, "a.html.gz")
        touch(tmp_path / "posts" / "deeper", "b.html.gz")

        assert decompress_pages(tmp_path, delete_originals=False) == (2, 0)
        assert (tmp_path / "posts" / "deeper" / "b.html").exists()
        assert (tmp_path / "posts" / "deeper" / "b.html.gz").exists()


class TestSnapshotNumbering:
    """What lets an interrupted scroll add to a directory instead of overwriting it."""

    def test_reads_the_index_off_either_extension(self, tmp_path):
        assert snapshot_index(tmp_path / "scroll_0007.html") == 7
        assert snapshot_index(tmp_path / "scroll_0007_final.html.gz") == 7

    def test_anything_unnumbered_has_no_index(self, tmp_path):
        assert snapshot_index(tmp_path / "capture.jsonl") is None
        assert snapshot_index(tmp_path / "wall-1_2.html") is None

    def test_an_empty_directory_starts_at_zero(self, tmp_path):
        assert next_snapshot_index(tmp_path) == 0
        assert next_snapshot_index(tmp_path / "nope") == 0

    def test_continues_past_the_highest_index(self, tmp_path):
        touch(tmp_path, "scroll_0000.html")
        touch(tmp_path, "scroll_0009.html")
        touch(tmp_path, "scroll_0002.html")

        # 10, not 3: gaps do not matter, only that nothing already there is overwritten.
        assert next_snapshot_index(tmp_path) == 10

    def test_the_final_marker_counts_too(self, tmp_path):
        touch(tmp_path, "scroll_0004_final.html.gz")

        assert next_snapshot_index(tmp_path) == 5


class TestUnfinalizeSnapshots:
    def test_turns_the_marker_back_into_a_snapshot(self, tmp_path):
        touch(tmp_path, "scroll_0007_final.html", "kept")

        assert unfinalize_snapshots(tmp_path) == 1
        assert not has_final_snapshot(tmp_path)
        # the snapshot is data — a force re-scroll clears the claim, not the content
        assert (tmp_path / "scroll_0007.html").read_text(encoding="utf-8") == "kept"

    def test_keeps_the_compressed_extension(self, tmp_path):
        touch(tmp_path, "scroll_0007_final.html.gz")

        unfinalize_snapshots(tmp_path)

        assert (tmp_path / "scroll_0007.html.gz").exists()

    def test_drops_the_marker_rather_than_clobbering_a_real_file(self, tmp_path):
        touch(tmp_path, "scroll_0007.html", "the plain one")
        touch(tmp_path, "scroll_0007_final.html", "the marker")

        unfinalize_snapshots(tmp_path)

        assert (tmp_path / "scroll_0007.html").read_text(encoding="utf-8") == "the plain one"
        assert not has_final_snapshot(tmp_path)

    def test_nothing_to_do_is_not_an_error(self, tmp_path):
        assert unfinalize_snapshots(tmp_path) == 0


class TestFinalSnapshot:
    def test_detects_the_marker(self, tmp_path):
        touch(tmp_path, "scroll_0007_final.html")

        assert has_final_snapshot(tmp_path)

    def test_detects_a_compressed_marker(self, tmp_path):
        touch(tmp_path, "scroll_0007_final.html.gz")

        assert has_final_snapshot(tmp_path)

    def test_an_unfinished_scroll_is_not_final(self, tmp_path):
        touch(tmp_path, "scroll_0000.html")
        touch(tmp_path, "scroll_0001.html")

        assert not has_final_snapshot(tmp_path)

    def test_a_missing_directory_is_not_final(self, tmp_path):
        assert not has_final_snapshot(tmp_path / "nope")
