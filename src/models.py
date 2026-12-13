from dataclasses import dataclass, field


@dataclass
class Track:
    """A single audio track, from an attached playlist or a standalone audio."""

    artist: str | None = None
    title: str | None = None
    duration: int | None = None  # seconds
    id: str | None = None  # "{owner_id}_{audio_id}"
    date: int | None = None  # unix; when it was added — only the API knows this

    def to_dict(self) -> dict:
        return {k: v for k, v in vars(self).items() if v is not None}


@dataclass
class Attachment:
    type: str  # "photo" | "video" | "audio" | "playlist" | "link" | "doc"
    url: str | None = None
    title: str | None = None
    artist: str | None = None  # audio / playlist
    duration: int | None = None  # audio, seconds
    description: str | None = None  # playlist ("Foom, 2017") / link snippet
    count: int | None = None  # playlist track count as reported by VK
    image_url: str | None = None  # largest image VK offers: photo, video still, link
    #                               preview, playlist cover
    image_path: str | None = None  # where it was saved, relative to the pages dir
    tracks: list[Track] = field(default_factory=list)  # playlist contents

    def to_dict(self) -> dict:
        d = {k: v for k, v in vars(self).items() if v is not None and k != "tracks"}
        if self.tracks:
            d["tracks"] = [t.to_dict() for t in self.tracks]
        return d


@dataclass
class Comment:
    id: str  # "userId_commentId" from VK DOM
    author: str
    author_url: str | None
    date_raw: str
    text: str
    likes: int
    timestamp: int | None = None
    reply_to: str | None = None  # display name of the comment being answered
    attachments: list[Attachment] = field(default_factory=list)
    replies: list["Comment"] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "author": self.author,
            "author_url": self.author_url,
            "date_raw": self.date_raw,
            "timestamp": self.timestamp,
            "text": self.text,
            "likes": self.likes,
            "reply_to": self.reply_to,
            "attachments": [a.to_dict() for a in self.attachments],
            "replies": [r.to_dict() for r in self.replies],
        }


@dataclass
class Post:
    id: str  # full id e.g. "-109302706_997"
    author: str
    author_url: str | None
    date_raw: str
    timestamp: int | None
    text_raw: str  # full post text, VK markup resolved, newlines preserved
    likes: int
    comments: int  # count from footer
    reposts: int
    views: int | None  # None for pre-2017 posts — VK reports no view count
    text: str = ""  # review body: text_raw minus the trailing service block
    artist: str | None = None
    album: str | None = None
    year: int | None = None
    label: str | None = None
    tags: list[str] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)
    post_url: str | None = None
    signer: str | None = None  # nominative name, e.g. "Игорь Лашков"
    signer_id: int | None = None
    signer_url: str | None = None
    comment_list: list[Comment] = field(default_factory=list)
    comments_fetched: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "author": self.author,
            "author_url": self.author_url,
            "date_raw": self.date_raw,
            "timestamp": self.timestamp,
            "text_raw": self.text_raw,
            "text": self.text,
            "artist": self.artist,
            "album": self.album,
            "year": self.year,
            "label": self.label,
            "tags": self.tags,
            "likes": self.likes,
            "comments": self.comments,
            "reposts": self.reposts,
            "views": self.views,
            "attachments": [a.to_dict() for a in self.attachments],
            "post_url": self.post_url,
            "signer": self.signer,
            "signer_id": self.signer_id,
            "signer_url": self.signer_url,
            "comments_fetched": self.comments_fetched,
            "comment_list": [c.to_dict() for c in self.comment_list],
        }

    def to_csv_row(self) -> dict:
        def describe(a: Attachment) -> str:
            label = " - ".join(p for p in (a.artist, a.title) if p) or a.url or ""
            parts = [f"{a.type}:{label}"]
            if a.tracks:
                parts.append(f"[{len(a.tracks)} tracks]")
            if a.url and label != a.url:
                parts.append(a.url)
            return " ".join(parts)

        def flatten(comments: list[Comment], depth: int = 0) -> list[str]:
            rows = []
            for c in comments:
                prefix = "  " * depth
                rows.append(f"{prefix}{c.author}: {c.text}")
                rows.extend(flatten(c.replies, depth + 1))
            return rows

        return {
            "id": self.id,
            "author": self.author,
            "author_url": self.author_url or "",
            "date_raw": self.date_raw,
            "timestamp": self.timestamp or "",
            "text_raw": self.text_raw,
            "text": self.text,
            "artist": self.artist or "",
            "album": self.album or "",
            "year": self.year or "",
            "label": self.label or "",
            "tags": " ".join(self.tags),
            "likes": self.likes,
            "comments": self.comments,
            "reposts": self.reposts,
            "views": "" if self.views is None else self.views,
            "attachments": "; ".join(describe(a) for a in self.attachments),
            "post_url": self.post_url or "",
            "signer": self.signer or "",
            "signer_url": self.signer_url or "",
            "comment_list": " | ".join(flatten(self.comment_list)),
        }


@dataclass
class Playlist:
    """A playlist from the community's playlists page."""

    id: str  # "{owner_id}_{playlist_id}"
    url: str | None = None
    title: str | None = None  # VK convention: "Artist - Album"
    author: str | None = None
    description: str | None = None
    count: int | None = None
    update_time: int | None = None  # unix; VK labels it "обновлён" in the page header
    image_url: str | None = None  # cover art, DOM-only (the page prefetches no playlist)
    image_path: str | None = None  # where it was saved, relative to the pages dir
    tracks: list[Track] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Sparse, like ``Track`` and ``Attachment``: absent rather than ``null``.

        ``tracks`` is always present even when empty — an empty tracklist is a real answer
        for a playlist (see ``playlist_page_state``), and consumers iterate that key.
        """
        d = {key: value for key, value in vars(self).items() if value is not None and key != "tracks"}
        d["tracks"] = [t.to_dict() for t in self.tracks]

        return d


@dataclass
class Subscriber:
    """A community member, as ``groups.getMembers`` returns them.

    The fields mirror the API item exactly; nothing here needs the member's own
    profile page.  ``id`` is the numeric VK user id and the deduplication key —
    ``domain`` (the vanity slug) is absent for users who never set one.
    """

    name: str
    url: str | None = None
    id: int | None = None
    domain: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    is_closed: bool | None = None
    can_access_closed: bool | None = None
    photo: str | None = None  # avatar URL, as VK returned it (photo_200 at best)
    image_path: str | None = None  # where the avatar was saved, relative to the pages dir

    @property
    def key(self) -> str:
        """Deduplication key: the numeric id when known, else the profile URL.

        Only the DOM fallback produces records without an id — the API path always has one.
        """
        return f"id:{self.id}" if self.id is not None else f"url:{self.url}"

    def to_dict(self) -> dict:
        d: dict = {"name": self.name, "url": self.url}
        for key in (
            "id",
            "domain",
            "first_name",
            "last_name",
            "is_closed",
            "can_access_closed",
            "photo",
            "image_path",
        ):
            value = getattr(self, key)
            if value is not None:
                d[key] = value
        return d
