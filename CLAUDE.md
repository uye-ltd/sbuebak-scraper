# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this
repository.

**Division of labour with `README.md`.** The README is the user-facing reference: every
subcommand and flag, where the output lands, how to resume, what to do when something looks
wrong. This file holds what the code and the README cannot tell you — the data-flow rationale
per command, the invariants a change must preserve, the measured numbers behind them, the VK
selectors, and the Traps section. When the two would overlap, the README wins and this file
points at it.

## Project Overview

Python web scraper targeting VK public communities (default: `uyebark`, https://vk.com/uyebark).
Extracts wall posts, full comment trees (with nested replies), playlists with complete
tracklists, and subscribers via Selenium + BeautifulSoup4. Exports to JSON and CSV.

Post fields are read from the **VK API response embedded in each saved page**, not from the
rendered DOM — see Key implementation details. Playlists are scraped separately and matched
back onto posts by id or title, which is what gives pre-2017 posts their full tracklists.
Subscribers follow the same "payload, not DOM" principle one step further: their API
responses are not embedded in any page, so they are **recorded off the wire** as the
followers modal fetches them.

Pictures — post photos, video stills, link previews, playlist covers, member avatars — are
downloaded by every command unless `--no-images` is passed, over plain HTTP rather than
through the browser; see the `images` phase below.

The recurring theme, and the thing to preserve in any change: **prefer VK's own API payload
to its rendered DOM**, and treat "we got some rows" as no evidence of completeness — see
Traps.

## Commands

**`README.md` is the command reference** — every subcommand, every flag, the output paths,
troubleshooting. It is written for someone running the scraper and is kept current; do not
restate it here. What matters when *changing* the code:

```bash
uv sync                                 # includes the `dev` group: ruff, pytest

# The one ordering constraint: `playlists` must precede the final `posts` parse, because
# pre-2017 posts can only get complete tracklists from the community listing.
uv run scraper posts
uv run scraper playlists
uv run scraper posts --no-scraping      # re-parse, matching posts ↔ playlists

# Re-parse from the cache with no browser — how to check a parser change against real data
uv run scraper posts --no-scraping --no-images
uv run scraper status                   # one row per pipeline, `audios` included
uv run scraper status --deep            # + discovered-vs-downloaded, the completeness answer
uv run scraper status --owner-id 79176324   # the audios{owner} scope

# Lint / format / test
uv run ruff check src/ tests/
uv run ruff format src/ tests/
uv run pytest
```

The tests cover the pure functions only — text and date parsing, the two API transports and
the filter rule, the playlist page states, the post payload path and the comment tree, the
image-URL rules, the path helpers, the CLI's flag parsing. No browser and no network: the one
place a driver is needed, `scroll_loop`, is exercised through a stub in
`tests/test_scroll_loop.py` that answers `page_source` and the two scripts the loop runs.

The fixtures under `tests/fixtures/` are real markup and a real `wall.getById` response cut
from cached pages, so a selector test fails for the same reason a real scrape would. **The
people in them are invented** — fixtures are committed, and the commenters and signer of a
real post are real people; the structure, testids and VK's own quirks are untouched.

**Verifying a refactor**: copy `data/{slug}/*.json` aside, re-parse with `--no-scraping
--no-images`, and diff. Anything that is not a deliberate behaviour change should come back
byte-identical — the whole pipeline is a pure function of what is in `pages/`.

## Structure

```
src/
├── main.py      # entry point: build the parser, dispatch, turn a ConfigError into exit 2.
│                #   Inside the package because the wheel ships src/ only — a root-level
│                #   main.py was missing from every built wheel (scraper = src.main:main)
├── cli/
│   ├── cli.py       # build_parser() over the _COMMANDS registry
│   ├── types.py     # Command protocol + CommandName — the registry is typed against these
│   ├── common.py    # add_scope_args / add_common_args / add_owner_args (the flag groups),
│   │                #   owner_from_args + window_size (flag parsing shared by three commands),
│   │                #   config_from_args, browser_session + BrowserSession,
│   │                #   run_with_session_retry (the InvalidSessionIdException loop,
│   │                #     bounded by MAX_SESSION_RESTARTS)
│   └── commands/    # one module per subcommand: posts, playlists, subscribers, audios,
│                    #   compress (+ uncompress), status
├── images.py    # largest_variant / make_ref, the three *_image_refs collectors,
│                #   download_images / stamp_image_paths / download_and_stamp
├── capture.py   # WRITE side of the API capture log: redact_secrets, append_capture,
│                #   load_captured_members. Shared by subscribers, audios and playlists —
│                #   it lived in scrapers/subscribers until two siblings imported it
├── config.py    # Config dataclass (paths, timeouts, limits, gzip_pages), LOGIN_URL,
│                #   comment_pause_sec (expanding comment threads) and expand_pause_sec
│                #     (settling a long tracklist) are separate: expand_playlist used to
│                #     borrow the comment pause, so tuning one retimed the other,
│                #   ConfigError (the only exception main turns into exit 2)
│                #   + KNOWN_PLAYLISTS_URLS / resolve_playlists_url()
│                #   + scope / entity_name / scope_key (what the output dirs are called),
│                #   check_dir_name(), capture_path(),
│                #   playlists_cache_dir() — the ONE cache shared by all commands,
│                #   images_dir() — per-command, deliberately NOT shared
├── browser.py   # Selenium WebDriver factory + manual-login helper (is_logged_in probes
│                #   window.vk.id so a reused profile skips the prompt)
│                #   + install_api_recorder(patterns) / recorder_source / drain_api_capture
├── js/          # the browser-side scripts, as real .js files read via read_js():
│                #   api_recorder, music_ready, modal_scroll_host,
│                #   community_page_ready, audios_link_href.
│                #   The name is a `ScriptName` Literal, not a free-form str, and
│                #   tests/test_js.py holds it to the files on disk in both directions
├── models.py    # Post / Attachment / Track / Playlist / Comment / Subscriber — shapes only
├── output.py    # write_json, write_csv, write_records_csv + the *_CSV_FIELDS column orders
├── helpers/
│   ├── text.py  # get_text, get_multiline_text, get_int, image_src, comment_level (BS4)
│   ├── vktext.py# normalize (VK markup/entities), split_service_info → ReleaseInfo
│   ├── dates.py # parse_vk_date, format_vk_date
│   └── io.py    # write_page, read_page, page_exists, page_stem, list_snapshots,
│                #   list_pages, has_final_snapshot / final_snapshots,
│                #   snapshot_index / next_snapshot_index / unfinalize_snapshots
│                #     (what lets an interrupted scroll add to a directory, not overwrite it),
│                #   compress_pages, decompress_pages
├── parsers/
│   ├── prefetch.py     # extract_prefetch, wall_get_by_id, has_post_payload
│   ├── apicapture.py   # READ side: iter_api_calls / response_items / read_capture —
│   │                   #   the two API transports (plain + batch.call);
│   │                   #   walk_audios / AUDIO_KEYS (shared by playlists + audios)
│   ├── audios.py       # audio_pool, iter_captured_playlists, access_keys,
│   │                   #   parse_collection_rows, merge_tracks, audios_total,
│   │                   #   playlists_total
│   ├── posts.py        # post_url, parse_post_ids (listing),
│   │                   #   parse_posts_payload (API), parse_post/parse_post_page (DOM),
│   │                   #   parse_comments
│   ├── playlists.py    # parse_playlists_page (works for both listings),
│   │              #   parse_playlist_page,
│   │              #   parse_playlist_tracks, playlist_page_state /
│   │              #   is_complete_playlist_page, title_keys, playlist_id_from_url
│   └── subscribers.py  # iter_member_calls (batch.call + plain), parse_members_capture,
│                       #   parse_members_payload, members_count,
│                       #   parse_subscribers_page (DOM fallback)
└── scrapers/
    ├── common.py       # scroll_loop (finalization, resumption), download_pages, navigate,
    │                   #   open_music_page / wait_for_music_page (shared by audios+playlists)
    ├── posts.py        # scroll_wall, extract_post_ids_from_scrolls,
    │                   #   post_html_path, download_post_pages, parse_posts_from_pages
    ├── playlists.py    # scrape_playlists (catalog) / scroll_owner_playlists (audios
    │                   #   section) + owner_scrolls_dir, download_playlists,
    │                   #   expand_playlist, playlist_html_path, parse_playlists_from_pages
    ├── subscribers.py  # scroll_subscribers, parse_subscribers_from_capture
    └── audios.py       # scroll_audios, extract_tracks_from_scrolls,
                        #   parse_audios_from_pages  (tracks only — playlists moved out)
tests/           # pytest over the pure functions; fixtures/ holds real markup cut from
                 #   cached pages. No browser, no network — `uv run pytest`
```

**Every command is the same skeleton**, and `src/cli/common.py` is where that skeleton
lives rather than being copied four times: `config_from_args` builds the shared Config,
`browser_session` opens and closes the driver, and `run_with_session_retry` reopens it when
VK kills the session mid-phase. A command module should contain only what is specific to it.

**`posts` and `playlists` share one shape**: a scroll phase that only writes snapshots, an
extractor that reads the item keys back off those snapshots, a download phase keyed on a
plain `list[str]`, and a parse phase that enumerates the cached pages and recovers each key
from the filename.

**`subscribers` deliberately does not have the download phase** — members come from API
responses recorded during the scroll, not from a page per member, so its record is
`api/capture.jsonl` and its parse phase reads that. What all three *do* share is the
invariant: nothing is handed between phases in memory or through a temp file; each phase
re-derives what it needs from disk.

**Errors that are the user's to fix raise `ConfigError`**, which `main` reports as exit 2
with no traceback. Commands do not call `sys.exit` themselves. It is deliberately narrower
than `ValueError`: catching that meant an `int()` failing deep in a parser forty minutes
into a run was presented as a mistyped flag.

`src/main.py` and all modules within `src/` use absolute imports (`from src.config import Config`).

## Data flow

Every command has two phases, each independently skippable via `--no-scraping` / `--no-parsing`.

### `posts` command

**Scraping phase:**

1. **Phase 1 — wall scroll** (`scroll_wall`): Navigates to `https://vk.com/{community_slug}`, calls `scroll_loop` → saves snapshots to `pages/posts/scroll_NNNN.html[.gz]`, renames last to `scroll_NNNN_final.html[.gz]` on completion. Stops when at page bottom AND no new posts for `max_unchanged_scrolls` consecutive scrolls (or `max_posts` reached) — both conditions, which is what the code now actually does: it used to count bottom-hits alone, and the loop moves 3-4 viewports a step, so it could stop while VK was still appending. Discovery only — it returns nothing.
2. **Phase 2 — id extraction** (`extract_post_ids_from_scrolls`): Re-reads every snapshot with `parse_post_ids` and returns `{owner_id}_{post_id}` strings in first-seen order (~20 s over 431 snapshots). Every later phase is keyed on that id.
3. **Phase 3 — individual pages** (`download_post_pages`): For each id, navigates to `post_url(id)`, expands all comment threads, saves full HTML to `pages/posts/wall{id}.html[.gz]`. A cached page counts as downloaded only if it holds a post payload (`_has_usable_post`), so saved error pages are retried.
4. **Phase 4 — playlist pages** (`download_playlist_pages`): Collects the playlist ids referenced by the cached post payloads (`playlist_keys_from_pages`, payload-only — no DOM parsing) and downloads each playlist's own page via the shared `download_playlists`. Complements the `playlists` command by also catching playlists owned by *other* communities, which the community listing does not include.

**Parsing** (`parse_posts_from_pages` generator → `write_json`): builds a `PlaylistIndex` once, then for each `pages/posts/wall{id}.html[.gz]` builds the `Post` from the embedded API payload, falling back to that same page's DOM (both inside `parse_post_page`), fills in full playlist tracks (`enrich_playlist_tracks`, by id then by title), and attaches DOM-parsed comments (`parse_comments`). The wall snapshots are **not** consulted — they are a discovery listing and a strictly worse source than the payload for every field. Writes `data/{slug}/posts.json` + the CSV, and logs an enrichment summary (matched by id / by title / still empty).

**Run `playlists` before the final `posts` parse** — the pre-2017 posts can only get complete tracklists from the community listing.

`--no-scraping`: skips Phases 1–4, parsing from existing `pages/` only.

**Never delete `pages/posts/scrolls/`.** The wall is virtualized (see Traps), so the
snapshots are the *only* record of which posts exist. Losing them means no future run can
discover a post whose page was never downloaded.

### `playlists` command

Playlists only — the *tracks* of an audio collection belong to `audios`. The two were one
command until the split; keep them separate.

**Two listing sources, and they are not interchangeable.** The CLI picks by whether an
owner was given (`--audios-url` → `owner_from_url`, else `--owner-id`):

| | Source | Scroll | Snapshots |
|---|---|---|---|
| **catalog** (no owner) | `music/catalog/<token>` via `Config.resolve_playlists_url()` | `scrape_playlists` | `pages/playlists/{scope}/scrolls/` |
| **audios_section** (owner) | `/audios{owner}?section=playlists` | `scroll_owner_playlists` | `pages/playlists/{scope}/scrolls_audios{owner}/` |

`playlists.json` records which one ran in `source` + `owner_id`, because both write to
`data/{scope}/playlists.json` and would otherwise be indistinguishable after the fact.

**The two snapshot directories must stay separate** — see Traps. Both save
`MusicPlaylistItem_Cell` snapshots under one scope, so a shared directory means whichever
source ran first leaves a `scroll_*_final` marker, the second skips its scroll entirely
(`scroll_loop`'s finalized check), and the parse reports the *other* source's listing with
no error. `extract_playlists_from_scrolls(config, scrolls_dir=…)` takes the directory for
exactly this reason.

An owner run additionally: installs `AUDIO_RECORDER_PATTERNS` (a music page paginates
through `catalog.*`, and those responses are the only source of the `access_key` a private
or followed playlist needs in its URL), and passes `keys=` to the parse so the **shared**
page cache does not hand it all 2000 community playlists (trap 9 corollary).

Each listing entry is a `MusicPlaylistItem_Cell` carrying `data-id="{owner_id}_{playlist_id}"`;
the page appends ~20 more per scroll, so later snapshots are supersets. Then
`download_playlists` fetches every playlist's own page to
`pages/playlists/{slug}/music_playlist_{owner}_{id}.html[.gz]`.

**The `?section=playlists` listing does not paginate past its first render** (measured
2026-08-10, owner `79176324`): the header says `365 плейлистов`, the listing goes 10 → 22
and then flat for 7 scrolls before bottom-detection ends it, and only 10 playlists reach
the capture log. `scroll_owner_playlists` now logs `INCOMPLETE` against `playlists_total`
instead of reporting 22 as if complete — the old `audios` code wrote `playlists_count: 22`
silently. The cause is unresolved. The probe that would find it (scrollable-container census, four
scroll strategies, raw `catalog.*` dumps) is **not in the repo** — it was a throwaway under
`scripts/`, which `.gitignore` still excludes. Until someone rewrites it, the catalog source
is the one to trust for a community.

**Parsing** (`parse_playlists_from_pages`): reads each cached page — title from
`MusicPlaylistPage_Title`, tracks from `parse_playlist_tracks` — merges the title/author
from the listing snapshots, writes `data/{slug}/playlists.json`. Pass the listing dict in
to avoid re-extracting it (the CLI does).

`update_time` comes from `MusicPlaylist_UpdatableDateSubtitle`, whose
`` <time datetime="17/04/2017, 04:28:31"> `` is parsed by attribute, never from the
"4:28" label beside it. Two things are worth knowing before "improving" it:

- **It is edit time; VK renders no creation time on a playlist page.** `create_time` exists
  only on the API playlist object, and this page prefetches nothing but
  `account.getLeftAds` (trap 3). `wall.getById` payloads do carry both `create_time` and
  `update_time`, but only for playlists attached to a post — 714 of the 2022 listed here.
- **The rendered value is Moscow time.** Cross-checked against the API's `update_time` on
  those 714: the DOM is that timestamp + 3 h, to the second, so `parse_vk_datetime` needs no
  tolerance and the stored value matches the API exactly.

Album-style pages (a personal collection's albums, `MusicAlbumPlaylist_Subtitle`
"Альбом · Рок · 2015") have no `<time>` at all and no date to give — 22 of the 2022 records
are those, plus one page that is not a playlist page. They are left without the key rather
than given the album year, which is a release year, not a date.

`extract_playlists_from_scrolls` reads snapshots **newest-first and stops as soon as one
adds nothing**: this page appends to the DOM rather than virtualizing it, so the final
snapshot alone normally carries the whole listing. Measured on uyebark: 2 snapshots read
instead of 106, 3.1 s instead of 102 s, byte-identical result. Do not copy this to the
wall — see Traps.

`--no-scraping`: parses existing pages only.

**Shared page cache.** `playlist_html_path` keys on `{owner_id}_{playlist_id}` with the
access_key *stripped*, because the listing and a post attachment can carry different keys
for the same playlist. The `playlists` and `posts` commands therefore share one file per
playlist and never download it twice.

### `subscribers` command

**Members are an API resource, not DOM.** Like posts, they come from `groups.getMembers` —
but only the *first 40* are in the page's prefetch cache; the followers modal fetches the
rest by XHR as it scrolls. There is **no access token anywhere in the page** (checked:
`access_token`, `api_id`, `apiConfig` all absent) and **no deep link to the modal**, so we
can neither call the API ourselves nor SSR more of it. Instead `browser.install_api_recorder`
wraps `fetch`/`XMLHttpRequest` via the same `Page.addScriptToEvaluateOnNewDocument` hook
that patches `navigator.webdriver`, and we scroll the modal to make VK fetch the pages for us.

**Scraping** (`scroll_subscribers`): navigates to the community wall, reads `members_count`
and the free 40-member seed out of the prefetch cache, clicks `[data-testid="group-followers"]
[role="button"]`, then drives `scroll_loop` over the modal. Each step drains
`window.__vkCapture` and **appends the recorded responses to
`pages/subscribers/{slug}/api/capture.jsonl`**. `stop_fn` ends the scroll the moment unique
members reach `members_count`.

**Parsing** (`parse_subscribers_from_capture`): reads that JSONL, dedupes by user id, writes
`data/{slug}/subscribers.json` + `.csv`. Falls back to DOM-parsing the snapshots only if the
capture log is empty (names and URLs only, no ids).

**Two transports carry the members, and the parser must handle both** (verified live,
2026-08):

| | URL | Request body | Response |
|---|---|---|---|
| Batched | `/method/batch.call` | `{"requests":[{"id","method","params"}, …]}` — **three** `groups.getMembers` calls at once: plain, `filter:friends`, `filter:donut` | `{"responses":[{"id","body":{"response":{count,items,next_from}}}]}`, paired back by `id` |
| Plain | `/method/groups.getMembers` | form-encoded `group_id&count=100&offset=N&filter=&fields&access_token` | `{"response":{count,items,next_from}}` |

Pagination is **`offset`-based, 100 per page** (not the `next_from` cursor, though the
response carries one). The modal opens with the batch at `offset=0` and then issues plain
calls at 100, 200, 300, … — so **the batch is the only carrier of the first 100 members**.
A parser that only understands the plain shape silently drops them and loses members 41–100
(the prefetch seed covers just 1–40). `iter_member_calls` yields `(params, envelope)` per
call for both shapes; only then is the filter applied.

**Only the *unfiltered* call is the member list.** The `filter` is a **per-call** param, so a
single batched HTTP request contains both filtered and unfiltered calls — testing the request
as a whole is wrong. Known filters are `friends`, `donut`, `unsure`, `unsure_friends`, and the
list is clearly open-ended, so the test is *absence of a truthy filter*, never a blocklist.
Note also that `filter=` arrives **empty** on the plain calls (meaning unfiltered), and that
`unsure`/`unsure_friends` **report the same `count: 3715` as the real list**, so the count is
not a discriminator either. Measured on uyebark: of the 100 people behind `filter=friends`,
15 were genuine members and 85 were not — those 85 are what leaks in if this is got wrong.

**The capture log is scrubbed before it is written.** The plain calls carry the logged-in
user's `access_token` in the request body; `redact_secrets` strips it (plus `sig` /
`client_secret`) in `append_capture`, because only `filter` is needed downstream and a capture
log is the kind of file that gets pasted into a bug report.

`--no-scraping`: re-parses `capture.jsonl` alone — no browser, byte-identical result.

**The capture log, not the snapshots, is this pipeline's record** (the opposite of the wall).
That is why `scroll_subscribers` passes `force=True` to `scroll_loop`: a finalized scroll that
nonetheless left the capture short must be redone. `pages/subscribers/{slug}/scrolls/` is a
debugging artefact and can be deleted; `api/capture.jsonl` cannot.

**There are no individual profile pages.** Every `Subscriber` field comes from the API item, so
nothing is downloaded per member. The old design fetched ~1 MB of React shell per member
(~3.7 GB for uyebark) to read a name and a city, used `is_cached=page_exists` so saved error
pages were cached forever, and wrote VK's `"Такой страницы нет"` error title into the output as
a person's name. Do not reintroduce it; if `city`/`bio` are ever wanted, add it as an opt-in
enrichment pass with a predicate that validates the page actually parsed.

### `audios` command

Scrapes the **track list** of a personal (or community) audio collection —
`https://vk.com/audios{owner_id}?section=all`. Owner-scoped, so output lands in
`data/audios{owner}/` and pages in `pages/audios/audios{owner}/` via `Config.scope`.

**Tracks only.** The same collection's playlists are `playlists --audios-url <same link>`.
The two used to be one command, which made it impossible to ask for either half alone;
`--no-playlists` and the `playlists` / `playlists_count` keys in `audios.json` are gone with
it. `--no-images` is accepted (it is a shared flag) but does nothing here — a `Track` holds
no artwork, and the covers left with the playlists. Note the captured audio objects *do*
carry `album.thumb` up to 1200px (2222 of 5159 on owner 79176324), so per-track album art is
available if it is ever wanted.

**Only two URLs are real** (verified 2026-08-10): `?section=all` is the collection and
`?section=playlists` its playlists. The bare `/audios{id}` **and `?section=albums`** both
render VK's music *home* — recommendation blocks, ~34 rows that are not the collection at all.
Scraping either silently yields the wrong data with no error.

**The DOM is the membership record here; the API is only enrichment.** This inverts the rule
the other three commands follow, and deliberately:

- The list is **not virtualized** — rows accumulate (measured 118 → 278 over 10 scrolls, first
  row still mounted), so the newest snapshot is a superset and the extractors read
  newest-first with an early stop, like the playlists listing rather than the wall.
- The tracks *are* in the API, but inside `catalog.getAudio`, whose response is a whole
  catalog: `audios`, `playlists`, recommendation blocks, and each playlist's own tracks.
  Harvesting audio-shaped objects out of it wholesale mixes recommendations into "my music" —
  the same class of error as `filter=friends` in the member list. Measured on one page: 233
  audio objects captured, of which only 117 were in the collection.

So `parse_collection_rows` (DOM) defines membership, `audio_pool` (capture) is looked up by
`{owner}_{id}` to add the exact artist/title and the `date` the track was added, and anything
in the pool that is not in the DOM is discarded. Over-harvesting is safe precisely because it
is intersected with an authoritative set.

**Pagination is `catalog.*`, not `audio.get`.** The recorder therefore matches the whole
`catalog.` namespace (`AUDIO_RECORDER_PATTERNS`): the load fires `catalog.getAudio`, and each
scroll page comes from a sibling `catalog.*` call. A first probe matching only `audio.`/
`playlist` captured the initial payload and **nothing at all from ten scrolls**.

**There is often no completeness oracle.** A community page states its total in
`AudioCatalog_Header` (`"UYEBAR 10 000 треков"`, parsed by `audios_total`), but a user's own
collection states none — the scroll just runs to exhaustion. The playlists listing *does*
report one (`"365 плейлистов"`, `playlists_total`), so that half gets a `stop_fn`.

**Negative owners work.** `audios-109302706` renders the community's music (100 rows, 20
playlist cells) rather than bouncing to the wall — unlike the retired `/audios-{gid}?album_id=`
form in trap 4.

