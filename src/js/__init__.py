"""Browser-side scripts, kept as ``.js`` files rather than Python string literals.

These run inside VK's own page — two as CDP init scripts injected before VK's bundle, the
rest as ``execute_script`` bodies. They used to live as multi-hundred-character Python
strings with their parameters spliced in by ``str.replace``, which meant no highlighting,
no linting, and a template placeholder that a stray edit could silently leave unsubstituted.
"""

from functools import cache
from importlib.resources import files
from typing import Literal

ScriptName = Literal[
    "api_recorder",
    "audios_link_href",
    "community_page_ready",
    "modal_scroll_host",
    "music_ready",
]
"""The scripts in this package, by filename stem.

Nothing in this repo type-checks, so this alias is documentation and editor assistance rather
than an enforced constraint — ``tests/test_js.py`` is what actually holds it to the files on
disk, in both directions.
"""


def available() -> list[str]:
    """The script stems actually present, sorted.

    ``iterdir`` rather than ``glob``: only the former is part of the ``Traversable`` protocol
    ``importlib.resources`` guarantees, so this keeps working if the package is ever loaded
    from somewhere that is not a plain directory.
    """
    return sorted(
        entry.name.removesuffix(".js") for entry in files(__package__).iterdir() if entry.name.endswith(".js")
    )


@cache
def read_js(name: ScriptName) -> str:
    """Source of ``src/js/{name}.js``.

    Cached: each script is read once per process and injected many times — the recorder
    goes in on every page load.

    An unknown name is a ``ValueError`` naming the real scripts, not the bare
    ``FileNotFoundError`` this used to raise. These are injected deep inside a run — the
    followers modal, a scroll already past a manual login — so the failure needs to say what
    was actually wrong. ``@cache`` does not memoise exceptions, so a bad name keeps raising.
    """
    script = files(__package__) / f"{name}.js"
    if not script.is_file():
        raise ValueError(f"unknown script {name!r}; available: {', '.join(available())}")

    return script.read_text(encoding="utf-8")
