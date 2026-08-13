"""The on-disk API capture log — ``pages/{command}/{scope}/api/capture.jsonl``.

The write side of what ``parsers/apicapture`` reads. Three of the four commands keep one:
`subscribers`, where it *is* the record (members never appear in any page); `audios`, where
it enriches the rendered rows; and `playlists` for an owner, where it is the only source of
the ``access_key`` a private playlist needs in its URL.

It lived in ``scrapers/subscribers`` until two sibling command modules had to import it from
there. Nothing about appending a recorded response is specific to members.
"""

import json
import logging
import re
from pathlib import Path

from src.config import Config
from src.models import Subscriber
from src.parsers.apicapture import read_capture
from src.parsers.subscribers import parse_members_capture

log = logging.getLogger(__name__)

# Marks a capture entry synthesised from a page's prefetch cache rather than recorded off
# the wire. Written in the same shape so there is exactly one on-disk format to parse.
SEED_URL = "prefetch://groups.getMembers"

# VK's member requests carry the logged-in user's access_token in the query string or form
# body. Only the `filter` param is needed downstream, so the credential is stripped before
# anything reaches disk — a capture log is a debugging artefact people paste around.
_SECRET_RE = re.compile(
    r"((?:access_token|client_secret|sig)(?:=|\"\s*:\s*\"))[^&\"\s]+",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Blank out credentials in a recorded request url/body."""
    return _SECRET_RE.sub(r"\1<redacted>", text)


def append_capture(path: Path, entries: list[dict]) -> None:
    """Append recorder entries to the JSONL capture log, one object per line."""
    if not entries:
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for entry in entries:
            safe = dict(entry)
            for field in ("url", "body"):
                if isinstance(safe.get(field), str):
                    safe[field] = redact_secrets(safe[field])
            f.write(json.dumps(safe, ensure_ascii=False) + "\n")


def load_captured_members(config: Config) -> tuple[list[Subscriber], int | None]:
    """Members and reported total recovered from the capture log on disk."""
    return parse_members_capture(read_capture(config.capture_path("subscribers")))