The playlists half of this page now lives in the `playlists` command, where it reuses the
existing machinery unchanged: `parse_playlists_page` works verbatim on the listing
(`MusicPlaylistItem_Cell` → `data-id`) and `download_playlists` fetches each page into the
**shared** cache. Two things make that safe, and both are easy to drop when editing that
path:

- `download_playlists(access_keys=…)` supplies the `_{access_key}` suffix, harvested from the
  captured playlist objects. Public community playlists do not need it; a private or followed
  playlist in a personal collection does. It affects the URL only — the cache path stays
  access-key-free so one playlist is still one file.
- `parse_playlists_from_pages(keys=…)` **must** be passed the owner's keys. The cache is
  shared, so without the filter an owner run reports every playlist ever downloaded —
  2000 community playlists — as that owner's.

### The `images` phase (all commands)

Every command ends its parse phase by downloading the pictures its records point at, into
`config.images_dir(name)` = `pages/{name}/{scope}/images/`, and stamping the saved location
onto the record as `image_path` (relative to the pages dir). `--no-images` skips it. All of
it lives in `src/images.py`.

| Command | Refs collector | What it fetches |
|---|---|---|
| `posts` | `post_image_refs` | post photos, video stills, link previews, attached-playlist covers, and comment attachments |
| `playlists` | `playlist_image_refs` | playlist cover art |
| `subscribers` | `subscriber_image_refs` | member avatars |
| `audios` | `playlist_image_refs` | the collection's playlist covers |

