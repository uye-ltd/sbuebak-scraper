"""Normalise VK post text and split off the review's trailing service block.

VK's API returns post text with its own inline markup and HTML entities:

    [#alias|vk.com/audios-109302706?alb...|https://vk.com/audios-109302706?album_id=74705550]
    [id79176324|Игорю]
    &#923;&#941;&#957;&#945;

``normalize`` resolves all of that, keeping real newlines intact.

Uyebar reviews end in a fixed service block that ``split_service_info`` peels off:

    <body>

    полный альбом:
    https://vk.com/audios-109302706?album_id=74705550

    American Music Club        ← artist
    Mercury, 1993              ← album, year
    (Virgin/Reprise)           ← label

    #mope_rock #slowcore …     ← tags

Every part is optional — announcements and podcast posts have no block at all.
"""

import html as html_lib
import re
from dataclasses import dataclass, field

# [#alias|display text|https://real.url] → the real URL
_ALIAS_RE = re.compile(r"\[#alias\|[^|\]]*\|([^\]]+)\]")
# [id123|Name] / [club123|Name] / [public123|Name] → Name
_MENTION_RE = re.compile(r"\[(?:id|club|public|event)\d+\|([^\]]+)\]")

# NBSP → space; zero-width space and BOM dropped entirely
_INVISIBLES = {0x00A0: " ", 0x200B: None, 0xFEFF: None}

_TRAILING_SPACE_RE = re.compile(r"[ \t]+$", re.MULTILINE)
_BLANK_RUN_RE = re.compile(r"\n{3,}")

# "Mercury, 1993" — a trailing parenthetical such as "(+1995/2005 reissues)" is allowed
_ALBUM_RE = re.compile(r"^(?P<album>.+?),\s*(?P<year>1[89]\d\d|20\d\d)\s*(?:\([^()]*\))?\s*$")
_LABEL_RE = re.compile(r"^\((?P<label>.+)\)\s*$")
_TAG_RE = re.compile(r"#([^\s#,.;!?()\[\]]+)")
_URL_RE = re.compile(r"^https?://\S+$")
# A short label line directly above a bare link: "полный альбом:", "(не)полный
# альбом:", "Apple Music:" — navigation, not part of the review.
_LINK_LABEL_MAX_LEN = 40

_QUOTES = "\"'«»“”„"


@dataclass
class ReleaseInfo:
    """Structured metadata peeled off the tail of a review post."""

    artist: str | None = None
    album: str | None = None
    year: int | None = None
    label: str | None = None
    tags: list[str] = field(default_factory=list)
    album_url: str | None = None


def normalize(raw: str) -> str:
    """Resolve VK inline markup and entities; keep newlines, drop NBSP."""
    if not raw:
        return ""

    text = _ALIAS_RE.sub(lambda m: m.group(1).strip(), raw)
    text = _MENTION_RE.sub(lambda m: m.group(1).strip(), text)
    text = html_lib.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.translate(_INVISIBLES)
    text = _TRAILING_SPACE_RE.sub("", text)
    text = _BLANK_RUN_RE.sub("\n\n", text)

    return text.strip()


def _is_tag_line(line: str) -> bool:
    """True if every whitespace-separated token on the line is a hashtag."""
    tokens = line.split()
    return bool(tokens) and all(t.startswith("#") for t in tokens)


def _is_link_label(line: str) -> bool:
    """True for a short caption line introducing a link, e.g. "полный альбом:"."""
    stripped = line.strip()
    return stripped.endswith(":") and len(stripped) <= _LINK_LABEL_MAX_LEN


def _skip_blanks_back(lines: list[str], i: int) -> int:
    while i > 0 and not lines[i - 1].strip():
        i -= 1
    return i


def split_service_info(text: str) -> tuple[str, ReleaseInfo]:
    """Split *text* into (body, release info), parsing the tail block bottom-up.

    Returns the text unchanged with an empty ReleaseInfo when no ``Album, YYYY``
    line is present — the whole block is anchored on it.
    """
    release = ReleaseInfo()
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return text, release

    i = len(lines)

    if _is_tag_line(lines[i - 1]):
        tags = _TAG_RE.findall(lines[i - 1])
        i -= 1
    else:
        tags = []

    i = _skip_blanks_back(lines, i)
    if i > 0 and (m := _LABEL_RE.match(lines[i - 1].strip())):
        label = m.group("label").strip()
        i -= 1
    else:
        label = None

    i = _skip_blanks_back(lines, i)
    if not (i > 0 and (m := _ALBUM_RE.match(lines[i - 1].strip()))):
        # No release block — the whole tail was a false positive, keep text whole.
        return text, release

    release.tags = tags
    release.label = label
    release.album = m.group("album").strip().strip(_QUOTES).strip()
    release.year = int(m.group("year"))
    i -= 1

    if i > 0 and lines[i - 1].strip():
        release.artist = lines[i - 1].strip()
        i -= 1

    body = lines[:i]
    while body and not body[-1].strip():
        body.pop()

    # Strip every trailing "<short label>:" + bare-URL pair; the first one found is
    # the album link ("полный альбом:"), later ones are mirrors ("Apple Music:").
    while len(body) >= 2 and _URL_RE.match(body[-1].strip()) and _is_link_label(body[-2]):
        release.album_url = body[-1].strip()
        del body[-2:]
        while body and not body[-1].strip():
            body.pop()

    return "\n".join(body).strip(), release
