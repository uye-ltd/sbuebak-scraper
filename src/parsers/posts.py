"""Parse VK wall posts and their comment trees.

Two paths for post metadata, in order of preference:

1. **API payload** — individual post pages embed the ``wall.getById`` response
   (see :mod:`src.parsers.prefetch`).  It carries the post text with real newlines,
   the exact unix date, and structured attachments including full playlist track
   lists.  This is the path used for everything written to ``posts.json``.
2. **DOM** — a fallback for saved pages with no prefetch blob.

Comments are never in the payload (VK fetches them by XHR after load), so
``parse_comments`` is DOM-only.

Wall scroll snapshots are read by ``parse_post_ids``, which harvests ids only: the
snapshot is a discovery listing, and every field it renders is available in better
form from the post's own page.
"""

import logging
import re

from bs4 import BeautifulSoup, Tag

from src.helpers.dates import format_vk_date, parse_vk_date
from src.helpers.text import comment_level, get_int, get_multiline_text, get_text, image_src
from src.helpers.vktext import ReleaseInfo, normalize, split_service_info
from src.models import Attachment, Comment, Post, Track
from src.parsers.prefetch import wall_get_by_id

log = logging.getLogger(__name__)

_LEGACY_ALBUM_RE = re.compile(r"audios-(?P<gid>\d+)\?album_id=(?P<album>\d+)")
_POST_ID_RE = re.compile(r"(-?\d+_\d+)")
# a repost renders nested inside its container with nesting-lvl >= 1 and belongs to
# another community — the level filter is what keeps discovery from following it
_TOP_LEVEL_POST = 'div[data-post-id][data-post-nesting-lvl="0"]'


def post_url(post_id: str) -> str:
    """Canonical page URL for a "{owner_id}_{post_id}" pair."""
    return f"https://vk.com/wall{post_id}"


def parse_post_ids(html: str) -> list[str]:
    """Return the ids of the top-level posts on a wall snapshot.

    The discovery counterpart of ``parse_playlists_page``: the wall is virtualized,
    so each snapshot holds only the handful of posts on screen and every snapshot
    has to be read.  Attribute-only by design — the post's own page is a strictly
    better source for everything else.
    """
    soup = BeautifulSoup(html, "lxml")
    return [pid for el in soup.select(_TOP_LEVEL_POST) if (pid := el.get("data-post-id"))]


# ---------------------------------------------------------------------------
# API payload path
# ---------------------------------------------------------------------------


def _vk_url(prefix: str, obj: dict) -> str:
    return f"https://vk.com/{prefix}{obj['owner_id']}_{obj['id']}"


def to_playlist_url(url: str | None) -> str | None:
    """Rewrite a pre-2017 audio-album link to its modern playlist address.

    VK retired ``/audios-<gid>?album_id=<N>`` — it now redirects to the community
    wall — but the album survived with its id intact as
    ``/music/playlist/<gid>_<N>``, which still serves the full track list.
    """
    if not url:
        return url

    if m := _LEGACY_ALBUM_RE.search(url):
        return f"https://vk.com/music/playlist/-{m.group('gid')}_{m.group('album')}"

    return url


def _largest_photo(photo: dict | None) -> str | None:
    """Biggest rendition in a VK ``photo`` object's ``sizes`` array.

    Photos, and the preview image on a ``link`` attachment, share this shape.
    """
    sizes = (photo or {}).get("sizes") or []
    if not sizes:
        return None
    return max(sizes, key=lambda s: s.get("width", 0)).get("url")


def _largest_image(images: list | None) -> str | None:
    """Biggest rendition in a VK ``image`` array — the shape a ``video`` still uses.

    Same idea as ``_largest_photo`` for a different key with no ``sizes`` wrapper;
    measured on a post video, the entries run 60x34 up to 1280x720.
    """
    if not images:
        return None
    return max(images, key=lambda s: s.get("width", 0)).get("url")


def _largest_thumb(photo: dict | None) -> str | None:
    """Biggest rendition of an ``audio_playlist`` cover.

    Playlist covers come as ``photo_34`` / ``photo_68`` / … / ``photo_1200`` keys rather
    than an array, each with its own ``sign`` — so the largest *key* has to be picked, and
    a URL cannot be resized by hand afterwards.  VK caps the underlying artwork well below
    the largest key name (``photo_1200`` measured at 300x300 on this community).
    """
    numbered = {}
    for key, value in (photo or {}).items():
        prefix, _, size = key.partition("_")
        if prefix == "photo" and size.isdigit() and isinstance(value, str):
            numbered[int(size)] = value

    return numbered[max(numbered)] if numbered else None


