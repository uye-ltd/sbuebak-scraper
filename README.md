# sbuebak-scraper

Scrapes wall posts (text, audio, photos, links), full comment trees, playlists, subscribers, and personal/community audio collections from VK public communities (default: [uyebark](https://vk.com/uyebark)). Exports to JSON and CSV, and downloads the images alongside.

## Requirements

- Python ≥ 3.13
- [uv](https://docs.astral.sh/uv/)
- Google Chrome (Selenium manages the driver automatically)

## Setup

```bash
git clone <repo>
cd sbuebak-scraper
uv sync
```

## Usage

```
uv run scraper <command> [flags]
```

Recommended order for a full scrape:

```bash
uv run scraper posts        # wall scroll + post pages + the playlists they attach
uv run scraper playlists    # the community's own playlists, with full tracklists
uv run scraper posts --no-scraping   # re-parse, now matching posts to playlists
```

`playlists` before the final `posts` parse matters: pre-2017 posts attach their album as
loose audio tracks and hit VK's 10-attachment limit, so their complete tracklist can only
come from the community playlist listing. `subscribers` is independent of the others.

Every command shares these flags:

| Flag | Description |
|---|---|
| `--no-scraping` | Skip browser; parse from existing `pages/` snapshots only |
| `--no-parsing` | Download HTML to `pages/` only; skip writing output JSON/CSV |
| `--gzip` | Save page snapshots as `.html.gz` (reads both formats automatically) |
| `--no-images` | Skip downloading pictures (see [Images](#images)) |
| `--image-workers N` | Parallel image downloads, default `8` |
| `--entity-name NAME` | Name the output directories (see [Naming the output directories](#naming-the-output-directories)) |
| `--chrome-profile DIR` | Reuse a Chrome profile; if it is already logged in to VK, the manual login prompt is skipped |
| `--headless` | Run Chrome invisibly. Requires `--chrome-profile` — there is no way to log in by hand to a window you cannot see |
| `--window-size WxH` | Browser window size, default `1440x900` |
| `-v` / `-q` | Log at DEBUG (per-page detail) / warnings only |
| `--log-file FILE` | Also write the full DEBUG log to FILE, whatever the console shows |

All phases are **resumable** — stop with Ctrl-C and re-run; pages already downloaded
are skipped, and an interrupted scroll carries on from the snapshots it had already
written instead of starting again from the top. A page is only treated as cached if it
holds *usable* content (a post payload, or a fully expanded tracklist), so pages saved
during a captcha or before the content rendered are re-fetched rather than kept forever.

Nothing is kept in memory between phases and there are no temp files: the scroll snapshots
under `pages/*/scrolls/` are the record of *what exists*, the individual pages of *what has
been fetched*, and each phase re-derives its work list from those. **Don't delete the scroll
snapshots** — without them no later run can discover an item whose page was never
downloaded.

Every scraping command opens Chrome and waits for you to log in to VK manually, then
press **Enter** — unless `--chrome-profile` points at a profile that is already logged in,
in which case the session is detected and the prompt is skipped (which is what makes an
unattended run possible). Rough timings for a ~1500-post community: `posts` 5–7 h,
`playlists` 3–4 h, re-parse ~3 min.

> **Tip:** before any long run, try it with `--limit 5` and check what landed in `pages/`.
> Several VK behaviours (silent truncation, pages that render after the save) produce
> files that look valid but aren't.

---

### Naming the output directories

By default the directory name is derived from what is being scraped: the community slug
(`data/uyebark/`, `pages/posts/uyebark/`) for `posts` / `playlists` / `subscribers`, and
`audios{owner}` (`data/audios79176324/`) for `audios`. `--entity-name` replaces that name
without changing what gets scraped:

```bash
uv run scraper posts --community-slug uyebark --entity-name uyebar_2026
uv run scraper audios --owner-id 79176324 --entity-name igor_music
uv run scraper status --entity-name igor_music        # inspect it later
```

Everything for the run moves together — `data/{NAME}/`, `pages/{command}/{NAME}/`, the
scroll snapshots, the capture log, and the images. Pass it to every command in a scrape,
including the `--no-scraping` re-parse, or the second command will look in the default
location and find nothing.

Three things worth knowing:

- It must be a plain directory name. A `/` or `..` is rejected, since the value is
  interpolated straight into a path.
- It also moves the **playlist page cache**, which is otherwise shared across commands and
  keyed on the community slug. That is intentional — asking for one directory and finding
  the playlist pages somewhere else would be worse — but a new name means those pages are
  re-downloaded, which is 2000+ pages and several GB for `uyebark`. Reuse an existing
  name to reuse its cache.
- The `community_slug` recorded inside the JSON output is still the real slug; the flag
  renames directories, not data.

---

### Images

Every command downloads the pictures its records point at, **on by default**; pass
`--no-images` to skip them. Images land in `pages/{command}/{slug}/images/` and each record
gains an `image_path` naming the file, relative to `pages/`.

| Command | What it saves |
|---|---|
| `posts` | Post photos, video stills, link-preview images, attached-playlist covers, and the photos/videos attached to comments |
| `playlists` | Playlist cover art — for a community catalog or an owner's collection alike |
| `subscribers` | Member avatars |
| `audios` | Nothing. Tracks carry no artwork here; the covers belong to `playlists` |

Sizes are the largest VK will serve. For most sources that is whatever the API payload's
`sizes` array tops out at (post photos measured at 1500×1500, video stills at 1280×720);
for member avatars and comment attachments VK hands over a thumbnail URL that also lists
its bigger renditions, and those are requested instead — 240×240 → 720×720 for an avatar,
108×192 → 540×960 for a comment photo. Playlist covers are DOM-only and capped at 270×270,
because their URL is signed per size.

This phase needs no browser and no login: VK's image CDN serves these URLs to anyone, so
`--no-scraping` re-runs download images just as well as a fresh scrape. Files already on
disk are skipped, an interrupted run resumes by being re-run, and nothing is written unless
the response really was an image — VK answers a dead image URL with an HTML error page,
which under a `.jpg` name would look cached forever.

Budget the disk: on `uyebark` this is roughly 400 MB for the ~1900 post images and
~800 MB for 3715 avatars at full size.

---

### posts

Scrolls the wall, downloads every post page with its comment threads expanded, then
downloads the playlists those posts attach. Writes `data/{slug}/posts.json` and `.csv`.

Post fields are read from the VK API response **embedded in each saved page**, not from
the rendered HTML — which is why text keeps its line breaks, links are full length,
hashtags aren't split at `-`, timestamps are exact, and view counts are real. Comments are
not in that payload (VK loads them by XHR), so they are parsed from the DOM.

```bash
uv run scraper posts
uv run scraper posts --no-scraping   # parse from existing pages/posts/ only
uv run scraper posts --no-parsing    # download post pages only
uv run scraper posts --limit 5       # pilot: fetch only 5 uncached pages
uv run scraper posts --gzip
```

| Flag | Default | Description |
|---|---|---|
| `--comment-pause SEC` | `1.5` | Wait when expanding comment threads |
| `--max-posts N` | no limit | Stop the wall scroll after N posts |
| `--limit N` | — | Fetch at most N *uncached* pages per phase (a pilot run) |
| `--data-dir DIR` | `data/` | — |
| `--pages-dir DIR` | `pages/` | — |
| `--gzip` | — | Save newly downloaded pages as `.html.gz` |
| `--no-scraping` | — | Parse from cached `pages/posts/` only |
| `--no-parsing` | — | Download post pages only, skip writing `posts.json` |
| `--no-images` | — | Skip post, comment and cover images |
| `--entity-name NAME` | community slug | Name the output directories |

The parse logs an enrichment summary — how many playlists were matched by id, how many by
title, and how many attachments are still empty — plus a warning naming any page that held
no post payload (a saved error page), which the next run will re-fetch.

---

### playlists

Scrolls a playlists listing, then downloads each playlist's own page and reads its full
tracklist. Writes `data/{slug}/playlists.json`. Playlists only — the tracks of an audio
collection are the [`audios`](#audios) command's job.

**Two sources.** Point it at any user's or community's audios link, or at a community's
playlists catalog:

```bash
uv run scraper playlists --audios-url https://vk.ru/audios79176324    # a person's playlists
uv run scraper playlists --audios-url https://vk.ru/audios-109302706  # a community's
uv run scraper playlists --owner-id -109302706                        # same thing

uv run scraper playlists                                              # the catalog source
uv run scraper playlists --playlists-url https://vk.com/music/catalog/<token>

uv run scraper playlists --no-scraping   # parse from existing pages/playlists/ only
uv run scraper playlists --no-parsing    # download pages only
```

An owner flag wins when both are given. Without one, the command uses the community's
playlists catalog, which sits behind an opaque per-community URL that cannot be derived
from the slug — `uyebark` has a built-in default, any other community needs
`--playlists-url` (open the community → Музыка → Плейлисты and copy the address).

The two sources are not interchangeable, so `playlists.json` records which one produced it
in `source` (`catalog` / `audios_section`) and `owner_id`. On `uyebark` the catalog lists
2000 playlists; see the caveat under `audios` about how far the `?section=playlists`
listing actually scrolls.

> **Both sources write to `data/{slug}/playlists.json`,** so scraping two owners in a row
> overwrites the first. Give each run its own `--entity-name` to keep them apart. Their
> scroll snapshots are kept separate automatically (`scrolls/` vs
> `scrolls_audios{owner}/`), so the listings themselves never mix.

Running this also improves `posts.json`: `posts` matches each attached playlist against
these records, by playlist id where the post has one, and by `artist - album` title for
pre-2017 posts whose album was attached as loose audio tracks and truncated at VK's
10-attachment limit.

| Flag | Default | Description |
|---|---|---|
| `--audios-url URL` | — | Owner's collection URL; the owner is parsed out of it |
| `--owner-id ID` | — | Owner id; negative for a community |
| `--playlists-url URL` | built-in for `uyebark` | Community catalog URL, used when no owner is given |
| `--data-dir DIR` | `data/` | — |
| `--pages-dir DIR` | `pages/` | — |
| `--limit N` | — | Fetch at most N *uncached* playlist pages |
| `--gzip` | — | Save pages as `.html.gz` |
| `--no-scraping` | — | Parse from existing `pages/playlists/` only |
| `--no-parsing` | — | Download pages only, skip writing `playlists.json` |
| `--no-images` | — | Skip playlist cover art |
| `--entity-name NAME` | community slug | Name the output directories |

---

### subscribers

Opens the community's followers modal and scrolls it, recording VK's own `groups.getMembers`
API responses as the page fetches them. Writes `data/{slug}/subscribers.json` + `.csv`.

Members are taken from the API payload, not the rendered DOM — the same principle as posts.
The scrape therefore costs a few MB and minutes rather than downloading a profile page per
member, and every record carries the user's numeric id.

VK returns 100 members per API page, so a 3715-member community is ~38 fetches and takes
roughly 10 minutes; the scrolling, not the API, is the bottleneck. The scrape stops as soon
as the number of unique members reaches the count VK reports, and re-running resumes rather
than starting over.

```bash
uv run scraper subscribers
uv run scraper subscribers --no-scraping   # re-parse pages/subscribers/{slug}/api/capture.jsonl
uv run scraper subscribers --no-parsing    # scrape only
uv run scraper subscribers --scroll-pause 2   # go faster
```

Everything the run recorded is kept in `pages/subscribers/{slug}/api/capture.jsonl`, so the
output can be regenerated with `--no-scraping` without touching VK again. Access tokens are
stripped from that log before it is written.

Output: `{ name, url, id, domain, first_name, last_name, is_closed, can_access_closed, photo,
image_path }` objects, alongside `members_count` (what VK reports) and `captured` (what we got) so an
incomplete run is visible in the file itself. A short run also logs an `INCOMPLETE` warning;
re-running continues where it left off.

| Flag | Default | Description |
|---|---|---|
| `--data-dir DIR` | `data/` | — |
| `--pages-dir DIR` | `pages/` | — |
| `--gzip` | — | Save scroll snapshots as `.html.gz` (the capture log is always plain) |
| `--scroll-pause SEC` | `4.0` | Seconds between scrolls |
| `--max-unchanged N` | `6` | Stop after N scrolls with no new members |
| `--no-scraping` | — | Parse from the existing capture log only |
| `--no-parsing` | — | Scrape only, skip writing `subscribers.json` |
| `--no-images` | — | Skip member avatars (~800 MB for 3715 members) |
| `--entity-name NAME` | community slug | Name the output directories |

> This output is personal data about real people (names, ids, profile links, avatars).
> `data/*/subscribers.*` and `pages/subscribers/` are gitignored so it is not committed by
> accident — keep it that way.

---

### audios

Scrapes the **track list** of an audio collection — `https://vk.com/audios{owner_id}`.
Defaults to the logged-in user; `--owner-id` takes any owner, including a negative id for a
community's music. That collection's *playlists* come from the
[`playlists`](#playlists) command, given the same link.

Output is owner-scoped: `data/audios{owner}/audios.json` + `.csv`.

```bash
uv run scraper audios                          # your own collection
uv run scraper audios --owner-id -109302706    # a community's music
uv run scraper audios --audios-url https://vk.ru/audios79176324
uv run scraper audios --no-scraping --owner-id 79176324   # re-parse from disk

# the other half of the same collection:
uv run scraper playlists --audios-url https://vk.ru/audios79176324
```

Each track carries `artist`, `title`, `duration`, `id` and the `date` it was added. Tracks come
from the rendered list (which is complete — it appends rather than virtualizes) and are
enriched from VK's own API responses recorded during the scroll.

A user's own collection reports no total, so the scrape runs until the list stops growing;
community pages do report one, and it lands in `audios_count` next to `captured`.

> **Known gap in the playlists section.** For owner `79176324` the `?section=playlists`
> listing reports 365 playlists but stops rendering at 22 no matter how far it is scrolled,
> and only 10 reach the API capture. `playlists` now says so with an `INCOMPLETE` warning
> instead of quietly reporting 22, but the underlying pagination is unsolved — use the
> `--playlists-url` catalog source for a community where you need everything.

| Flag | Default | Description |
|---|---|---|
| `--owner-id ID` | logged-in user | Collection owner; negative for a community |
| `--audios-url URL` | — | Collection URL; the owner is parsed out of it |
| `--scroll-pause SEC` | `4.0` | Seconds between scrolls |
| `--no-scraping` | — | Re-parse from existing pages (needs `--owner-id`) |
| `--no-parsing` | — | Scrape only |
| `--no-images` | — | Accepted but does nothing here: a track carries no artwork in this pipeline, and the covers moved out with the playlists |
| `--entity-name NAME` | `audios{owner}` | Name the output directories |

> Also personal data if you scrape someone else's collection — `data/audios*/` is gitignored.

---

### compress / uncompress

Bulk-compress or decompress all page snapshots under `pages/`.

```bash
uv run scraper compress     # .html  → .html.gz  (deletes originals)
uv run scraper uncompress   # .html.gz → .html   (deletes originals)

uv run scraper compress --no-delete   # convert, but keep the .html too
```

Both recurse into all subdirectories and skip files whose counterpart already exists.
Every reader handles either format transparently, so compressing is safe at any time —
and so is keeping both copies with `--no-delete`, since the compressed one wins.

| Flag | Default | Description |
|---|---|---|
| `--pages-dir DIR` | `pages/` | Root directory to process |
| `--no-delete` | — | Keep the source files instead of deleting them after converting |

---

### status

Prints what has been scraped so far for a community slug — page counts per directory,
downloaded image counts, and which output files exist.

```bash
uv run scraper status
uv run scraper status --community-slug other_page
uv run scraper status --owner-id 79176324            # an audio collection
uv run scraper status --deep                         # also: how much was discovered
```

One row per pipeline — `posts`, `playlists`, `subscribers`, `audios`. The record count comes
from each file's own key, so an `audios.json` left over from before the audios/playlists split
reports its tracks rather than the stale `playlists` array beside them.

`--owner-id` (or `--audios-url`) selects the `audios{owner}` layout an audio collection
writes to; without it those rows are empty even when the collection has been scraped.

`--deep` adds a **discovered** column: how many items the discovery phase knows about,
against how many pages have actually been fetched. That is the only way to tell a finished
scrape from an interrupted one — 1582 discovered against 1075 downloaded pages looks exactly
like a complete run in every other column. It re-reads every snapshot (~20 s for a
431-snapshot wall), which is why it is not the default.

| Flag | Default | Description |
|---|---|---|
| `--owner-id ID` / `--audios-url URL` | — | Report the `audios{owner}` scope |
| `--deep` | — | Add the discovered-vs-downloaded column (slow) |
| `--community-slug SLUG` | `uyebark` | Which community's output to report |
| `--entity-name NAME` | — | Report a run that used `--entity-name` |

---

## Output

| Path | Contents |
|---|---|
| `data/{slug}/posts.json` | Posts with release metadata, attachments and nested `comment_list` |
| `data/{slug}/posts.csv` | Flat CSV of posts |
| `data/{slug}/playlists.json` | Playlist records with full tracklists |
| `data/{slug}/subscribers.json` | Community members, with `members_count` / `captured` |
| `data/{slug}/subscribers.csv` | Flat CSV of members |
| `pages/posts/{slug}/scrolls/scroll_NNNN.html[.gz]` | Wall snapshot per scroll step |
| `pages/posts/{slug}/wall-<id>.html[.gz]` | Post page with comments expanded |
| `pages/posts/{slug}/images/` | Post photos, video stills, link previews, comment attachments |
| `pages/playlists/{slug}/scrolls/scroll_NNNN.html[.gz]` | Catalog playlists-page snapshot per scroll step |
| `pages/playlists/{slug}/scrolls_audios{owner}/scroll_NNNN.html[.gz]` | Owner playlists-listing snapshot; kept apart so the two sources never mix |
| `pages/playlists/{slug}/api/capture.jsonl` | `catalog.*` responses from an owner run — the source of playlist access keys |
| `pages/playlists/{slug}/music_playlist_{owner}_{id}.html[.gz]` | Playlist page with expanded tracklist |
| `pages/playlists/{slug}/images/music_playlist_{owner}_{id}.jpg` | Playlist cover art |
| `pages/subscribers/{slug}/images/id{user}.jpg` | Member avatars |
| `data/audios{owner}/audios.json` | Collection tracks (playlists live in `playlists.json`) |
| `data/audios{owner}/audios.csv` | Flat CSV of tracks |
| `pages/audios/audios{owner}/scrolls/scroll_NNNN.html[.gz]` | Collection snapshots (the track record) |
| `pages/audios/audios{owner}/api/capture.jsonl` | Recorded `catalog.*` responses (enrichment) |
| `pages/subscribers/{slug}/api/capture.jsonl` | Recorded `groups.getMembers` responses — the authoritative record |
| `pages/subscribers/{slug}/scrolls/scroll_NNNN.html[.gz]` | Members snapshot per scroll step (debugging / DOM fallback) |

### posts.json structure

Post fields come from the VK API response embedded in each saved post page, so text
keeps its line breaks, links are full-length, and playlists carry their track lists.

```json
{
  "community_slug": "uyebark",
  "posts": [
    {
      "id": "-109302706_10",
      "author": "UYEBAR",
      "author_url": "https://vk.com/uyebark",
      "date_raw": "13 дек 2015",
      "timestamp": 1449966451,
      "text_raw": "Специально для Вити, любимая Лена\n\nО Лене Платонас…\n\nполный альбом:\nhttps://vk.com/audios-109302706?album_id=67755819\n\nΛένα Πλάτωνος\nΓκάλοπ, 1985\n(Lyra)\n#avant-garde #synthpop",
      "text": "Специально для Вити, любимая Лена\n\nО Лене Платонас…",
      "artist": "Λένα Πλάτωνος",
      "album": "Γκάλοπ",
      "year": 1985,
      "label": "Lyra",
      "tags": ["avant-garde", "synthpop", "folk", "spoken_word", "reissue"],
      "likes": 22,
      "comments": 1,
      "reposts": 1,
      "views": null,
      "attachments": [
        {
          "type": "playlist",
          "url": "https://vk.com/audios-109302706?album_id=67755819",
          "title": "Γκάλοπ",
          "artist": "Λένα Πλάτωνος",
          "count": 9,
          "tracks": [
            {"artist": "Λένα Πλάτωνος", "title": "Μια Άσκηση Φυσικής Άλυτη",
             "duration": 236, "id": "2000443192_421746777"}
          ]
        },
        {"type": "photo", "url": "https://vk.com/photo-109302706_392211610",
         "image_url": "https://sun9-1.userapi.com/…jpg",
         "image_path": "posts/uyebark/images/photo-109302706_392211610.jpg"}
      ],
      "post_url": "https://vk.com/wall-109302706_10",
      "signer": "Игорь Лашков",
      "signer_id": 79176324,
      "signer_url": "https://vk.com/krutoi_official",
      "comments_fetched": true,
      "comment_list": [...]
    }
  ]
}
```

`text_raw` is the whole post; `text` drops the trailing service block that
`artist` / `album` / `year` / `label` / `tags` were parsed from. All release fields are
optional — announcement posts have no such block. `views` is `null` for pre-2017 posts,
which VK reports no view count for.

### playlists.json structure

```json
{
  "community_slug": "uyebark",
  "owner_id": null,
  "source": "catalog",
  "playlists": [
    {
      "id": "-109302706_85333749",
      "url": "https://vk.com/music/playlist/-109302706_85333749",
      "title": "Amateur Hour - Framtiden Tillhör Inte Oss",
      "author": "UYEBAR",
      "count": 13,
      "update_time": 1492392511,
      "image_url": "https://sun1-22.vkuserphoto.ru/impg/…jpg?size=270x270&…",
      "image_path": "playlists/uyebark/images/music_playlist_-109302706_85333749.jpg",
      "tracks": [
        {"artist": "Amateur Hour", "title": "I'm Yours",
         "duration": 212, "id": "-109302706_456253968"}
      ]
    }
  ]
}
```

`update_time` is the date VK renders in the playlist header as "Плейлист · обновлён 17
апреля 2017 4:28", as a Unix timestamp (Moscow time +3, exact to the second). It is the
**edit** date — VK renders no creation date on a playlist page, and the page prefetches no
playlist object, so `create_time` cannot be recovered here. The key is absent when the page
carries no such date: an album in a personal collection renders "Альбом · Рок · 2015" in its
place, and a page VK served wrong has no header at all.

### Comment fields (nested tree, max 2 levels)

A reply appears inside its parent's `replies`, never as another top-level comment. (It used
to: VK stopped emitting the CSS variable the nesting was read from, so every reply came back
flat. Measured on this cache, 167 of 1166 comments were affected — the same comments, in the
wrong place.) A reply whose parent VK paginated off the page stays at top level, with
`reply_to` naming the person it answers.

```json
{
  "id": "19705996_1017",
  "author": "Иван Шишкин",
  "author_url": "https://vk.com/id19705996",
  "date_raw": "27 ноя 2016",
  "timestamp": 1480194000,
  "text": "Игорь, классика бро!!!",
  "likes": 0,
  "reply_to": "Игорю",
  "attachments": [
    {"type": "audio", "title": "Church Of Nonsense [Alchemy]", "artist": "Daniele Papini"}
  ],
  "replies": [...]
}
```

## Resuming interrupted runs

Just re-run the same command — every phase resumes.

- **Ctrl-C** stops the run. It does *not* fall through to parsing what was collected so far
  (it used to, silently); `--no-scraping` is how you ask for that, on purpose.
- **Scrolling** — on clean completion the last snapshot is renamed `scroll_NNNN_final`, and
  a later run seeing that marker skips the scroll entirely. If it was interrupted (no
  marker), the snapshots already written are **kept** and the new pass numbers past them —
  it still scrolls from the top of the page, but nothing that was collected is thrown away.
  (`subscribers` and `audios` re-scroll even past the marker: the first because its record is
  the capture log, the second because a collection grows.)
- **Page downloads** — anything already cached *and usable* is skipped. Pages saved during
  a captcha (no post payload) or before the content rendered (a collapsed tracklist) do
  **not** count as cached and are re-fetched.
- **Parsing only** — add `--no-scraping` to any command to rebuild the JSON from whatever
  is already in `pages/`, with no browser at all.

## Troubleshooting

**Empty or truncated output.** VK truncates silently and the partial result looks valid.
Post payloads carry only the first 3 tracks of a playlist; a playlist page shows 5 rows
until expanded; a pre-2017 post can attach at most 10 items. Trust the `count` field, not
the number of entries. If a whole run looks wrong, compare file sizes in `pages/` —
identical sizes across different URLs mean pages were saved before they loaded.

**Captchas.** There is no automatic detection — a `check_for_captcha` helper existed but was
never wired into any command, so a captcha simply means the pages saved during it hold no
usable content. That is caught on the *next* run rather than during this one: a cached post
page counts as downloaded only if it carries a post payload, and a cached playlist page only
if its tracklist is complete, so re-running re-fetches exactly the pages the captcha spoiled.
If you notice one mid-run, Ctrl-C, solve it in the browser, and start the command again.

**Changed selectors.** VK's frontend is React with hashed class names; everything here
keys off `data-testid` attributes, listed in `CLAUDE.md`. If a parser suddenly returns
nothing, dump one page and re-check those attributes before changing any logic.

## Development

```bash
uv run ruff check src/ tests/           # lint
uv run ruff format src/ tests/          # format
uv run pytest                           # tests (pure functions; no browser, no network)
```

The entry point is `src/main.py` (`scraper = "src.main:main"`); it lives inside the package
because the wheel ships `src/` only.

This README is the reference for *running* the scraper. `CLAUDE.md` covers the internals and
is the place for anything a reader of the code would need: data flow per command, the
embedded-API approach, the full `data-testid` selector tables, and a "Traps" section covering
the VK behaviours that
have already broken scrapes here.