**It runs before the JSON is written**, because the record has to carry its `image_path`.
That also means it belongs to the *parse* phase, not the scrape: `--no-parsing` skips images
too, and `--no-scraping` downloads them perfectly well.

**No browser and no credentials.** VK's image CDN serves these URLs to anyone (verified
2026-08-10 on all five kinds), so this is plain `httpx` — the one dependency added for it —
with a thread pool. That is what lets a `--no-scraping` re-run fetch images with no Selenium
session at all, and it is worth preserving: routing images through the driver would tie them
to a live login and cost an order of magnitude in time.

**Where the URLs come from**, since they were not all being parsed before:

| Source | Where | Largest size |
|---|---|---|
| Post photo | payload `photo.sizes` (`_largest_photo`) | 1500x1500 measured |
| Link preview | payload `link.photo.sizes` | 537x240 measured |
| Video still | payload `video.image[]` (`_largest_image`) | 1280x720 measured |
| Playlist cover, attached to a post | payload `audio_playlist.photo.photo_{N}` (`_largest_thumb`) | 300x300 — the `photo_1200` *key* still serves 300x300 |
| Playlist cover, from a playlist page | DOM `MusicPlaylistPage_Cover` CSS `background-image` | 270x270, signed per size |
| Playlist cover, from the listing | DOM cell `background-image` | 270x270 |
| Comment attachment | DOM `<img src>` | 108x192 as rendered → **540x960** rewritten |
| Member avatar | API item `photo_200` | 240x240 as given → **720x720** rewritten |

