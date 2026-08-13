"""Extract VK's embedded API response from a saved page.

VK ships the data its React frontend would otherwise fetch inside a script tag:

    <script>window.cur = Object.assign(window.cur || {}, {"apiPrefetchCache":[…]})</script>

For an individual post page the cache holds a ``wall.getById`` entry whose response
carries the post exactly as the API returns it — text with real newlines, the precise
unix ``date``, structured attachments (including full playlist track lists) and
``profiles`` / ``groups`` lookup arrays.  That is far richer and far less brittle than
anything recoverable from the rendered DOM.
"""

import json
import logging

log = logging.getLogger(__name__)

_MARKER = '{"apiPrefetchCache"'


def extract_prefetch(html: str) -> dict | None:
    """Return the decoded ``window.cur`` payload, or None if the page has none."""
    start = html.find(_MARKER)
    if start < 0:
        return None

    try:
        payload, _ = json.JSONDecoder().raw_decode(html[start:])
    except json.JSONDecodeError as exc:
        log.warning("Malformed apiPrefetchCache blob: %s", exc)
        return None

    return payload if isinstance(payload, dict) else None


def find_response(html: str, method: str) -> dict | None:
    """Return the response of the first cached call to *method*, or None."""
    payload = extract_prefetch(html)
    if not payload:
        return None

    for entry in payload.get("apiPrefetchCache", []):
        if entry.get("method") == method:
            response = entry.get("response")
            if isinstance(response, dict):
                return response

    return None


def wall_get_by_id(html: str) -> dict | None:
    """Return the ``wall.getById`` response — ``{items, profiles, groups}`` — or None."""
    return find_response(html, "wall.getById")


def has_post_payload(html: str) -> bool:
    """True if the page carries a usable post payload.

    Pages saved during a failed download (VK error/captcha pages) are ~27 KB and
    contain no prefetch cache at all; this distinguishes them from real captures.
    """
    response = wall_get_by_id(html)
    return bool(response and response.get("items"))
