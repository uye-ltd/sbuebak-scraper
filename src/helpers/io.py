"""Page I/O helpers: write/read HTML files with optional gzip compression."""

import gzip
import re
from pathlib import Path

from src.config import Config

# Snapshot left behind by a scroll that ran to completion; its presence is what makes
# `scroll_loop` skip a directory on the next run.
FINAL_SNAPSHOT_GLOB = "scroll_*_final"

# scroll_0007.html / scroll_0007_final.html.gz → 7. The index is what lets an interrupted
# scroll carry on past the snapshots it already wrote instead of overwriting them.
_SNAPSHOT_INDEX_RE = re.compile(r"^scroll_(\d+)")

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _gz(path: Path) -> Path:
    """Return the .gz sibling of a plain .html path."""
    return path.parent / (path.name + ".gz")


def _matching_pages(directory: Path, pattern: str) -> list[Path]:
    """Paths matching ``<pattern>.html`` or ``<pattern>.html.gz``, sorted by stem.

    Both extensions can exist for the same page — `compress` writes the ``.gz`` before
    deleting the original — so they are collapsed onto one entry, the compressed one.
    """
    found: dict[str, Path] = {}
    for suffix in (".html", ".html.gz"):  # .gz second, so it wins
        for path in directory.glob(pattern + suffix):
            found[page_stem(path)] = path

    return [found[stem] for stem in sorted(found)]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def write_page(path: Path, html: str, config: Config) -> None:
    """Write an HTML page to disk; uses gzip if config.gzip_pages is True."""
    if config.gzip_pages:
        dest = _gz(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(dest, "wt", encoding="utf-8") as f:
            f.write(html)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")


def read_page(path: Path) -> str:
    """Read an HTML page; checks for a .gz sibling first, then falls back to plain."""
    gz = _gz(path)
    if gz.exists():
        with gzip.open(gz, "rt", encoding="utf-8") as f:
            return f.read()

    return path.read_text(encoding="utf-8")


def page_exists(path: Path) -> bool:
    """True if the page exists as plain HTML or as a gzipped file."""
    return path.exists() or _gz(path).exists()


def list_snapshots(directory: Path, pattern: str = "scroll_*") -> list[Path]:
    """Scroll snapshot paths, sorted by name."""
    return _matching_pages(directory, pattern)


def list_pages(directory: Path) -> list[Path]:
    """Individual page paths (direct children only), sorted by name."""
    return _matching_pages(directory, "*")


def has_final_snapshot(directory: Path) -> bool:
    """True if *directory* holds the marker left by a scroll that ran to completion.

    ``scroll_loop`` skips a directory that has one, so this is also what `status` reports
    as "scroll finalized" — the two must agree on what finished means.
    """
    return bool(_matching_pages(directory, FINAL_SNAPSHOT_GLOB)) if directory.exists() else False


def final_snapshots(directory: Path) -> list[Path]:
    """The finalized-scroll markers themselves, for a `force` re-scroll to clear."""
    return _matching_pages(directory, FINAL_SNAPSHOT_GLOB)


def snapshot_index(path: Path) -> int | None:
    """The ``NNNN`` of a ``scroll_NNNN[_final].html[.gz]`` snapshot, or None."""
    match = _SNAPSHOT_INDEX_RE.match(page_stem(path))
    return int(match.group(1)) if match else None


def next_snapshot_index(directory: Path) -> int:
    """Where a scroll should start numbering so it adds to *directory* instead of over it.

    Snapshots are the only record of what a virtualized page ever showed (the wall) or of
    what a collection contains (audios), so an interrupted scroll must not delete them and a
    resumed one must not overwrite them — it continues past the highest index present.
    """
    indices = [index for path in list_snapshots(directory) if (index := snapshot_index(path)) is not None]

    return max(indices) + 1 if indices else 0


def unfinalize_snapshots(directory: Path) -> int:
    """Turn finalized markers back into plain snapshots, returning how many were renamed.

    What a ``force`` re-scroll needs: the marker has to stop saying "this directory is
    complete" before the new pass starts, but the snapshot itself is data and is kept. If a
    plain file of that name somehow already exists, the marker is dropped rather than
    clobbering it.
    """
    renamed = 0
    for path in final_snapshots(directory):
        plain = path.parent / path.name.replace("_final", "", 1)
        if plain.exists():
            path.unlink()
        else:
            path.rename(plain)
        renamed += 1

    return renamed


def page_stem(path: Path) -> str:
    """Strip .html or .html.gz extension from a page filename, returning the bare stem."""
    name = path.name
    if name.endswith(".html.gz"):
        return name[:-8]
    if name.endswith(".html"):
        return name[:-5]
    return name


def compress_pages(directory: Path, *, delete_originals: bool = True) -> tuple[int, int]:
    """
    Recursively gzip every .html file under *directory*.

    Skips files that already have a .html.gz sibling.
    Deletes the original .html after successful compression, unless *delete_originals* is
    False — keeping both is safe, because `_matching_pages` collapses the pair onto the
    compressed one exactly as it does mid-run.
    Returns (compressed, skipped).
    """
    compressed, skipped = 0, 0
    for html_path in sorted(directory.rglob("*.html")):
        gz_path = _gz(html_path)
        if gz_path.exists():
            skipped += 1
            continue
        with open(html_path, "rb") as src, gzip.open(gz_path, "wb") as dst:
            dst.write(src.read())
        if delete_originals:
            html_path.unlink()
        compressed += 1

    return compressed, skipped


def decompress_pages(directory: Path, *, delete_originals: bool = True) -> tuple[int, int]:
    """
    Recursively gunzip every .html.gz file under *directory*.

    Skips files whose plain .html sibling already exists.
    Deletes the .html.gz after successful decompression, unless *delete_originals* is False.
    Returns (decompressed, skipped).
    """
    decompressed = skipped = 0
    for gz_path in sorted(directory.rglob("*.html.gz")):
        html_path = gz_path.parent / gz_path.name[:-3]  # strip .gz
        if html_path.exists():
            skipped += 1
            continue
        with gzip.open(gz_path, "rb") as src, open(html_path, "wb") as dst:
            dst.write(src.read())
        if delete_originals:
            gz_path.unlink()
        decompressed += 1

    return decompressed, skipped