**`largest_variant` is what makes the last two "largest available".** Newer VK image URLs
carry the requested rendition in `cs=WxH` and the whole menu in `as=`, both covered by the
same `u=` signature — so raising `cs` to the biggest entry in `as=` needs no new signature
and is not a guess. Older URLs instead carry `size=270x270` with a **per-size `sign=`**;
those cannot be rewritten and are left alone. Don't "improve" this by editing `size=`.

**A failed download must leave no file.** VK answers a dead image URL with an HTML error
page; saved as `.jpg` it would count as cached forever — the same class of bug as
`has_post_payload` and `is_complete_playlist_page`. `_fetch_one` therefore checks the
content-type and writes through a `.part` file that is only renamed once the bytes are
known to be an image. Failures are counted and warned about, never silently absorbed.

**Filenames are derived from VK ids, never from the URL.** `photo-109302706_456239125.jpg`,
`music_playlist_-109302706_67754248.jpg`, `id5487.jpg`. This is what makes "already on disk"
a valid skip: VK's image query strings hold per-request signatures that change between
scrapes, so a URL-derived name would re-download everything every run. Where there is no id
(link previews, comment attachments VK renders without an href) the fallback hashes the
URL **path only**, for the same reason.

**`images_dir` is per command, unlike the playlist page cache.** A playlist cover is
270x270 from a playlist page but 300x300 from a post payload; one shared file would let
whichever command ran first pin the smaller version permanently. Cover art is small — the
duplication is the cheaper mistake, and it keeps each command's output self-contained.

Measured on uyebark: 2098 post image refs (2035 unique files, ~400 MB), 1995 of 2000
playlists have a cover, 3715 avatars at ~800 MB.

### `compress` / `uncompress` commands

`compress_pages` / `decompress_pages` from `helpers/io.py` — `rglob` the pages directory, convert each file, delete the original. Skip files whose counterpart already exists.

`--no-delete` (`delete_originals=False`) converts without unlinking the source, leaving both
forms on disk. That needs no reader change and cannot confuse anything downstream, because
`_matching_pages` already collapses a plain/`.gz` pair onto the compressed one — the state a
half-finished compress run leaves behind anyway. The skip rule is unaffected: a file whose
counterpart exists is still counted as skipped and never rewritten, under either mode.

## Key implementation details

**Posts come from VK's embedded API response, not the DOM.** Every individual post page ships the data its React frontend would otherwise fetch:

```html
<script>window.cur = Object.assign(window.cur || {}, {"apiPrefetchCache":[…]})</script>
```

`parsers/prefetch.py` decodes it (`html.find('{"apiPrefetchCache"')` + `JSONDecoder().raw_decode`) and `wall_get_by_id` returns the `wall.getById` response — `{items, profiles, groups}`. `parsers/posts.py:parse_posts_payload` maps that to `Post`. This is why post text keeps its newlines, links are full-length, hashtags aren't broken at `-`, timestamps are exact, and playlists carry track lists — none of which is recoverable from the rendered DOM.

- `parse_post_page(html)` tries the payload first, then falls back to the DOM parser (`parse_post`).
- **Comments are not in the payload** (VK fetches them by XHR after load) — they stay DOM-parsed.
- Wall scroll snapshots are read for **ids only** (`parse_post_ids`, attribute-only). There is no reason to parse anything else out of them: the post's own page is a better source for every field, and the full DOM parse that used to run there was discarded downstream.
- Pages saved while VK served an error/captcha are ~27 KB with no prefetch blob. `has_post_payload` detects them; `download_post_pages` passes it as `is_cached` so they are re-fetched rather than treated as cached forever.

**The same prefetch blob carries the community's members.** On the *community* page (not a
post page) the cached methods are `utils.resolveScreenName, groups.getById, users.get ×2,
groups.getMembers ×5, account.getLeftAds`. `groups.getById` →
`response["groups"][0]["members_count"]` is the authoritative total (`members_count()`), and the
one unfiltered `groups.getMembers` holds the first 40 members plus a `next_from` cursor. See the
`subscribers` command above for why the remaining pages have to be recorded off the wire.

**Text normalisation (`helpers/vktext.py`)**: `normalize` resolves VK's inline markup — `[#alias|display|url]` → the full URL, `[id123|Name]` → `Name` — unescapes HTML entities, and drops NBSP / zero-width characters while keeping `\n`.

**Service block (`helpers/vktext.py:split_service_info`)**: uyebar reviews end with a fixed block, parsed bottom-up and anchored on the `Album, YYYY` line:

```
<review body>

полный альбом:            ← any short "label:" line + bare URL is stripped
https://vk.com/audios-…

American Music Club       ← artist
Mercury, 1993             ← album, year
(Virgin/Reprise)          ← label

#mope_rock #slowcore      ← tags (line where every token starts with '#')
```

