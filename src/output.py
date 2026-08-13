"""Serialise collected records to JSON and CSV.

Every command writes the same two artefacts — ``data/{scope}/{name}.json`` and, where a flat
view makes sense, ``data/{scope}/{name}.csv`` — so the writing itself lives here rather than
being open-coded once per command (three commands had their own copy of the same
``mkdir`` + ``json.dump`` pair) or hidden in ``models.py``, which should only describe shapes.

Column order in the ``*_CSV_FIELDS`` lists is part of the output contract: people open these
in a spreadsheet. They are written out by hand rather than derived from the dataclasses so
that reordering a field in ``models.py`` cannot silently reshuffle somebody's columns.
"""

import csv
import json
import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class HasDict(Protocol):
    def to_dict(self) -> dict: ...


POST_CSV_FIELDS = [
    "id",
    "author",
    "author_url",
    "date_raw",
    "timestamp",
    "text_raw",
    "text",
    "artist",
    "album",
    "year",
    "label",
    "tags",
    "likes",
    "comments",
    "reposts",
    "views",
    "attachments",
    "post_url",
    "signer",
    "signer_url",
    "comment_list",
]

SUBSCRIBER_CSV_FIELDS = [
    "name",
    "url",
    "id",
    "domain",
    "first_name",
    "last_name",
    "is_closed",
    "can_access_closed",
    "photo",
    "image_path",
]

TRACK_CSV_FIELDS = ["id", "artist", "title", "duration", "date"]


def write_json(payload: dict, path: Path) -> None:
    """Write *payload* as indented UTF-8 JSON, creating the parent directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def write_csv(rows: Iterable[dict], fields: list[str], path: Path) -> None:
    """Write *rows* as CSV with *fields* as the header, missing keys rendered empty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def write_records_csv(records: Iterable[HasDict], fields: list[str], path: Path) -> None:
    """CSV of records that serialise through ``to_dict`` — subscribers, tracks."""
    write_csv((record.to_dict() for record in records), fields, path)
