import logging
from argparse import ArgumentParser, Namespace
from pathlib import Path
from typing import ClassVar

from src.cli.types import CommandName
from src.config import ConfigError
from src.helpers.io import compress_pages, decompress_pages

log = logging.getLogger(__name__)


def _add_compress_args(p: ArgumentParser) -> None:
    p.add_argument(
        "--pages-dir",
        type=Path,
        default=Path("pages"),
        metavar="DIR",
        help="Pages directory (default: %(default)s)",
    )
    p.add_argument(
        "--no-delete",
        action="store_true",
        help="Keep the source files instead of deleting them after converting",
    )


class CompressCommand:
    name: ClassVar[CommandName] = "compress"
    help: ClassVar[str] = "Compress all .html snapshots in pages/ to .html.gz and delete originals"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        _add_compress_args(parser)

    @staticmethod
    def run(args: Namespace) -> None:
        if not args.pages_dir.exists():
            raise ConfigError(f"Pages directory not found: {args.pages_dir}")

        compressed, skipped = compress_pages(directory=args.pages_dir, delete_originals=not args.no_delete)
        log.info(
            "Compressed %d files, skipped %d (already had .gz sibling).%s",
            compressed,
            skipped,
            " Originals kept." if args.no_delete else "",
        )


class UncompressCommand:
    name: ClassVar[CommandName] = "uncompress"
    help: ClassVar[str] = "Uncompress all .html.gz snapshots in pages/ and delete the originals"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        _add_compress_args(parser)

    @staticmethod
    def run(args: Namespace) -> None:
        if not args.pages_dir.exists():
            raise ConfigError(f"Pages directory not found: {args.pages_dir}")

        decompressed, skipped = decompress_pages(directory=args.pages_dir, delete_originals=not args.no_delete)
        log.info(
            "Decompressed %d files, skipped %d (plain .html already existed).%s",
            decompressed,
            skipped,
            " Originals kept." if args.no_delete else "",
        )