`text_raw` keeps everything; `text` is the body alone. All release fields are optional — announcement and podcast posts have no block, and ~13 % of posts legitimately parse to none.

**Playlist track lists** come from the playlist's own page, never from the post:

- A post page prefetches only the **first 3 tracks** of an attached `audio_playlist`, though `count` is accurate.
- A playlist page does **not** prefetch its tracks at all (VK fetches them by XHR) and renders only **5 rows** until "Показать все" (`audiolistitems-expandbutton`) is clicked. `expand_playlist` clicks it and waits for the row count to settle; `parse_playlist_tracks` then reads `MusicTrackRow_Title` / `_Authors` / `_Duration`, with the audio id from `data-audio-id`.
- **A wait after `driver.get()` is mandatory**, not cosmetic: `page_load_strategy="none"` means `driver.get()` returns immediately, so saving `driver.page_source` without waiting captures the *previous* page. This silently produced 75 identical garbage files once.

`PlaylistIndex` (`scrapers/posts.py`) matches playlists into posts two ways:

1. **By id** — `{owner}_{id}` parsed out of the attachment URL. Exact.
2. **By title** — for pre-2017 posts whose album is attached as N loose `audio` objects with no playlist object at all. Those hit VK's **10-attachment ceiling** (9 audio + 1 photo), so a 9-track attachment is usually truncated. `_audio_group_attachment` folds them into a synthetic playlist, and the real tracklist is recovered by matching the post's `artist - album` against the community's playlist titles (VK's convention, ~84 % literal).

`title_keys` (`parsers/playlists.py`) indexes each playlist under several normalized
forms so matching stays *exact* (string equality) while absorbing real spelling variance:
`VA` ↔ `Various Artists`, `S/T` ↔ the artist name, a trailing `EP`/`LP`, parenthesised
translations (`Masumi Hara - 夢の4倍 (4 X A Dream)`), and one-token folds
(`Volume`/`Vol.`, `&`/`and`, a leading `The`). Keys that two playlists share are dropped
rather than guessed between. Tracks are only ever replaced by a **longer** list, so a bad
match cannot shrink good data.

Measured against the full 2000-playlist listing (uyebark, 2026-08):

| Path | Result |
|---|---|
| By playlist id | 669 / 677 — the 8 misses are playlists owned by *other* communities, which the listing does not include (`posts` phase 4 still fetches those) |
| By title | 582 / 652 = **89 %** |
| Ambiguous title keys dropped | 5 |

**Do not add album-only title matching.** It looks like an easy +13, and it is wrong:
`"Julianna Barwick - Will"` matches the listing's `"Matt Karmil - Will"` — different
artists, same one-word album. Keeping the artist in every key is what makes exact
matching safe. Of the ~70 that stay unmatched, some albums were simply never made into
playlists (*Shaken-Up Versions*, *$uccessor*, *Headquarters*), and others differ by a typo
in VK's own data (*Now Wait For Last Year* vs the listing's *…Last Year**s***, *Throat* vs
*Throat**s***) that only fuzzy matching would bridge.

## Traps (each of these has already cost a wasted scrape)

**1. `driver.get()` does not wait — every download needs an `after_navigate` hook.**
`create_driver` sets `page_load_strategy="none"`, so `driver.get()` returns before the
page has loaded anything and `driver.page_source` returns the **previous** page. Passing
`after_navigate=None` to `download_pages` once produced 75 byte-identical files, every one
containing the payload of the last post page visited. Symptom to watch for: identical file
sizes across supposedly different pages.

**2. Truncated data looks perfectly valid.** VK caps things silently, so "we got rows" is
never proof of completeness:

| Source | Cap | Real total lives in |
|---|---|---|
| `audio_playlist` in a post payload | first **3** tracks | the playlist's own page |
| Playlist page before "Показать все" | **5** rows | the expanded page |
| Loose `audio` attachments on a post | **10 attachments** total (so 9 audio + 1 photo) | the community playlist |

`count` in the post payload is trustworthy; `len(audios)` is not. Cache-validity checks
must therefore test for *completeness*, not mere presence — `is_fully_expanded` requires
track rows **and** no expand button, because a 5-row page would otherwise be cached
forever. Same idea as `has_post_payload` for error pages.

Corollary: **"zero rows" is not one condition.** A playlist page renders no rows in four
different situations that need opposite handling, which is why `playlist_page_state`
names them instead of letting each call site infer: `collapsed` (truncated, re-fetch),
`empty` (0 tracks is a real answer, complete), `unavailable` (VK's
`MusicPlaylistPage_Fallback_AccessDenied` — deleted or private), and `loading` (rows still
in flight). Only the first two were recognised originally, so an unavailable playlist sat
through the full 30 s wait and then reported "neither tracks nor an empty marker" — true,
but not the reason. Wait on all three terminal markers at once, or the two that render no
rows always cost the whole timeout.

**3. Prefetch is not universal.** Post pages embed `wall.getById`; playlist pages embed
only `account.getLeftAds` and fetch their tracks by XHR, so playlist tracks are **DOM-only**.
Check what a page actually prefetches before assuming the JSON path exists.

**4. Old VK URL schemes are dead.** `/audios-{gid}?album_id={N}` and `vk.cc` shortlinks
redirect to the community wall. The album survives at `/music/playlist/{owner}_{id}` —
`to_playlist_url` rewrites the former; the latter cannot be rewritten without resolving
each redirect. The `_{access_key}` suffix is **optional** for public community playlists.

**5. `vk.ru` and `vk.com` are interchangeable** and VK redirects between them freely, so
never compare `driver.current_url` against a `vk.com` string. `resolve_playlists_url`
normalises to `vk.com` purely to keep page slugs stable.

**6. The wall is virtualized; the playlists page is not.** VK unmounts wall posts once they
scroll out of view, so a wall snapshot holds only the ~4–8 posts on screen (431 snapshots ×
~4 new ≈ the 1582 known posts) and **every snapshot has to be read**. The playlists page
instead appends, so each of its snapshots is a superset of the last. Getting this backwards
either wastes 100 s per run (full-scanning playlists) or silently loses ~99 % of the posts
(early-stopping the wall). `extract_post_ids_from_scrolls` full-scans;
`extract_playlists_from_scrolls` stops early. Neither is a style choice.

**7. Never harvest post ids with a raw regex.** `data-post-id="(-?\d+_\d+)"` over the HTML
also matches *nested reposts* — a probe over the snapshots turned up `-148345679_20` and
`-151111352_17`, posts owned by other communities, which would then be downloaded as bogus
post pages. The `[data-post-nesting-lvl="0"]` filter in `parse_post_ids` is what makes the
scan correct, and it costs ~0.04 s per snapshot to keep.

**8. The same API method is not always the same list, and one HTTP request is not one call.**
`groups.getMembers` is issued with `filter=friends` / `donut` / `unsure` / `unsure_friends` as
well as plainly, and the filtered variants return *different people* while `unsure` /
`unsure_friends` **report the same `count: 3715` as the real list** — so nothing in the
response distinguishes them. Only the absence of a truthy `filter` in the *request* does, and
because VK batches three of these calls into a single `batch.call`, that check has to be made
**per call inside the request**, not per request. This is why the capture log stores each
response together with its request url and body: without them the decision cannot be
reproduced offline, and 85 non-members ride into a 3715-member export. Same lesson as trap 2 —
a response that looks well-formed is not evidence it is the response you asked for.

Corollary: **check what a batched endpoint actually contains before parsing it.** The first
implementation read `response.items`, which exists on the plain shape but not on
`responses[].body.response`, so every batch entry parsed to zero members without erroring —
and the batch is the only carrier of `offset=0`. Silent zero, not a crash.

**9. One page's API response is not one list.** `catalog.getAudio` returns the collection's
tracks *and* recommendation blocks *and* each preview playlist's own tracks in one payload —
233 audio objects where only 117 were in the collection. A recursive "harvest everything
audio-shaped" pass (the trick `parse_playlist_tracks` uses safely on a playlist page) would
therefore quietly file recommendations under "my music". The fix is not a cleverer harvest but
an **authoritative membership set to intersect with**: the rendered rows. Generalising: harvest
broadly only when you have something independent to filter against.