def audio_to_track(audio: dict) -> Track:
    return Track(
        artist=normalize(audio.get("artist") or "") or None,
        title=normalize(audio.get("title") or "") or None,
        duration=audio.get("duration"),
        id=f"{audio['owner_id']}_{audio['id']}" if audio.get("id") else None,
    )


def _playlist_attachment(playlist: dict) -> Attachment:
    url = _vk_url("music/playlist/", playlist)
    if access_key := playlist.get("access_key"):
        url = f"{url}_{access_key}"

    return Attachment(
        type="playlist",
        url=url,
        title=normalize(playlist.get("title") or "") or None,
        description=normalize(playlist.get("description") or "") or None,
        count=playlist.get("count"),
        image_url=_largest_thumb(playlist.get("photo")),
        tracks=[audio_to_track(a) for a in playlist.get("audios", [])],
    )


def _audio_group_attachment(audios: list[dict], release: ReleaseInfo) -> Attachment:
    """Fold the loose audio attachments of a pre-2017 post into one playlist.

    Those posts predate VK's playlist attachment: the album is attached as N
    individual tracks, and its only link is the "полный альбом:" URL in the text.
    """
    tracks = [audio_to_track(a) for a in audios]
    artists = {t.artist for t in tracks if t.artist}

    return Attachment(
        type="playlist",
        url=to_playlist_url(release.album_url),
        title=release.album,
        artist=artists.pop() if len(artists) == 1 else None,
        count=len(tracks),
        tracks=tracks,
    )


def _parse_attachments_payload(item: dict, release: ReleaseInfo) -> list[Attachment]:
    """Map API attachment objects to Attachments, grouping loose audios into a playlist."""
    attachments: list[Attachment] = []
    audios: list[dict] = []
    audio_slot: int | None = None

    for att in item.get("attachments", []):
        kind = att.get("type")
        obj = att.get(kind) or {}

        if kind == "audio":
            if audio_slot is None:
                audio_slot = len(attachments)
            audios.append(obj)
        elif kind == "audio_playlist":
            attachments.append(_playlist_attachment(obj))
        elif kind == "photo":
            attachments.append(Attachment(type="photo", url=_vk_url("photo", obj), image_url=_largest_photo(obj)))
        elif kind == "video":
            attachments.append(
                Attachment(
                    type="video",
                    url=_vk_url("video", obj),
                    title=normalize(obj.get("title") or "") or None,
                    duration=obj.get("duration"),
                    image_url=_largest_image(obj.get("image")),
                )
            )
        elif kind == "link":
            attachments.append(
                Attachment(
                    type="link",
                    url=obj.get("url"),
                    title=normalize(obj.get("title") or "") or None,
                    description=normalize(obj.get("description") or "") or None,
                    image_url=_largest_photo(obj.get("photo")),
                )
            )
        elif kind:
            log.debug("Unhandled attachment type %r on post %s", kind, item.get("id"))

    if audios:
        grouped = (
            _audio_group_attachment(audios, release)
            if len(audios) > 1
            else Attachment(
                type="audio",
                url=_vk_url("audio", audios[0]),
                title=normalize(audios[0].get("title") or "") or None,
                artist=normalize(audios[0].get("artist") or "") or None,
                duration=audios[0].get("duration"),
            )
        )
        attachments.insert(audio_slot or 0, grouped)

    return attachments


def _profile_name(profile: dict) -> str:
    return " ".join(p for p in (profile.get("first_name"), profile.get("last_name")) if p)


def _profile_url(profile: dict) -> str | None:
    screen_name = profile.get("screen_name") or f"id{profile.get('id')}"
    return f"https://vk.com/{screen_name}" if profile.get("id") else None


def _count(value) -> int:
    """VK reports counters as {"count": N}; older posts omit the key entirely."""
    return value.get("count", 0) if isinstance(value, dict) else 0


