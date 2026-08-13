import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


def configure_logging(level: int = logging.INFO, log_file: Path | None = None, *, to_stdout: bool = True) -> None:
    """Send logs to stdout, to a file, or both.

    *level* comes from the ``-v`` / ``-q`` flags every subcommand carries. A run this long
    is worth a transcript, so ``--log-file`` writes the same lines at DEBUG regardless of the
    console level — the console stays readable while the file keeps what a post-mortem needs.
    """
    if to_stdout:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(logging.Formatter(_FORMAT))
        stream.setLevel(level)
        logging.root.addHandler(stream)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(_FORMAT))
        file_handler.setLevel(logging.DEBUG)
        logging.root.addHandler(file_handler)

    logging.root.setLevel(min(level, logging.DEBUG if log_file is not None else level))