Related: **shared caches need scoped reads.** `pages/playlists/{slug}/` holds every playlist
any command ever fetched, so `parse_playlists_from_pages` without `keys=` hands an audio
collection all 2000 community playlists as its own albums. The cache is shared on purpose
(playlist keys are globally unique, and re-downloading 2.3 GB is the alternative) — the reader
is what must be selective.

**10. An image URL is not an identity, and a 200 is not an image.** Two lessons that cost a
re-download each, both in `src/images.py`:

- VK's image query strings carry per-request signatures (`sign`, `u`, `c_uniq_tag`) that
  differ between scrapes for the *same* picture, so a filename derived from the URL makes
  every run download everything again. Key on VK's ids (`photo{owner}_{id}`,
  `music_playlist_{owner}_{id}`, `id{user}`); where there is none, hash the URL **path**,
  never the query.
- A dead image URL answers `200 text/html` with an error page. Written under a `.jpg` name
  it is indistinguishable from a real cache hit forever after — same shape as trap 2. Check
  the content-type, and only rename the `.part` file once the bytes are known to be an image.

Related, on sizes: `cs=`/`as=` URLs can be rewritten to a bigger rendition because one `u=`
token covers all of them, but `size=` URLs carry a **per-size `sign=`** and cannot. Raising
`size=` yields a signature error, not a bigger picture.

**11. Two sources of the same listing need two snapshot directories.** `playlists` can
scroll a community's `music/catalog/<token>` page or an owner's
`/audios{owner}?section=playlists`, and both save `MusicPlaylistItem_Cell` snapshots under
the same scope. Pointed at one directory they do not merge — they *mask* each other:
`scroll_loop` skips any directory holding a `scroll_*_final` marker, so the second source
silently scrolls nothing and the parse returns the first source's listing. On uyebark that
is 2000 community playlists returned as a person's 22. The split lives in
`owner_scrolls_dir()`, and `extract_playlists_from_scrolls` takes the directory rather than
deriving it. Generalising: a "skip if already finalized" cache key must include *what* was
being listed, not just where the output goes.

**Probe before any bulk download.** Write a throwaway script that fetches 3–5 URLs, saves
the HTML, and reports what came back (final URL, title, prefetched methods, `data-testid`
census, parsed counts). Every selector in this file was found that way, and each of the
traps above surfaced in a probe or a `--limit 5` pilot rather than three hours in. Run
scripts with `python -u`, or `print()` output is block-buffered and never reaches you.

Two refinements the subscribers work paid for:

- **Make the probe dump raw payloads to a file**, not just print a summary. Printing showed
  that `batch.call` was in play; only the saved JSON showed *how replies pair back to calls*,
  which is what the parser actually needed. Guessing that shape would have cost a full rescrape.
  With the raw sample on disk the parser was fixed and re-verified offline in seconds.
- **A failing probe usually means the probe is wrong.** The first run here reported every check
  broken — no widget, no prefetch, no members. The cause was a flat `time.sleep(8)` against a
  page that needs ~9 s plus hydration, not any VK change. Before concluding "VK changed", have
  the probe print readiness evidence (`readyState`, skeleton count, whether the prefetch blob
  exists, and the group/follower-ish testids actually present) so a slow load is distinguishable
  from a renamed selector.

**Assertions about live data need care too.** A test that "no member from `filter=friends`
appears in the output" fails legitimately: those people *are* members, they are just also your
friends. The correct invariant is that nobody appears who came **only** from a filtered call —
85 such people on uyebark, against 15 genuine overlaps.

## Scraping & I/O mechanics

**Login**: needed for the *page* phases only — the image phase talks to VK's CDN, which is
open, so it runs under `--no-scraping` with no browser at all. Scraping commands prompt for a
manual VK login via `wait_for_manual_login`: the browser opens `https://vk.com/login` and the
user presses ENTER after authenticating.

With `--chrome-profile` the prompt is **skipped** when the profile is already authenticated —
`wait_for_manual_login` gives it `LOGIN_PROBE_SEC` to satisfy `is_logged_in` (`window.vk.id`,
the same oracle `audios` uses to find the collection owner) before falling back to asking. A
fresh profile is never probed, because a throwaway user-data-dir has no cookies to find and
the wait would be pure dead time. This is what makes `--headless` and unattended runs possible
at all; `config_from_args` refuses `--headless` without a profile for the same reason. Where
there is no terminal to prompt on, the `EOFError` becomes a `ConfigError` naming the fix
rather than a traceback out of the browser setup.

`run_with_session_retry` reopens a dead browser at most `MAX_SESSION_RESTARTS` (3) times.
Unbounded, a browser that could not be reopened at all span forever re-prompting for a login;
every phase is resumable, so giving up costs only the page in flight.

**`scroll_loop` (`scrapers/common.py`)**: generic infinite-scroll driver used by all three scroll phases (posts wall, playlists, subscribers).
- On clean completion, renames the last snapshot from `scroll_NNNN.html[.gz]` → `scroll_NNNN_final.html[.gz]`
- On next run, if a `scroll_*_final.*` file already exists in the dir, skips the scroll entirely
- **Never deletes a snapshot.** An interrupted run resumes by numbering past the highest `scroll_NNNN` already there (`next_snapshot_index`), so a Ctrl-C costs the scroll's *time* and none of its record. It used to delete the lot and start at 0000 — 431 snapshots and ~40 minutes of wall scroll, gone on any interruption
- Accepts an optional `stop_fn: Callable[[], bool]` for early termination (used by `scroll_wall` for `--max-posts`, and by `scroll_subscribers` to stop the instant unique members reach `members_count`)
- `force=True` overrides the finalized-marker skip. It *unfinalizes* rather than deletes (`unfinalize_snapshots` renames `scroll_NNNN_final` back to `scroll_NNNN`), so the marker stops claiming the directory is complete while the snapshot itself is kept as data. Passed by `scroll_subscribers` (its record is the capture log), `scroll_audios` (a collection grows, and there is often no completeness oracle) and `scroll_owner_playlists`. Not by `posts` or the playlists catalog: a finished listing there should stay finished

**No intermediate state files**: nothing is passed between phases in memory or through a temp JSON. The snapshots on disk are the record of *what exists*, the cached pages of *what has been fetched*, and every phase re-derives what it needs from one of the two. Interrupted wall-scroll snapshots are resumable — they are kept and the next pass numbers past them (see `scroll_loop` above); interrupted individual-page downloads are resumable via the page-exists check. For `subscribers` the third kind of record is `api/capture.jsonl`, appended one line per recorded response, which makes an interrupted scroll resumable and lets `--no-scraping` reproduce the output with no browser. Images follow the same rule — the file on disk *is* the state, its name is derived from the record's VK id rather than from any list handed between phases, so an interrupted image run resumes by being re-run.

**Recording API responses (`browser.install_api_recorder`)**: injects a `fetch` +
`XMLHttpRequest` wrapper through the same `Page.addScriptToEvaluateOnNewDocument` hook that
patches `navigator.webdriver`, so it runs before VK's scripts and survives SPA navigation.
Anything whose URL *or* request body mentions `getMembers` is pushed to `window.__vkCapture`
as `{url, body, response}`; `drain_api_capture` empties it with `splice(0)`, which is atomic,
so responses landing mid-drain are picked up next call rather than lost or duplicated. The
wrapper swallows its own errors and uses `res.clone()` — an interceptor that throws inside
VK's promise chain, or that consumes the body, breaks the page it is observing. Capture order
is *not* request order (fetch records asynchronously); dedupe by id, never rely on position.

**community_id extraction**: post `data-post-id` attributes have format `wall-NNNNNN_MM`. Regex `wall-(\d+)_` captures the numeric group ID used to build `audios-NNNNNN`.