def parse_post_payload(item: dict, profiles: dict[int, dict], groups: dict[int, dict]) -> Post:
    """Build a Post from a wall.getById item plus its profiles/groups lookups."""
    post_id = f"{item['owner_id']}_{item['id']}"

    owner_id = item.get("from_id", item["owner_id"])
    if owner_id < 0:
        owner = groups.get(-owner_id, {})
        author = owner.get("name", "")
        author_url = f"https://vk.com/{owner['screen_name']}" if owner.get("screen_name") else None
    else:
        owner = profiles.get(owner_id, {})
        author = _profile_name(owner)
        author_url = _profile_url(owner) if owner else None

    text_raw = normalize(item.get("text", ""))
    text, release = split_service_info(text_raw)

    signer_id = item.get("signer_id")
    signer_profile = profiles.get(signer_id, {}) if signer_id else {}

    views = item.get("views")

    return Post(
        id=post_id,
        author=author,
        author_url=author_url,
        date_raw=format_vk_date(item.get("date")),
        timestamp=item.get("date"),
        text_raw=text_raw,
        text=text,
        artist=release.artist,
        album=release.album,
        year=release.year,
        label=release.label,
        tags=release.tags,
        likes=_count(item.get("likes")),
        comments=_count(item.get("comments")),
        reposts=_count(item.get("reposts")),
        views=views.get("count") if isinstance(views, dict) else None,
        attachments=_parse_attachments_payload(item, release),
        post_url=post_url(post_id),
        signer=_profile_name(signer_profile) or None,
        signer_id=signer_id,
        signer_url=_profile_url(signer_profile) if signer_profile else None,
    )


def parse_posts_payload(response: dict) -> list[Post]:
    """Build Posts from a full wall.getById response."""
    profiles = {p["id"]: p for p in response.get("profiles", []) if "id" in p}
    groups = {g["id"]: g for g in response.get("groups", []) if "id" in g}

    posts: list[Post] = []
    for item in response.get("items", []):
        try:
            posts.append(parse_post_payload(item, profiles, groups))
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed on payload post %s: %s", item.get("id", "?"), exc)

    return posts


# ---------------------------------------------------------------------------
# DOM path (wall snapshots, and fallback for pages without a prefetch blob)
# ---------------------------------------------------------------------------


def _parse_attachments(post_el: Tag) -> list[Attachment]:
    attachments: list[Attachment] = []
    content = post_el.find(attrs={"data-testid": "post-content-container"}) or post_el

    # --- Audio: single track ---
    track_title_el = content.find(attrs={"data-testid": "music-track-overlay-badge-title"})
    if track_title_el:
        raw = get_text(track_title_el)
        parts = raw.split(" \u2014 ", 1)  # em dash
        artist = parts[0].strip() if len(parts) == 2 else None
        title = parts[1].strip() if len(parts) == 2 else raw
        audio_link = content.find("a", href=lambda h: h and str(h).startswith("/audio"))
        url = f"https://vk.com{audio_link['href']}" if audio_link else None

        attachment = Attachment(type="audio", artist=artist, title=title, url=url)
        attachments.append(attachment)

    # --- Audio: playlist badge ---
    elif content.find(attrs={"data-testid": "musicbadge"}):
        if info_el := content.find(attrs={"data-testid": "musicplaylistoverlaybadge_infobutton"}):
            lines = [ln.strip() for ln in get_text(info_el).splitlines() if ln.strip()]
            raw = lines[0] if lines else get_text(info_el)
            parts = raw.split(" \u2014 ", 1)
            artist = parts[0].strip() if len(parts) == 2 else None
            title = parts[1].strip() if len(parts) == 2 else raw

            attachment = Attachment(type="audio", artist=artist, title=title)
            attachments.append(attachment)

    # --- Video ---
    for vid_link in content.find_all("a", attrs={"data-video": True}):
        href = vid_link.get("href", "")
        title = vid_link.get("aria-label") or None
        url = f"https://vk.com{href}" if href else None

        attachment = Attachment(type="video", url=url, title=title, image_url=image_src(vid_link))
        attachments.append(attachment)

    # --- Photos ---
    seen_photo_urls: set[str] = set()
    for a in content.find_all("a", href=lambda h: h and str(h).startswith("/photo")):
        if (href := str(a.get("href", ""))) not in seen_photo_urls:
            seen_photo_urls.add(href)

            attachment = Attachment(type="photo", url=f"https://vk.com{href}", image_url=image_src(a))
            attachments.append(attachment)

    # --- External links ---
    for a in content.find_all("a", href=True):
        href = str(a.get("href", ""))
        if href.startswith("http") and "vk.com" not in href:
            title = get_text(a) or None

            attachment = Attachment(type="link", url=href, title=title)
            attachments.append(attachment)

    return attachments


