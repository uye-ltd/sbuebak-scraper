"""DOM text / number extraction utilities shared across parsers."""

import copy
import re

from bs4 import NavigableString, Tag

from src.helpers.vktext import normalize

_BLOCK_TAGS = ("div", "p", "li", "blockquote")


def get_text(tag: Tag | None) -> str:
    if tag is None:
        return ""
    return tag.get_text(separator=" ", strip=True)


def get_multiline_text(tag: Tag | None) -> str:
    """Extract text with line structure intact.

    ``get_text`` flattens ``<br>`` and block boundaries into spaces, which loses
    paragraph breaks.  This inserts a newline for each ``<br>`` and around each
    block-level element, then normalises the result the same way VK's API text is.
    """
    if tag is None:
        return ""

    node = copy.copy(tag)
    for br in node.find_all("br"):
        br.replace_with(NavigableString("\n"))
    for block in node.find_all(_BLOCK_TAGS):
        block.insert_before(NavigableString("\n"))
        block.insert_after(NavigableString("\n"))

    return normalize(node.get_text(separator=""))


def get_int(tag: Tag | None) -> int:
    if tag is None:
        return 0
    raw = tag.get_text(strip=True).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    raw = raw.strip()
    try:
        if raw.upper().endswith("K"):
            return int(float(raw[:-1]) * 1_000)
        if raw.upper().endswith("M"):
            return int(float(raw[:-1]) * 1_000_000)
        return int(raw.replace(".", ""))
    except ValueError:
        return 0


_BACKGROUND_URL = re.compile(r'background-image:\s*url\(\s*["\']?(?P<url>[^"\')]+)')


def image_src(tag: Tag | None) -> str | None:
    """The picture a rendered element shows, from an ``<img src>`` or a CSS background.

    VK draws some images as real ``<img>`` elements (comment attachments) and others as a
    ``background-image`` on a sized ``<div>`` (playlist covers, both on the listing and on
    a playlist's own page), so both have to be looked for.  Only ``http(s)`` sources are
    returned — a lazily-mounted element renders a ``data:`` placeholder, which is not the
    image and must not be mistaken for it.
    """
    if tag is None:
        return None

    for img in ([tag] if tag.name == "img" else []) + tag.find_all("img", src=True):
        src = str(img.get("src") or "")
        if src.startswith("http"):
            return src

    for el in ([tag] if tag.get("style") else []) + tag.find_all(style=True):
        if m := _BACKGROUND_URL.search(str(el.get("style") or "")):
            url = m.group("url").strip()
            if url.startswith("http"):
                return url

    return None


def comment_level(wrapper: Tag) -> int:
    """Extract --comment-layout-level CSS variable value from a wrapper div."""
    style = wrapper.get("style") or ""
    m = re.search(r"--comment-layout-level:\s*(\d+)", str(style))
    return int(m.group(1)) if m else 0