**Page I/O (`helpers/io.py`):**
- `write_page(path, html, config)` — writes `.html` or `.html.gz` based on `config.gzip_pages`
- `read_page(path)` — checks for `.gz` sibling first, falls back to plain; transparent to callers
- `page_exists(path)` — returns True for either variant
- `list_snapshots(dir, pattern)` — globs both extensions, compressed takes precedence when both exist

**Performance:**
- `page_load_strategy = "none"` — `driver.get()` returns immediately; waiting done via explicit `WebDriverWait`
- `implicit_wait = 0` — `find_elements` returns immediately when no elements found; avoids 10s blocking per call

**Click safety (with `implicit_wait=0`):**
- `_click_show_more_comments`: fingerprints each button by `outerHTML.substring(0,80)`; stops if same button seen twice. Hard cap: 50 clicks.
- `_click_collapsed_threads`: fingerprints each thread by `thread.text[:60]`; once attempted, never clicked again. Hard cap: 100 clicks.

**Comment parsing (`parse_comments`):**
- Finds all `wall_comments_comment_root` elements recursively (not just direct children)
- Determines nesting level from two signals, in order: the nearest ancestor carrying a `--comment-layout-level` CSS variable (`0` = top-level, `1` = reply), then the element's own testid. **The CSS variable no longer appears** — measured over 120 cached pages it occurs zero times against 48 rendered replies — so the testid fallback (`wall_comments_comment_in_thread` ⇒ level 1) is what actually builds the tree now. Without it every reply was emitted as another top-level comment: 167 of 1166 comments on the uyebark cache, present but in the wrong place
- A reply whose parent is not on the page (VK paginated it away) is kept at top level rather than dropped — the branch for that used to fall through and lose the comment
- Handles both VK's flat layout (reply wrappers as siblings) and nested layout
- Deduplicates by comment `id`

**Generators / streaming:**
- `parse_posts_from_pages` is a generator (`Iterator[Post]`) — yields every post as processed
- The `posts` command collects it into a list, because the CSV and the image phase both need
  the whole set. There used to be a hand-rolled streaming JSON writer (writing the braces and
  commas itself, with a `finally` to close the array) to avoid exactly that list — it was
  kept after the list appeared, buying nothing and being the most fragile serialisation code
  in the repo. If posts.json ever needs to stream again, the CSV and images have to stream too.

**Playlists parser**: `parse_playlist_tracks` reads a playlist page's embedded API cache and harvests every audio-shaped object it finds (`artist`/`title`/`owner_id`/`id`/`duration`), so it does not depend on which API method carries the list. The DOM selectors in `parse_playlist_detail_page` are still best-guess — inspect `pages/playlists/` HTML and update `data-testid` values after first scrape.

## Models

```
Post
├── id, author, author_url, date_raw, timestamp
├── text_raw                        # full text, VK markup resolved, \n preserved
├── text                            # review body — service block stripped
├── artist, album, year, label, tags  # parsed from the service block; all optional
├── likes, comments (count), reposts, views   # views is None for pre-2017 posts
├── attachments: list[Attachment]   # photo / audio / playlist / video / link
├── post_url, signer, signer_id, signer_url, comments_fetched
└── comment_list: list[Comment]     # populated by posts command only

Comment                              # tree — VK has max 2 levels
├── id, author, author_url, date_raw, timestamp
├── text, likes, reply_to           # reply_to = addressee's display name
├── attachments: list[Attachment]
└── replies: list[Comment]

Attachment
├── type, url, title, artist, duration, description
├── image_url                       # largest VK offers: photo, video still, link preview,
│                                   #   playlist cover
├── image_path                      # where it was saved, relative to the pages dir
└── count, tracks: list[Track]      # playlist / photo

Track
└── artist, title, duration (seconds), id, date (unix; when added — API-only)

Playlist                             # from the community playlists page
├── id ("{owner_id}_{playlist_id}"), url, title, author
├── image_url, image_path           # cover art (DOM-only, 270x270)
├── update_time                     # unix; "обновлён", the only date a playlist page shows
└── description, count, tracks: list[Track]

Subscriber                           # straight from a groups.getMembers item
├── name ("First Last"), url, id     # id is the dedup key; None only via the DOM fallback
├── domain                           # vanity slug; None → url is /id{id}
├── first_name, last_name
├── image_path                       # saved avatar, relative to the pages dir
└── is_closed, can_access_closed, photo
```

All dataclasses implement `to_dict()`. There is no `from_dict`: nothing in the pipeline ever
reads its own JSON back, and the six hand-written deserialisers that used to exist only called
each other.
`Attachment.to_dict()` / `Track.to_dict()` / `Playlist.to_dict()` omit `None` fields, so
optional keys are simply absent from the JSON. `Playlist` used to emit them as `null` — 4073
of them across the uyebark listing — which was the odd one out rather than a decision.
`Playlist.to_dict()` still always emits `tracks`, empty or not: zero tracks is a real answer
for a playlist (see `playlist_page_state`) and consumers iterate that key.

## Logging

All output uses Python's `logging` module (configured in `src/main.py` from the `-v` / `-q` / `--log-file` flags every subcommand carries; `--log-file` always records DEBUG regardless of the console level). Each module has `log = logging.getLogger(__name__)`. All calls use `%s`-style lazy formatting.

## Output directories

**What the `{slug}` in these paths actually is: `Config.scope_key`**, which resolves in
order `entity_name` → `scope` → `community_slug`.

- `community_slug` is the default, and is also the *thing being scraped* — it builds
  `https://vk.com/{slug}` in three places. Renaming a directory must never change which
  community is fetched, which is why the two are separate fields rather than one.
- `scope` is set internally by `audios` (`audios{owner}`), the one scrape that is not
  community-keyed.
- `entity_name` is `--entity-name`, an explicit override of every output directory. It
  beats both, and it is the **only** thing that also moves `playlists_cache_dir()` —
  `scope` deliberately does not, so an audio collection still shares the community's
  2000-page playlist cache rather than re-downloading several GB.

Both `scope` and `entity_name` are interpolated straight into paths and both can originate
in user input, so `check_dir_name` rejects anything that is not a single path component,
raising `ConfigError`; `src/main.py` turns that into an exit-2 error rather than a traceback.
Set `scope` with `dataclasses.replace`, never by assignment — `__post_init__` is where that
validation runs, and assigning the attribute skips it.

| Path | Contents |
|---|---|
| `data/{slug}/posts.json` | Posts with full nested `comment_list` from `posts` command |
| `data/{slug}/posts.csv` | Flat CSV of posts |
| `data/{slug}/playlists.json` | Playlist records with full tracklists from `playlists` command |
| `data/{slug}/subscribers.json` | Members from `subscribers` command, with `members_count` / `captured` for completeness |
| `data/{slug}/subscribers.csv` | Flat CSV of members |
| `pages/posts/scroll_NNNN[_final].html[.gz]` | Wall scroll snapshots; last renamed to `_final` on completion |
| `pages/posts/wall{owner}_{id}.html[.gz]` | Individual post page HTML, e.g. `wall-109302706_3860.html` |
| `pages/playlists/scrolls/scroll_NNNN[_final].html[.gz]` | Playlists-page scroll snapshots |
| `pages/playlists/music_playlist_{owner}_{id}.html[.gz]` | Playlist pages with expanded tracklists; shared by `playlists` and `posts` |
| `pages/posts/{slug}/images/` | Post photos, video stills, link previews, attached-playlist covers, comment attachments |
| `pages/playlists/{slug}/images/music_playlist_{owner}_{id}.jpg` | Playlist cover art |
| `pages/subscribers/{slug}/images/id{user}.jpg` | Member avatars |
| `pages/audios/audios{owner}/images/` | Cover art of the collection's playlists |
| `data/audios{owner}/audios.json` | Collection tracks + playlists, with `audios_count` / `captured` |
| `data/audios{owner}/audios.csv` | Flat CSV of tracks |
| `pages/audios/audios{owner}/scrolls/scroll_NNNN[_final].html[.gz]` | `?section=all` snapshots — **the membership record** |
| `pages/audios/audios{owner}/playlists_scrolls/…` | `?section=playlists` listing snapshots |
| `pages/audios/audios{owner}/api/capture.jsonl` | Recorded `catalog.*` responses — enrichment only |
| `pages/playlists/{slug}/scrolls_audios{owner}/` | Owner playlists-listing snapshots — kept apart from `scrolls/` (trap 11) |
| `pages/playlists/{slug}/api/capture.jsonl` | `catalog.*` from an owner playlists run — the access-key source |
| `pages/subscribers/{slug}/api/capture.jsonl` | **The record.** Recorded `groups.getMembers` responses, one JSON object per line |
| `pages/subscribers/{slug}/scrolls/scroll_NNNN[_final].html[.gz]` | Members modal scroll snapshots — debugging artefact / DOM fallback only |

