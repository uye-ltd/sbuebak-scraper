import json
import logging
from argparse import ArgumentParser, Namespace
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

from src.capture import load_captured_members
from src.cli.common import add_owner_args, add_scope_args, owner_from_args
from src.cli.types import CommandName
from src.config import Config
from src.helpers.io import has_final_snapshot, list_pages, list_snapshots
from src.scrapers.audios import extract_tracks_from_scrolls
from src.scrapers.playlists import extract_playlists_from_scrolls
from src.scrapers.posts import extract_post_ids_from_scrolls

log = logging.getLogger(__name__)

# Every pipeline that writes into data/{scope}/. `audios` was missing, so an audio-collection
# scrape reported a row of dashes as though nothing had ever been collected.
_PIPELINES = ("posts", "playlists", "subscribers", "audios")

_HEADERS = ("parser", "scrolls pages", "scroll finalized", "indiv. pages", "final json", "images")
_WIDTHS = (13, 14, 17, 13, 14, 12)

# --deep only. Kept out of the default table because it re-reads every snapshot: ~20 s for
# the wall's 431, against an otherwise instant command.
_DEEP_HEADER = "discovered"
_DEEP_WIDTH = 12


def _count_json_entries(path: Path, key: str) -> str:
    """How many records ``{name}.json`` holds, under its own ``{name}`` key.

    Keyed on the pipeline being reported rather than on the first recognised key in the
    file: an ``audios.json`` written before the audios/playlists split still carries a
    ``playlists`` array, and a first-match scan reported *its* length — 22 playlists in
    place of 5156 tracks.
    """
    if not path.exists():
        return "-"
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return "? (parse error)"

    records = data if isinstance(data, list) else (data or {}).get(key)

    return f"{len(records):,} entries" if isinstance(records, list) else "? (unknown fmt)"


def _count_files(directory: Path) -> int:
    return sum(1 for p in directory.glob("*") if p.is_file()) if directory.exists() else 0


def _discovered(config: Config, name: str) -> str:
    """How many items the *discovery* phase knows about, versus what has been fetched.

    The question "is this scrape finished?" is not answerable from the file counts alone: a
    wall scroll that found 1582 posts next to 1075 downloaded pages looks exactly like a
    complete run until the two numbers are put side by side. Each pipeline's own extractor
    is the authority, so this reuses them rather than re-deriving anything.
    """
    counts = {
        "posts": lambda: len(extract_post_ids_from_scrolls(config)),
        "playlists": lambda: len(extract_playlists_from_scrolls(config)),
        "audios": lambda: len(extract_tracks_from_scrolls(config)),
        "subscribers": lambda: len(load_captured_members(config)[0]),
    }
    if name not in counts:
        return "-"
    try:
        found = counts[name]()
    except OSError as exc:  # an unreadable snapshot should not take the whole table down
        log.warning("Could not count discovered %s: %s", name, exc)
        return "?"

    return f"{found:,} ids" if found else "-"


def _row(config: Config, name: str, deep: bool) -> tuple[str, ...]:
    scrolls = list_snapshots(config.scrolls_dir(name))
    pages = list_pages(config.individual_pages_dir(name))
    images = _count_files(config.images_dir(name))

    row = (
        name,
        f"{len(scrolls):,} files" if scrolls else "-",
        ("True" if has_final_snapshot(config.scrolls_dir(name)) else "False") if scrolls else "-",
        f"{len(pages):,} files" if pages else "-",
        _count_json_entries(config.json_path(name), name),
        f"{images:,} files" if images else "-",
    )

    return row + (_discovered(config, name),) if deep else row


class StatusCommand:
    name: ClassVar[CommandName] = "status"
    help: ClassVar[str] = "Show scraping status for a community slug or an audio collection"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        add_scope_args(parser)
        # An audio collection lives under data/audios{owner}/, so without these the audios
        # row was always dashes unless the user knew to spell --entity-name audios79176324.
        add_owner_args(parser)
        parser.add_argument(
            "--deep",
            action="store_true",
            help="Also count what each discovery phase found (re-reads every snapshot; slow)",
        )

    @staticmethod
    def run(args: Namespace) -> None:
        config = Config(
            community_slug=args.community_slug,
            entity_name=args.entity_name,
            base_data_dir=args.data_dir,
            base_pages_dir=args.pages_dir,
        )
        # `replace`, never assignment: scope lands in a filesystem path and only
        # __post_init__ validates it (see Config.check_dir_name).
        if owner := owner_from_args(args):
            config = replace(config, scope=f"audios{owner}")

        headers = _HEADERS + (_DEEP_HEADER,) if args.deep else _HEADERS
        widths = _WIDTHS + (_DEEP_WIDTH,) if args.deep else _WIDTHS

        separator = "+-" + "-+-".join("-" * w for w in widths) + "-+"
        row_format = "| " + " | ".join(f"{{:<{w}}}" for w in widths) + " |"

        print(f"\nStatus for: {config.scope_key}")
        print(separator)
        print(row_format.format(*headers))
        print(separator)
        for name in _PIPELINES:
            print(row_format.format(*_row(config, name, args.deep)))
        print(separator)
        print()
