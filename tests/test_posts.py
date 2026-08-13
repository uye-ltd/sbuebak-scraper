"""The post pipeline's parsers: id discovery, the API payload path, and comments.

Three things here are load-bearing and each has already cost a scrape:

* ``parse_post_ids`` must ignore nested reposts, or discovery follows posts belonging to
  other communities and downloads them as bogus post pages (CLAUDE.md trap 7).
* the payload path is what gives ``posts.json`` its real newlines, exact timestamps and
  playlist track lists — and VK caps an attached playlist at **3** tracks while reporting the
  true length in ``count``, so a parser that trusts ``len(audios)`` silently truncates.
* a reply must come back nested under its parent; the markup signal for that changed under
  the old implementation and every reply was being emitted as a top-level comment.

Fixtures are real markup and a real ``wall.getById`` response cut from cached pages, with
the people in them replaced by invented ones — the structure, testids and VK's own quirks
are untouched.
"""

from bs4 import BeautifulSoup
from src.models import Attachment
from src.parsers.posts import (
    audio_to_track,
    parse_comments,
    parse_post_ids,
    parse_post_payload,
    parse_posts_payload,
    post_url,
    to_playlist_url,
)


class TestParsePostIds:
    def test_returns_the_top_level_posts(self, wall_snapshot):
        assert parse_post_ids(wall_snapshot) == ["-109302706_3553", "-109302706_3633"]

    def test_ignores_nested_reposts(self, wall_snapshot):
        # The fixture nests -89948776_9902, a post owned by another community. A raw regex
        # over data-post-id picks it up; the nesting-lvl filter is what does not.
        assert "-89948776_9902" in wall_snapshot
        assert not any(pid.startswith("-89948776") for pid in parse_post_ids(wall_snapshot))

    def test_an_empty_page_yields_nothing(self):
        assert parse_post_ids("<html><body></body></html>") == []


class TestParsePostsPayload:
    def test_reads_the_post_identity_and_counters(self, post_payload):
        (post,) = parse_posts_payload(post_payload)

        assert post.id == "-109302706_1523"
        assert post.post_url == post_url(post.id)
        assert post.author == "UYEBAR"
        assert post.timestamp == post_payload["items"][0]["date"]
        assert post.date_raw  # formatted from the unix timestamp, never scraped as text
        assert post.likes >= 0 and post.comments >= 0 and post.reposts >= 0

    def test_splits_the_service_block_off_the_body(self, post_payload):
        (post,) = parse_posts_payload(post_payload)

        assert post.artist == "Richard Dawson"
        assert post.album == "Peasant"
        assert post.year == 2017
        # text_raw keeps everything; text is the review alone
        assert post.artist not in post.text
        assert post.artist in post.text_raw
        assert "\n" in post.text_raw  # newlines survive, which is the point of the payload

    def test_the_signer_comes_from_the_profiles_lookup(self, post_payload):
        (post,) = parse_posts_payload(post_payload)

        assert post.signer == "Иван Иванов"
        assert post.signer_url == "https://vk.com/user100"

    def test_playlist_attachment_is_truncated_but_reports_its_real_length(self, post_payload):
        (post,) = parse_posts_payload(post_payload)
        playlist = next(a for a in post.attachments if a.type == "playlist")

        # VK prefetches 3 tracks and states the true total — trusting len(tracks) here is
        # what the playlists command exists to repair.
        assert len(playlist.tracks) == 3
        assert playlist.count == 11
        assert playlist.url.startswith("https://vk.com/music/playlist/")
        assert playlist.image_url  # largest photo_N key, not the first one VK lists

    def test_photo_attachment_takes_the_largest_rendition(self, post_payload):
        (post,) = parse_posts_payload(post_payload)
        photo = next(a for a in post.attachments if a.type == "photo")

        sizes = post_payload["items"][0]["attachments"][0]["photo"]["sizes"]
        assert photo.image_url == max(sizes, key=lambda s: s["width"])["url"]

    def test_one_bad_item_does_not_lose_the_others(self, post_payload):
        broken = {"items": [{"no": "ids here"}, *post_payload["items"]], "profiles": [], "groups": []}

        assert len(parse_posts_payload(broken)) == 1