def parse_post(post_el: Tag) -> Post | None:
    try:
        post_id: str = post_el.get("data-post-id", "")  # type: ignore[assignment]

        author_el = post_el.find(attrs={"data-testid": "post-header-title"})
        author = get_text(author_el)
        author_href = author_el.get("href") if author_el else None
        author_url = f"https://vk.com{author_href}" if author_href else None

        date_el = post_el.find(attrs={"data-testid": "post_date_block_preview"})
        date_raw = get_text(date_el)
        date_href = date_el.get("href") if date_el else None
        post_url = f"https://vk.com{date_href}" if date_href else None

        text_el = (
            post_el.find(attrs={"data-testid": "showmoretext-in-expanded"})
            or post_el.find(attrs={"data-testid": "showmoretext-in"})
            or post_el.find(attrs={"data-testid": "post-content-container"})
        )
        text_raw = normalize(get_text(text_el))
        text, release = split_service_info(text_raw)

        likes = get_int(post_el.find(attrs={"data-testid": "post_footer_action_like"}))
        comments = get_int(post_el.find(attrs={"data-testid": "post_footer_action_comment"}))
        reposts = get_int(post_el.find(attrs={"data-testid": "post_footer_action_share"}))
        attachments = _parse_attachments(post_el)

        signer_el = post_el.find(attrs={"data-testid": "post-footer-author"})
        # DOM renders the attribution as "От <name in genitive>"; strip the prefix
        signer = normalize(get_text(signer_el)).removeprefix("От ").strip() or None
        signer_href = signer_el.get("href") if signer_el else None
        signer_url = f"https://vk.com{signer_href}" if signer_href else None

        return Post(
            id=post_id,
            author=author,
            author_url=author_url,
            date_raw=date_raw,
            timestamp=parse_vk_date(date_raw),
            text_raw=text_raw,
            text=text,
            artist=release.artist,
            album=release.album,
            year=release.year,
            label=release.label,
            tags=release.tags,
            likes=likes,
            comments=comments,
            reposts=reposts,
            # The DOM renders no view counter at all — checked against 400 saved pages,
            # which carry no view-ish data-testid whatsoever. This used to read a
            # best-guess `post_views_count` that never matched, so `get_int(None)` wrote
            # a confident 0 where the truth is "not known from here". The payload path is
            # the one that knows, and it is what posts.json is built from.
            views=None,
            attachments=attachments,
            post_url=post_url,
            signer=signer,
            signer_url=signer_url,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Failed on post %s: %s", post_el.get("data-post-id", "?"), exc)
        return None


def parse_post_page(html: str) -> Post | None:
    """Parse the main post from an individual VK post page.

    Prefers the embedded wall.getById payload; falls back to the DOM for pages
    saved before VK started prefetching, or captured mid-error.
    """
    if (response := wall_get_by_id(html)) and (posts := parse_posts_payload(response)):
        return posts[0]

    soup = BeautifulSoup(html, "lxml")
    for el in soup.select("div[data-post-id]"):
        post = parse_post(el)
        if post and post.id:
            return post
    return None


# ---------------------------------------------------------------------------
# Comments (DOM-only — VK fetches them by XHR, so they are never in the payload)
# ---------------------------------------------------------------------------


def _nesting_level(comment_el: Tag, root: Tag) -> int:
    """How deep a comment sits: 0 for top-level, 1 for a reply.

    Two signals, because the first one has stopped appearing. VK used to mark the depth with
    a ``--comment-layout-level`` CSS variable on a wrapper; measured over 120 cached pages it
    now occurs **zero** times, while those same pages carry 48 replies. Reading only the
    variable therefore reported every reply as top-level, quietly flattening the tree that
    ``posts.json`` exists to preserve.

    So the element's own testid decides when the variable is absent — VK renders a reply as
    ``wall_comments_comment_in_thread`` regardless of layout. The variable is still honoured
    first, for pages cached under the older markup.
    """
    for ancestor in comment_el.parents:
        if ancestor is root:
            break

        lvl = comment_level(ancestor)
        if lvl > 0:
            return lvl

    return 1 if comment_el.get("data-testid") == "wall_comments_comment_in_thread" else 0


def _absolute(href: str | None) -> str | None:
    if not href:
        return None
    return href if href.startswith("http") else f"https://vk.com{href}"


def _parse_comment_attachments(comment_el: Tag) -> list[Attachment]:
    """Parse the attachment strip under a comment (audio, photo, video, link)."""
    container = comment_el.find(attrs={"data-testid": "comment-attachments"})
    if not container:
        return []

    attachments: list[Attachment] = []

    # Audio and other rich attachments render as a "secondary attachment" card
    for card in container.find_all(attrs={"data-testid": "secondaryattachment"}):
        title = normalize(get_text(card.find(attrs={"data-testid": "secondaryattachment-title"})))
        artist = normalize(get_text(card.find(attrs={"data-testid": "secondaryattachment-description"})))
        if title or artist:
            attachments.append(Attachment(type="audio", title=title or None, artist=artist or None))

    for testid, kind, prefix in (
        ("comment-attach-photo", "photo", "/photo"),
        ("comment-attach-video", "video", "/video"),
    ):
        for el in container.find_all(attrs={"data-testid": testid}):
            link = el if el.name == "a" else el.find("a", href=True)
            href = link.get("href") if link else None
            if href and not str(href).startswith(prefix):
                href = None
            # Comments are never in the payload, so the rendered <img> is the only source
            # for the picture itself — and it renders at thumbnail size (cs=108x0).
            # images.largest_variant raises that to what VK actually has before fetching.
            attachments.append(Attachment(type=kind, url=_absolute(href), image_url=image_src(el)))

    for el in container.find_all(attrs={"data-testid": "link"}):
        link = el if el.name == "a" else el.find("a", href=True)
        if link and link.get("href"):
            attachments.append(
                Attachment(
                    type="link",
                    url=_absolute(link["href"]),
                    title=normalize(get_text(link)) or None,
                )
            )

    return attachments


def _parse_single_comment(comment_el: Tag) -> Comment | None:
    try:
        comment_id: str = comment_el.get("id", "")  # type: ignore[assignment]

        avatar_el = comment_el.find(attrs={"data-testid": "comment-avatar"})
        author_href = avatar_el.get("href") if avatar_el else None
        author_url = f"https://vk.com{author_href}" if author_href else None

        owner_el = comment_el.find(attrs={"data-testid": "comment-owner"})
        author = get_text(owner_el)

        date_el = comment_el.find(attrs={"data-testid": "wall_comment_date"})
        date_raw = get_text(date_el)

        text_el = (
            comment_el.find(attrs={"data-testid": "showmoretext-in-expanded"})
            or comment_el.find(attrs={"data-testid": "showmoretext-in"})
            or comment_el.find(attrs={"data-testid": "comment-text"})
        )
        text = get_multiline_text(text_el)

        like_el = comment_el.find(attrs={"data-testid": "comment-like"})
        likes = get_int(like_el)

        # VK labels a threaded reply with the addressee's name, e.g. "Ивану"
        reply_el = comment_el.find(attrs={"data-testid": "comment-reply-parent"})
        reply_to = (reply_el.get("aria-label") or get_text(reply_el)) if reply_el else None

        return Comment(
            id=comment_id,
            author=author,
            author_url=author_url,
            date_raw=date_raw,
            timestamp=parse_vk_date(date_raw),
            text=text,
            likes=likes,
            reply_to=reply_to or None,
            attachments=_parse_comment_attachments(comment_el),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Failed on comment %s: %s", comment_el.get("id", "?"), exc)
        return None


def parse_comments(container: Tag | BeautifulSoup) -> list[Comment]:
    """
    Parse a full comment tree from a post page or post element.

    Finds ALL wall_comments_comment_root (top-level) and
    wall_comments_comment_in_thread (reply) elements, determines each one's
    nesting level, and builds the parent→replies tree.  Deduplicates by id.
    """
    if not (root := container.find(attrs={"data-testid": "wall_comments_layout_root"})):
        return []

    top_level: list[Comment] = []
    last_top: Comment | None = None
    seen_ids: set[str] = set()

    _COMMENT_TESTIDS = {"wall_comments_comment_root", "wall_comments_comment_in_thread"}
    for comment_el in root.find_all(lambda t: t.get("data-testid") in _COMMENT_TESTIDS):
        cid: str = comment_el.get("id", "")  # type: ignore[assignment]
        if cid and (cid in seen_ids):
            continue
        if cid:
            seen_ids.add(cid)

        if (comment := _parse_single_comment(comment_el)) is None:
            continue

        level = _nesting_level(comment_el, root)
        # An orphan reply — one whose parent is not on the page, because VK paginated it
        # away — is kept as top-level rather than dropped. `last_top is None` used to fall
        # through both branches and lose the comment outright.
        if level == 0 or last_top is None:
            top_level.append(comment)
            last_top = comment
        else:
            last_top.replies.append(comment)

    return top_level
