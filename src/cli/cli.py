import logging
from argparse import ArgumentParser, Namespace
from pathlib import Path

from src.cli import commands
from src.cli.types import Command

log = logging.getLogger(__name__)


_COMMANDS: tuple[type[Command], ...] = (
    commands.PostsCommand,
    commands.PlaylistsCommand,
    commands.SubscribersCommand,
    commands.AudiosCommand,
    commands.CompressCommand,
    commands.UncompressCommand,
    commands.StatusCommand,
)


def _logging_parser() -> ArgumentParser:
    """Flags every subcommand inherits, added as a `parents=` parser.

    On the subcommands rather than the root parser so they can be written where people
    naturally type them — ``scraper posts -v``, not ``scraper -v posts``.
    """
    parser = ArgumentParser(add_help=False)
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Log at DEBUG (per-page detail, unhandled attachment types)",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Log warnings and errors only",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        metavar="FILE",
        help="Also write the full DEBUG log to FILE, whatever the console level is",
    )
    return parser


def logging_level(args: Namespace) -> int:
    """Console log level asked for by -v / -q; INFO when neither is given."""
    if getattr(args, "quiet", False):
        return logging.WARNING
    if getattr(args, "verbose", False):
        return logging.DEBUG
    return logging.INFO


def build_parser() -> ArgumentParser:
    parser = ArgumentParser(
        prog="scraper",
        description="Scrape VK community posts, playlists, subscribers, and audio collections.",
    )

    sub = parser.add_subparsers(dest="command", required=True)
    logging_args = _logging_parser()

    for command in _COMMANDS:
        subparser = sub.add_parser(name=command.name, help=command.help, parents=[logging_args])

        command.add_args(parser=subparser)

        subparser.set_defaults(func=command.run)

    return parser
