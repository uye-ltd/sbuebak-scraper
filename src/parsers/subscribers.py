"""Parse VK community members out of ``groups.getMembers`` API responses.

Members are an API resource, exactly like posts (see ``parsers/prefetch``).  They reach
us by two routes, both handled here:

* **Captured** — the followers modal re-issues ``groups.getMembers`` over the network as
  it is scrolled; ``browser.install_api_recorder`` keeps every response and the scraper
  appends them to ``pages/subscribers/{slug}/api/capture.jsonl``.  This is the primary
  source and the only one that reaches past the first page.
* **Prefetched** — the community page embeds the *first* page of members (and the
  authoritative ``members_count``) in its ``apiPrefetchCache`` blob.  Used to know how
  many members to expect, and as a free seed.

``parse_subscribers_page`` is a DOM fallback for the case where VK changes its network
layer and nothing is captured; it recovers names and URLs only, no ids.

**Only the unfiltered call is the member list.**  The page also issues
``groups.getMembers`` with ``filter=friends`` / ``unsure`` / ``unsure_friends``; the
first of those returns the *viewer's* friends (128 for uyebark, against 3715 members).
Mixing them in silently corrupts the output, so every entry is checked for a filter.
"""

import logging
import re
from collections.abc import Iterable, Iterator

from bs4 import BeautifulSoup

from src.helpers.text import get_text
from src.models import Subscriber
from src.parsers.apicapture import iter_api_calls, response_items
from src.parsers.prefetch import extract_prefetch, find_response

log = logging.getLogger(__name__)

MEMBERS_METHOD = "groups.getMembers"

_PROFILE_RE = re.compile(r"^/(?:id\d+|[a-zA-Z][a-zA-Z0-9_.]{1,})$")


# ---------------------------------------------------------------------------
# API items → Subscriber
# ---------------------------------------------------------------------------


def subscriber_from_api_item(item: object) -> Subscriber | None:
    """Map one ``groups.getMembers`` item to a Subscriber, or None if unusable."""
    if not isinstance(item, dict):
        return None

    user_id = item.get("id")
    if not isinstance(user_id, int):
        return None

    first = str(item.get("first_name") or "").strip()
    last = str(item.get("last_name") or "").strip()
    name = " ".join(part for part in (first, last) if part)

    # Users who never set a vanity slug have no `domain`; VK addresses them as id{N}.
    domain = item.get("domain") or None
    slug = domain or f"id{user_id}"

    photo = item.get("photo_200") or item.get("photo_100") or item.get("photo_base") or item.get("photo_50")

    return Subscriber(
        name=name or slug,
        url=f"https://vk.com/{slug}",
        id=user_id,
        domain=domain,
        first_name=first or None,
        last_name=last or None,
        is_closed=item.get("is_closed"),
        can_access_closed=item.get("can_access_closed"),
        photo=photo,
    )


# ---------------------------------------------------------------------------
# Captured API responses (primary source)
# ---------------------------------------------------------------------------


def iter_member_calls(entry: dict) -> Iterator[tuple[dict, object]]:
    """Yield ``(params, response_envelope)`` for each groups.getMembers call in an entry.

    Filtering is left to the caller because the ``filter`` param lives *per call*, not per
    HTTP request — see ``parsers/apicapture`` for the two transports involved.
    """
    return iter_api_calls(entry, MEMBERS_METHOD)


def parse_members_capture(entries: Iterable[dict]) -> tuple[list[Subscriber], int | None]:
    """Parse recorder entries into deduplicated members plus the reported total."""
    seen: dict[str, Subscriber] = {}
    total: int | None = None

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        for params, envelope in iter_member_calls(entry):
            if params.get("filter"):
                continue

            items, count = response_items(envelope)
            if count is not None:
                total = count

            for item in items:
                sub = subscriber_from_api_item(item)
                if sub is not None:
                    seen.setdefault(sub.key, sub)

    return list(seen.values()), total


# ---------------------------------------------------------------------------
# Prefetched payload (seed + expected total)
# ---------------------------------------------------------------------------


def parse_members_payload(html: str) -> tuple[list[Subscriber], int | None]:
    """Members embedded in a page's apiPrefetchCache, plus the reported total."""
    payload = extract_prefetch(html)
    if not payload:
        return [], None

    seen: dict[str, Subscriber] = {}
    total: int | None = None

    for entry in payload.get("apiPrefetchCache", []):
        if not isinstance(entry, dict) or entry.get("method") != MEMBERS_METHOD:
            continue

        request = entry.get("request")
        if isinstance(request, dict) and request.get("filter"):
            continue

        items, count = response_items(entry.get("response"))
        if count is not None:
            total = count

        for item in items:
            sub = subscriber_from_api_item(item)
            if sub is not None:
                seen.setdefault(sub.key, sub)

    return list(seen.values()), total


def members_count(html: str) -> int | None:
    """The community's authoritative member count, from the prefetched groups.getById."""
    response = find_response(html, "groups.getById")
    if not response:
        return None

    groups = response.get("groups")
    if not isinstance(groups, list) or not groups:
        return None

    count = groups[0].get("members_count") if isinstance(groups[0], dict) else None

    return count if isinstance(count, int) else None


# ---------------------------------------------------------------------------
# DOM fallback
# ---------------------------------------------------------------------------


def parse_subscribers_page(html: str) -> list[Subscriber]:
    """Recover members from rendered modal markup — names and URLs only, no ids.

    A degraded fallback for the case where nothing was captured.  VK's class names are
    generated hashes, so this keys on ``data-testid`` and, failing that, on profile-shaped
    links, which is as much as the DOM reliably offers.
    """
    soup = BeautifulSoup(html, "lxml")

    cells = soup.find_all(attrs={"data-testid": re.compile(r"user-cell", re.I)})
    links = [a for cell in cells for a in cell.find_all("a", href=True)] if cells else soup.find_all("a", href=True)

    seen: dict[str, Subscriber] = {}
    for link in links:
        href = str(link.get("href", ""))
        if not _PROFILE_RE.match(href):
            continue

        name = get_text(link)
        if len(name) < 2:
            continue

        url = f"https://vk.com{href}"
        match = re.fullmatch(r"/id(\d+)", href)
        sub = Subscriber(
            name=name,
            url=url,
            id=int(match.group(1)) if match else None,
            domain=None if match else href.lstrip("/"),
        )
        seen.setdefault(sub.key, sub)

    return list(seen.values())
