import logging
import sys

from src.cli.cli import build_parser, logging_level
from src.config import ConfigError
from src.logger import configure_logging

log = logging.getLogger(__name__)


def main() -> None:
    # Parsed before logging is configured, so that -v / -q / --log-file can shape it.
    # argparse reports its own errors on stderr and never needs a logger.
    args = build_parser().parse_args()
    configure_logging(logging_level(args), getattr(args, "log_file", None))

    try:
        args.func(args)
    except ConfigError as exc:
        # Something wrong with what was asked for — a bad --entity-name, a command with
        # nothing to work on. Report it the way argparse would, with no traceback.
        # Deliberately *not* bare ValueError: that also caught every parse failure deep in
        # a run and presented it as a mistyped flag.
        log.error("%s", exc)
        sys.exit(2)
    except KeyboardInterrupt:
        log.warning("Interrupted.")
        sys.exit(130)


if __name__ == "__main__":
    main()
