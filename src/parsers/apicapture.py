"""Read the API-response capture log written by ``browser.install_api_recorder``.

VK's frontend reaches the same API method over **two transports**, and anything parsing a
capture log has to understand both:

* **Plain** — ``POST /method/<name>`` with a form-encoded body
  (``group_id=…&count=100&offset=100&filter=&access_token=…``) and a response shaped
  ``{"response": {count, items, next_from}}``.
* **Batched** — ``POST /method/batch.call`` whose body packs several calls,
  ``{"requests": [{"id", "method", "params"}, …]}``, and whose response pairs replies back
  by id: ``{"responses": [{"id", "body": {"response": {…}}}, …]}``.

The batched form is easy to miss: its URL names no method, and a parser written only for the
plain shape finds no ``items`` and yields **zero results without erroring**. Since VK issues
the *first* page of a list in the batch and later pages plainly, that silently drops the head
of every collection.

Per-call params matter as much as the response: a single batched request mixes an unfiltered
call with filtered ones (``filter=friends`` / ``donut`` / …) that return *different people*.
Filtering therefore has to happen per call, which is why ``iter_api_calls`` yields the params
alongside each envelope instead of deciding anything itself.

The rule callers apply to those params, and the only correct one: **a call is the real list
iff its ``filter`` is falsy.** ``filter`` may be absent, or present but empty (``filter=`` in
a form body) — both mean unfiltered. The set of filter names is open-ended
(``friends``, ``donut``, ``unsure``, ``unsure_friends``, …) so this must never become a
blocklist, and ``unsure``/``unsure_friends`` report the *same* ``count`` as the real list, so
the response is no help either. Measured on uyebark: of the 100 people behind
``filter=friends``, 85 were not members at all.
"""

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

log = logging.getLogger(__name__)


def request_params(url: str, body: str) -> dict[str, str]:
    """Merge a request's query string and body into one flat param dict."""
    params: dict[str, str] = {}

    for raw in (urlparse(url).query, body):
        if not raw:
            continue
        if raw.lstrip().startswith("{"):
            try:
                decoded = json.loads(raw)
            except ValueError:
                continue
            if isinstance(decoded, dict):
                params.update({str(k): str(v) for k, v in decoded.items()})
            continue
        params.update(dict(parse_qsl(raw, keep_blank_values=True)))

    return params


def batch_requests(body: str) -> list | None:
    """The ``requests`` array of a batch.call body, or None if this isn't a batch."""
    if not body.lstrip().startswith("{"):
        return None

    try:
        decoded = json.loads(body)
    except ValueError:
        return None

    requests = decoded.get("requests") if isinstance(decoded, dict) else None

    return requests if isinstance(requests, list) else None


def response_items(envelope: object) -> tuple[list, int | None]:
    """Return ``(items, count)`` from a response, unwrapping the API envelope.

    A captured call carries the full ``{"response": {…}}`` envelope while VK's prefetch
    cache stores the inner object directly, so both shapes are accepted.
    """
    if not isinstance(envelope, dict):
        return [], None

    inner = envelope.get("response")
    if isinstance(inner, dict):
        envelope = inner

    items = envelope.get("items")
    count = envelope.get("count")

    return (
        items if isinstance(items, list) else [],
        count if isinstance(count, int) else None,
    )


def iter_api_calls(entry: dict, method: str) -> Iterator[tuple[dict, object]]:
    """Yield ``(params, response_envelope)`` for each call to *method* in a capture entry.

    Handles both transports; for a batch the replies are paired to their requests by ``id``,
    falling back to position if VK ever stops sending matching ids.
    """
    url = str(entry.get("url") or "")
    body = str(entry.get("body") or "")
    response = entry.get("response")
    if not isinstance(response, dict):
        return

    requests = batch_requests(body)
    if requests is not None:
        replies = response.get("responses")
        if not isinstance(replies, list):
            return
        by_id = {r.get("id"): r for r in replies if isinstance(r, dict)}
        for i, request in enumerate(requests):
            if not isinstance(request, dict) or request.get("method") != method:
                continue
            reply = by_id.get(request.get("id"))
            if reply is None and i < len(replies) and isinstance(replies[i], dict):
                reply = replies[i]
            if reply is None:
                continue
            params = request.get("params")
            yield (params if isinstance(params, dict) else {}), reply.get("body")
        return

    if method.lower() not in f"{url}{body}".lower():
        return

    yield request_params(url, body), response


def read_capture(path: Path) -> Iterator[dict]:
    """Yield the JSON objects in a capture.jsonl file, skipping malformed lines."""
    if not path.exists():
        return

    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                log.warning("Skipping malformed capture line %d in %s", lineno, path)
                continue
            if isinstance(entry, dict):
                yield entry


# ---------------------------------------------------------------------------
# Audio objects, wherever a payload buries them
# ---------------------------------------------------------------------------

# What makes a dict an audio object. `duration` is checked separately because a playlist
# carries artist/title/owner_id/id too and must not be mistaken for a track.
AUDIO_KEYS = frozenset({"artist", "title", "owner_id", "id"})


def walk_audios(node: object) -> Iterator[dict]:
    """Depth-first yield of every audio-shaped dict in a decoded payload.

    Deliberately indiscriminate — a ``catalog.getAudio`` response holds recommendations
    and playlist previews alongside the collection itself (trap 9), so this is only safe
    with an authoritative membership set to intersect against. `parse_playlist_tracks` has
    one (it runs on a single playlist's page); `audios` intersects with the rendered rows.
    """
    if isinstance(node, dict):
        if AUDIO_KEYS <= node.keys() and "duration" in node:
            yield node
            return
        for value in node.values():
            yield from walk_audios(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_audios(value)