## VK DOM selectors (posts/playlists/comments verified 2026-03; subscribers 2026-08-10)

VK uses a React/vkui frontend — use `data-testid` / `data-post-id` attributes, **never** class names (auto-generated hashes).

VK serves the same site from **`vk.com` and `vk.ru`** and redirects between them; a probe that
navigated to `vk.com/uyebark` landed on `vk.ru/uyebark`. Never compare `driver.current_url`
against a hardcoded domain (trap 5).

**Posts** — used only by the DOM fallback and by wall scroll snapshots; `posts.json` comes from the embedded API payload instead (see Key implementation details).

| Field | Selector |
|---|---|
| Post container | `div[data-post-id][data-post-nesting-lvl="0"]` |
| Post ID | `data-post-id` attribute |
| Author | `a[data-testid="post-header-title"]` |
| Signer | `a[data-testid="post-footer-author"]` (optional "От <name>" attribution) |
| Date & post URL | `a[data-testid="post_date_block_preview"]` |
| Text | `showmoretext-in-expanded` → `showmoretext-in` → `post-content-container` |
| Likes / comments / reposts | `post_footer_action_like/comment/share` |
| Audio (track) | `music-track-overlay-badge-title` (text: `"ARTIST — TITLE"`) |
| Audio (playlist) | `musicplaylistoverlaybadge_infobutton` |
| Audio URL | `a[href^="/audio"]` within content |
| Video | `a[data-video]` — `data-video` = VK ID, `aria-label` = title |
| Photo | `a[href^="/photo"]` within content |

**Playlists** (listing page, and an individual playlist page)

| Field | Selector |
|---|---|
| Listing entry | `div[data-testid="music_playlist_item_block"]` |
| Playlist id | `[data-testid="MusicPlaylistItem_Cell"]` → `data-id="{owner_id}_{playlist_id}"` |
| Listing title / author | `MusicPlaylistItem_Title` / `MusicPlaylistItem_AuthorLink` |
| Listing cover | CSS `background-image` on a div inside the cell (270x270) |
| Playlist page title | `[data-testid="MusicPlaylistPage_Title"]` |
| Playlist page cover | `[data-testid="MusicPlaylistPage_Cover"]` → CSS `background-image` (270x270), read by `helpers/text.py:image_src` |
| Track row | `div[data-testid="MusicTrackRow"]` (only 5 render until expanded) |
| Track title / artist / duration | `MusicTrackRow_Title` / `MusicTrackRow_Authors` / `MusicTrackRow_Duration` |
| Track id | nearest ancestor with `data-audio-id="{owner_id}_{audio_id}"` |
| Expand tracklist | `[data-testid="audiolistitems-expandbutton"]` ("Показать все") |
| Empty playlist (0 tracks — legitimate) | `[data-testid="musicplaylisttracks-emptyactionbutton"]` |
| Unavailable playlist | `[data-testid="MusicPlaylistPage_Fallback_AccessDenied"]` — "Плейлист недоступен / Такого плейлиста не существует или он был удалён автором" |

**Subscribers** (all verified live 2026-08-10) — the member data itself never comes from the
DOM; these only get us into the modal and scrolling it.

| Field | Selector |
|---|---|
| Followers widget (opens the modal) | `[data-testid="group-followers"] [role="button"]` — a `role="button"` div, so click it via JS after `scrollIntoView` |
| Modal scroll container | tallest scrollable `.vkuiCustomScrollView__host` (measured 2973 px against a 613 px viewport; the runner-up is a 0×0 decoy, so *tallest* is the discriminator, not *first*) |
| Member cell (DOM fallback only) | `[data-testid^="followers-modal-user-cell-"]` — 99 rendered per page |

Two notes on why these are not load-bearing:

- `_wait_for_capture` gates on the **capture buffer growing**, not on any selector, so VK
  renaming its testids cannot stall the scrape.
- The scroll container is matched by *class name*, which this file otherwise forbids. There is
  no testid on it and no URL for the modal, so there is no better handle; the tallest-scrollable
  heuristic is the mitigation. If the modal ever stops scrolling, check this first.

**Waiting for the community page is not optional.** With `page_load_strategy="none"`,
`driver.get()` returns before anything exists, and VK's React bootstrap runs ~9 s (skeletons
persist even after `readyState=complete`). `scroll_subscribers` waits up to 90 s for **both**
`window.cur.apiPrefetchCache` *and* the followers widget, because they arrive at different
times and it needs both — the blob for `members_count` and the seed, the widget to click.
Waiting for only one reads `page_source` while the document tail is still arriving and yields
a silently empty seed with `members_count: None`. A probe that slept a flat 8 s instead hit
exactly that and reported every downstream check as broken.

**Audio collection** (`/audios{owner}`, verified 2026-08-10)

| Field | Selector |
|---|---|
| Track row | `[data-testid="MusicTrackRow"]` — same component as a playlist page, so `parse_track_rows` is shared |
| Track id | nearest ancestor with `data-audio-id="{owner}_{audio_id}"` — the **track's** owner, not the collection's |
| Playlist cell | `[data-testid="MusicPlaylistItem_Cell"]` → `data-id` — identical to the community listing, so `parse_playlists_page` is reused verbatim |
| Collection total | `AudioCatalog_Header` / `AudioCatalog_BlockHeaderTracks` text (`"UYEBAR 10 000 треков"`) — community pages only |
| Playlists total | `AudioCatalog_BlockHeader` text (`"365 плейлистов"`) |
| Section tabs | `AudioCatalog_Tabs_Tab_general` / `_all` / `_explore` — present only on the music *home*, a quick way to tell you are on the wrong page |

The collection list scrolls the **window**, not a `vkuiCustomScrollView__host`.

**Comments** (parsed from `pages/posts/<slug>.html[.gz]`)

| Field | Selector |
|---|---|
| Comments root | `div[data-testid="wall_comments_layout_root"]` |
| Top-level comment | `div[data-testid="wall_comments_comment_root"]` (has `id="userId_commentId"`) |
| Reply comment | `div[data-testid="wall_comments_comment_in_thread"]` (has `id="userId_commentId"`) |
| Author name | `div[data-testid="comment-owner"]` |
| Author URL | `a[data-testid="comment-avatar"][href]` |
| Date | `a[data-testid="wall_comment_date"]` |
| Text | `showmoretext-in-expanded` → `showmoretext-in` → `comment-text` (read with `get_multiline_text`) |
| Likes | `div[data-testid="comment-like"]` |
| Reply target | `div[data-testid="comment-reply-parent"]` — `aria-label` is the addressee, e.g. `"Ивану"` |
| Attachments root | `div[data-testid="comment-attachments"]` |
| Attached audio | `secondaryattachment` card — `secondaryattachment-title` / `-description` = title / artist |
| Attached photo / video | `comment-attach-photo` / `comment-attach-video` — the `<img src>` inside is the picture, rendered at `cs=108x0` |
| Attached link | `data-testid="link"` |
| Nesting level | CSS var `--comment-layout-level` on nearest styled ancestor (`0` = top, `1` = reply) — **absent in current markup**, so the `wall_comments_comment_in_thread` testid is what decides |
| More comments | `div[data-testid="show_next_comments"]` (click to paginate) |
| Collapsed thread | `div[data-testid="wall_comments_layout_thread"]` (click to expand replies) |