class TestLooseAudioGrouping:
    """Pre-2017 albums arrive as N separate audio attachments, not as a playlist."""

    def _post_with_audios(self, count: int) -> dict:
        return {
            "id": 1,
            "owner_id": -109302706,
            "from_id": -109302706,
            "date": 1_400_000_000,
            "text": "review body\n\nSome Band\nSome Album, 1994\n\n#tag",
            "attachments": [
                {
                    "type": "audio",
                    "audio": {"id": i, "owner_id": -1, "artist": "Some Band", "title": f"T{i}"},
                }
                for i in range(count)
            ],
        }

    def test_several_audios_fold_into_one_playlist_attachment(self):
        post = parse_post_payload(self._post_with_audios(9), {}, {})
        (attachment,) = post.attachments

        assert attachment.type == "playlist"
        assert attachment.count == 9
        assert len(attachment.tracks) == 9
        assert attachment.artist == "Some Band"  # single artist across the group
        assert attachment.title == "Some Album"  # from the service block, not a track title

    def test_a_lone_audio_stays_a_single_track(self):
        post = parse_post_payload(self._post_with_audios(1), {}, {})
        (attachment,) = post.attachments

        assert attachment.type == "audio"
        assert attachment.title == "T0"

    def test_audio_to_track_keys_on_owner_and_id(self):
        track = audio_to_track({"id": 7, "owner_id": -5, "artist": "A", "title": "B"})

        assert track.id == "-5_7"


class TestLegacyAlbumUrls:
    def test_rewrites_a_retired_album_link(self):
        rewritten = to_playlist_url("https://vk.com/audios-109302706?album_id=55")

        # /audios-<gid>?album_id=<N> now redirects to the community wall; the album itself
        # survives under /music/playlist/ with the same id.
        assert rewritten == "https://vk.com/music/playlist/-109302706_55"

    def test_leaves_anything_else_alone(self):
        assert to_playlist_url("https://vk.com/music/playlist/-1_2") == ("https://vk.com/music/playlist/-1_2")
        assert to_playlist_url(None) is None


class TestParseComments:
    def test_reads_the_thread(self, post_comments):
        comments = parse_comments(post_comments)

        assert [c.author for c in comments] == ["Иван Иванов", "Мария Петрова"]
        assert all(c.id for c in comments)

    def test_a_reply_is_nested_under_its_parent(self, post_comments):
        comments = parse_comments(post_comments)

        # VK stopped emitting --comment-layout-level; the reply is recognised by its
        # `wall_comments_comment_in_thread` testid instead. Without that fallback every
        # reply came back as another top-level comment.
        assert sum(len(c.replies) for c in comments) == 1
        (reply,) = comments[-1].replies
        assert reply.reply_to == "Ивану"

    def test_attachments_are_parsed_off_the_dom(self, post_comments):
        comments = parse_comments(post_comments)
        attached = [a for c in comments for a in c.attachments]

        assert attached, "the fixture has an attachment strip"
        assert all(isinstance(a, Attachment) for a in attached)

    def test_no_comment_is_lost_to_the_nesting(self, post_comments):
        comments = parse_comments(post_comments)
        rendered = post_comments.select(
            '[data-testid="wall_comments_comment_root"], [data-testid="wall_comments_comment_in_thread"]'
        )

        assert len(comments) + sum(len(c.replies) for c in comments) == len(rendered)

    def test_an_orphan_reply_is_kept_as_top_level(self):
        # VK paginates a thread's parent away often enough that this is not hypothetical:
        # a reply arriving before any top-level comment used to match neither branch and
        # vanish from the output entirely.
        html = """
        <div data-testid="wall_comments_layout_root">
          <div data-testid="wall_comments_comment_in_thread" id="1_2">
            <div data-testid="comment-owner">Иван Иванов</div>
            <div data-testid="comment-text">orphan</div>
          </div>
        </div>
        """
        comments = parse_comments(BeautifulSoup(html, "lxml"))

        assert [c.text for c in comments] == ["orphan"]

    def test_a_page_without_comments_yields_nothing(self):
        assert parse_comments(BeautifulSoup("<html><body></body></html>", "lxml")) == []
