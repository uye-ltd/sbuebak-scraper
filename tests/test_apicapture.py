"""The two API transports, and the per-call filter rule (CLAUDE.md trap 8).

The batched shape is the one that bites: its URL names no method, and a parser written only
for the plain shape finds no ``items`` and yields **zero results without erroring**. VK sends
the *first* page of every list in the batch, so getting this wrong silently drops the head of
the collection — members 41-100, in the case that found it.
"""

import json

from src.parsers.apicapture import (
    AUDIO_KEYS,
    batch_requests,
    iter_api_calls,
    read_capture,
    request_params,
    response_items,
    walk_audios,
)
from src.parsers.subscribers import parse_members_capture

MEMBERS = "groups.getMembers"


def member(user_id: int) -> dict:
    return {"id": user_id, "first_name": f"U{user_id}", "last_name": "T", "domain": None}


def plain_entry(offset: int, ids: list[int], count: int = 3715, filter_: str = "") -> dict:
    """A plain ``POST /method/groups.getMembers`` with a form-encoded body."""
    return {
        "url": "https://vk.com/method/groups.getMembers",
        "body": f"group_id=1&count=100&offset={offset}&filter={filter_}&access_token=<redacted>",
        "response": {"response": {"count": count, "items": [member(i) for i in ids]}},
    }


def batch_entry(calls: list[tuple[str, str, list[int]]], count: int = 3715) -> dict:
    """A ``batch.call`` packing several calls; *calls* are (id, filter, member ids)."""
    return {
        "url": "https://vk.com/method/batch.call",
        "body": json.dumps(
            {
                "requests": [
                    {"id": cid, "method": MEMBERS, "params": {"group_id": "1", "filter": filt}}
                    for cid, filt, _ in calls
                ]
            }
        ),
        "response": {
            "responses": [
                {
                    "id": cid,
                    "body": {"response": {"count": count, "items": [member(i) for i in ids]}},
                }
                for cid, _, ids in calls
            ]
        },
    }


class TestPlainTransport:
    def test_yields_the_call_with_its_params(self):
        [(params, envelope)] = list(iter_api_calls(plain_entry(100, [1, 2]), MEMBERS))

        assert params["offset"] == "100"
        assert response_items(envelope) == ([member(1), member(2)], 3715)

    def test_an_empty_filter_param_means_unfiltered(self):
        # `filter=` arrives empty on every plain call; treating "present" as "filtered"
        # would discard the entire member list.
        [(params, _)] = list(iter_api_calls(plain_entry(0, [1]), MEMBERS))

        assert not params.get("filter")

    def test_ignores_an_entry_for_another_method(self):
        entry = plain_entry(0, [1])
        entry["url"] = "https://vk.com/method/wall.get"
        entry["body"] = "owner_id=-1"

        assert list(iter_api_calls(entry, MEMBERS)) == []


class TestBatchTransport:
    def test_pairs_replies_back_to_their_calls_by_id(self):
        entry = batch_entry([("a", "", [1, 2]), ("b", "friends", [9])])
        calls = list(iter_api_calls(entry, MEMBERS))

        assert len(calls) == 2
        by_filter = {params.get("filter"): response_items(env)[0] for params, env in calls}
        assert by_filter[""] == [member(1), member(2)]
        assert by_filter["friends"] == [member(9)]

    def test_response_items_unwraps_the_nested_batch_body(self):
        # The first implementation read `response.items`, which exists on the plain shape
        # but not on `responses[].body.response` — every batch entry parsed to zero
        # members, silently, and the batch is the only carrier of offset=0.
        _, envelope = next(iter(iter_api_calls(batch_entry([("a", "", [1])]), MEMBERS)))

        assert response_items(envelope) == ([member(1)], 3715)

    def test_batch_requests_returns_none_for_a_form_encoded_body(self):
        assert batch_requests("group_id=1&count=100") is None

    def test_batch_requests_returns_none_for_malformed_json(self):
        assert batch_requests('{"requests": [') is None


class TestFilterRule:
    def test_one_request_mixes_filtered_and_unfiltered_calls(self):
        """The filter is per *call*, so testing the HTTP request as a whole is wrong."""
        entry = batch_entry([("a", "", [1, 2]), ("b", "friends", [90]), ("c", "donut", [91])])

        members, total = parse_members_capture([entry])

        assert sorted(s.id for s in members) == [1, 2]
        assert total == 3715

    def test_unsure_reports_the_same_count_as_the_real_list(self):
        """So the response is not a discriminator either — only the request params are."""
        entry = batch_entry([("a", "unsure", [90, 91])], count=3715)

        members, _ = parse_members_capture([entry])

        assert members == []

    def test_an_unknown_filter_name_is_still_excluded(self):
        # The set of filter names is open-ended; this must never become a blocklist.
        entry = batch_entry([("a", "some_new_filter_vk_added", [90])])

        assert parse_members_capture([entry])[0] == []

    def test_members_are_deduplicated_across_pages(self):
        entries = [plain_entry(0, [1, 2]), plain_entry(100, [2, 3])]

        members, _ = parse_members_capture(entries)

        assert sorted(s.id for s in members) == [1, 2, 3]


class TestRequestParams:
    def test_merges_query_string_and_form_body(self):
        params = request_params("https://vk.com/method/x?a=1", "b=2&c=")

        assert params == {"a": "1", "b": "2", "c": ""}

    def test_accepts_a_json_body(self):
        assert request_params("", '{"group_id": 1}') == {"group_id": "1"}


class TestReadCapture:
    def test_skips_malformed_lines_and_non_objects(self, tmp_path):
        path = tmp_path / "capture.jsonl"
        path.write_text('{"a": 1}\n\nnot json\n[1,2]\n{"b": 2}\n', encoding="utf-8")

        assert list(read_capture(path)) == [{"a": 1}, {"b": 2}]

    def test_a_missing_file_is_empty_not_an_error(self, tmp_path):
        assert list(read_capture(tmp_path / "nope.jsonl")) == []


class TestWalkAudios:
    def test_finds_audio_objects_at_any_depth(self):
        payload = {
            "response": {
                "audios": [{"artist": "A", "title": "T", "owner_id": 1, "id": 2, "duration": 10}],
                "block": {
                    "playlists": [
                        {
                            "audios": [
                                {
                                    "artist": "B",
                                    "title": "U",
                                    "owner_id": 3,
                                    "id": 4,
                                    "duration": 20,
                                }
                            ]
                        }
                    ]
                },
            }
        }

        assert [a["title"] for a in walk_audios(payload)] == ["T", "U"]

    def test_a_playlist_is_not_an_audio(self):
        # A playlist carries artist/title/owner_id/id too; `duration` is the discriminator.
        playlist = {"artist": "A", "title": "T", "owner_id": 1, "id": 2, "count": 9}

        assert list(walk_audios(playlist)) == []

    def test_audio_keys_are_the_documented_four(self):
        assert AUDIO_KEYS == {"artist", "title", "owner_id", "id"}
