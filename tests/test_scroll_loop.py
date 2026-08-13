"""The generic scroll driver: when it stops, and what it is allowed to destroy.

Two invariants, both of which have cost real scrapes:

* **it stops only when the page is both at the bottom and no longer producing items.**
  Counting bottom-hits alone ends a scroll that is still yielding, and the short result is
  indistinguishable from a complete one (CLAUDE.md trap 2).
* **it never deletes a snapshot.** The snapshots are the only record of what a virtualized
  page ever showed, so an interrupted run resumes past them instead of starting over — that
  used to cost the whole 431-snapshot wall scroll on any Ctrl-C.
"""

import pytest
from src.config import Config
from src.helpers.io import has_final_snapshot, list_snapshots
from src.scrapers import common
from src.scrapers.common import scroll_loop


class FakeDriver:
    """Enough of a WebDriver for the loop: a page source and the two scripts it runs."""

    def __init__(self, at_bottom: bool = True) -> None:
        self.at_bottom = at_bottom
        self.scrolls = 0
        self.page_source = "<html>page</html>"

    def execute_script(self, script: str, *args):
        if "scrollBy" in script or "scrollTop +=" in script:
            self.scrolls += 1
            return None
        return self.at_bottom


@pytest.fixture(autouse=True)
def no_sleeping(monkeypatch):
    monkeypatch.setattr(common.time, "sleep", lambda _seconds: None)


@pytest.fixture
def config() -> Config:
    return Config(max_unchanged_scrolls=2, scroll_pause_sec=0)


def counter(values: list[int]):
    """An on_html that returns *values* in order, then 0 forever."""
    remaining = list(values)

    def _on_html(_html: str) -> int:
        return remaining.pop(0) if remaining else 0

    return _on_html


def touch_snapshot(directory, name: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("<html>old</html>", encoding="utf-8")


class TestStopCondition:
    def test_stops_once_the_bottom_stops_yielding(self, tmp_path, config):
        scroll_loop(FakeDriver(at_bottom=True), tmp_path, config, counter([]))

        assert len(list_snapshots(tmp_path)) == config.max_unchanged_scrolls
        assert has_final_snapshot(tmp_path)

    def test_keeps_going_while_the_bottom_still_yields(self, tmp_path, config):
        # At the bottom on every step, but bringing new items for the first five — the old
        # counter ignored `new_count` and would have stopped after two.
        scroll_loop(FakeDriver(at_bottom=True), tmp_path, config, counter([3, 3, 3, 3, 3]))

        assert len(list_snapshots(tmp_path)) > config.max_unchanged_scrolls

    def test_never_at_the_bottom_runs_until_the_stop_fn_says_so(self, tmp_path, config):
        seen = {"n": 0}

        def _on_html(_html: str) -> int:
            seen["n"] += 1
            return 1

        scroll_loop(
            FakeDriver(at_bottom=False),
            tmp_path,
            config,
            _on_html,
            stop_fn=lambda: seen["n"] >= 4,
        )

        assert len(list_snapshots(tmp_path)) == 4

    def test_finalizes_the_last_snapshot_only(self, tmp_path, config):
        scroll_loop(FakeDriver(), tmp_path, config, counter([]))
        finalized = [p for p in list_snapshots(tmp_path) if "_final" in p.name]

        assert len(finalized) == 1
        assert finalized[0].name.startswith("scroll_0001")


class TestSnapshotsSurvive:
    def test_an_interrupted_scroll_resumes_past_what_it_wrote(self, tmp_path, config):
        touch_snapshot(tmp_path, "scroll_0000.html")
        touch_snapshot(tmp_path, "scroll_0001.html")

        scroll_loop(FakeDriver(), tmp_path, config, counter([]))
        names = [p.name for p in list_snapshots(tmp_path)]

        # the two originals are untouched, and the new pass numbered past them
        assert (tmp_path / "scroll_0000.html").read_text(encoding="utf-8") == "<html>old</html>"
        assert names == [
            "scroll_0000.html",
            "scroll_0001.html",
            "scroll_0002.html",
            "scroll_0003_final.html",
        ]

    def test_a_finalized_directory_is_skipped(self, tmp_path, config):
        touch_snapshot(tmp_path, "scroll_0007_final.html")
        driver = FakeDriver()

        scroll_loop(driver, tmp_path, config, counter([]))

        assert [p.name for p in list_snapshots(tmp_path)] == ["scroll_0007_final.html"]
        assert driver.scrolls == 0

    def test_force_rescrolls_without_discarding_the_record(self, tmp_path, config):
        touch_snapshot(tmp_path, "scroll_0007_final.html")

        scroll_loop(FakeDriver(), tmp_path, config, counter([]), force=True)
        names = [p.name for p in list_snapshots(tmp_path)]

        # the old marker becomes a plain snapshot — kept as data, no longer claiming the
        # directory is complete — and exactly one final marker remains, from this pass
        assert names == ["scroll_0007.html", "scroll_0008.html", "scroll_0009_final.html"]
        assert sum("_final" in name for name in names) == 1

    def test_a_gzipped_run_resumes_the_same_way(self, tmp_path):
        config = Config(max_unchanged_scrolls=2, scroll_pause_sec=0, gzip_pages=True)
        touch_snapshot(tmp_path, "scroll_0000.html.gz")

        scroll_loop(FakeDriver(), tmp_path, config, counter([]))

        assert [p.name for p in list_snapshots(tmp_path)] == [
            "scroll_0000.html.gz",
            "scroll_0001.html.gz",
            "scroll_0002_final.html.gz",
        ]
