"""URL rewriting and filename keying (CLAUDE.md trap 10).

Two rules with a re-download behind each of them: a filename must never depend on the query
string (VK re-signs every image URL between scrapes), and a ``size=`` URL must never be
rewritten (its ``sign=`` covers that one size, so a bigger one 403s).
"""

from src.images import _attachment_stem, _url_key, image_extension, largest_variant
from src.models import Attachment

# Newer form: one `u=` token signs every rendition, and `as=` lists what is available.
CS_URL = "https://sun9-1.userapi.com/s/v1/ig1/abc.jpg?quality=96&as=32x32,48x48,240x240,720x720&u=TOKEN&cs=200x200"
# Older form: a per-size signature, so the size cannot be changed.
SIZE_URL = (
    "https://sun1-23.vkuserphoto.ru/impg/c857216/v857216513/1feb41/R12SvgRRlao.jpg"
    "?size=270x270&quality=96&sign=dbb1761289214eac&type=audio"
)


class TestLargestVariant:
    def test_raises_cs_to_the_largest_entry_in_as(self):
        assert "cs=720x720" in largest_variant(CS_URL)

    def test_leaves_the_signature_and_menu_untouched(self):
        out = largest_variant(CS_URL)

        assert "u=TOKEN" in out
        assert "as=32x32,48x48,240x240,720x720" in out

    def test_preserves_scale_to_fit_height(self):
        # cs=WxH with H=0 asks VK to scale height to the source aspect ratio; pinning a
        # height instead would distort or crop.
        url = CS_URL.replace("cs=200x200", "cs=108x0")

        assert "cs=720x0" in largest_variant(url)

    def test_a_size_url_is_left_exactly_alone(self):
        # Its `sign=` covers 270x270 only — raising the size yields a signature error,
        # not a bigger picture.
        assert largest_variant(SIZE_URL) == SIZE_URL

    def test_already_largest_is_unchanged(self):
        url = CS_URL.replace("cs=200x200", "cs=720x720")

        assert largest_variant(url) == url

    def test_never_downgrades(self):
        url = CS_URL.replace("cs=200x200", "cs=1080x1080")

        assert largest_variant(url) == url

    def test_a_url_with_neither_parameter_is_unchanged(self):
        url = "https://sun9-1.userapi.com/impg/abc.jpg"

        assert largest_variant(url) == url

    def test_malformed_size_lists_do_not_raise(self):
        url = "https://x/y.jpg?as=notasize&cs=alsonot"

        assert largest_variant(url) == url


class TestUrlKey:
    def test_ignores_the_query_string(self):
        """VK re-signs URLs between scrapes; keying on the query re-downloads everything."""
        base = "https://sun9-1.userapi.com/impg/abc.jpg"

        assert _url_key(f"{base}?sign=AAA&u=1") == _url_key(f"{base}?sign=BBB&u=2")

    def test_different_paths_get_different_keys(self):
        assert _url_key("https://x/a.jpg") != _url_key("https://x/b.jpg")


class TestAttachmentStem:
    def test_photo_keys_on_vks_own_id(self):
        att = Attachment(type="photo", url="https://vk.com/photo-109302706_456239125")

        assert _attachment_stem(att) == "photo-109302706_456239125"

    def test_video_keys_on_vks_own_id(self):
        att = Attachment(type="video", url="https://vk.com/video9327611_171081182")

        assert _attachment_stem(att) == "video9327611_171081182"

    def test_playlist_matches_the_page_cache_naming_and_drops_the_access_key(self):
        att = Attachment(type="playlist", url="https://vk.com/music/playlist/-109302706_67754248_fbbb59c93a")

        assert _attachment_stem(att) == "music_playlist_-109302706_67754248"

    def test_a_link_hashes_its_target_url(self):
        att = Attachment(type="link", url="https://pitchfork.com/reviews/albums/123")

        assert _attachment_stem(att).startswith("link_")

    def test_an_attachment_with_no_id_falls_back_to_the_image_path_hash(self):
        # Comment attachments VK renders without a usable href.
        att = Attachment(type="photo", url=None, image_url="https://sun9-1.userapi.com/a/b.jpg")
        stem = _attachment_stem(att)

        assert stem.startswith("photo_")
        # …and is still stable across a re-signed URL
        att2 = Attachment(type="photo", url=None, image_url="https://sun9-1.userapi.com/a/b.jpg?u=9")
        assert _attachment_stem(att2) == stem


class TestImageExtension:
    def test_known_extensions_are_kept(self):
        assert image_extension("https://x/a.png?sign=1") == ".png"

    def test_anything_else_defaults_to_jpg(self):
        assert image_extension("https://x/a") == ".jpg"
        assert image_extension("https://x/a.php?id=1") == ".jpg"
