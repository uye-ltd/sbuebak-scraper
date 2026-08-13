import logging
from argparse import ArgumentParser, Namespace
from typing import ClassVar

from src.cli.common import (
    add_common_args,
    add_owner_args,
    browser_session,
    config_from_args,
    owner_from_args,
    run_with_session_retry,
)
from src.cli.types import CommandName
from src.config import ConfigError
from src.helpers.io import list_pages
from src.images import download_and_stamp, playlist_image_refs
from src.output import write_json
from src.parsers.apicapture import read_capture
from src.parsers.audios import access_keys
from src.scrapers.audios import AUDIO_RECORDER_PATTERNS
from src.scrapers.playlists import (
    download_playlists,
    extract_playlists_from_scrolls,
    owner_scrolls_dir,
    parse_playlists_from_pages,
    scrape_playlists,
    scroll_owner_playlists,
)

log = logging.getLogger(__name__)


class PlaylistsCommand:
    name: ClassVar[CommandName] = "playlists"
    help: ClassVar[str] = "Scrape playlists of a community or an audios link → data/{slug}/playlists.json"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        add_common_args(parser)
        add_owner_args(parser)
        parser.add_argument(
            "--playlists-url",
            default=None,
            metavar="URL",
            help=(
                "Community playlists page URL (https://vk.com/music/catalog/...). "
                "Used when no --owner-id/--audios-url is given; there is a built-in "
                "default for some communities."
            ),
        )

    @staticmethod
    def run(args: Namespace) -> None:
        owner = owner_from_args(args)
        config = config_from_args(
            args,
            playlists_url=args.playlists_url,
            # The owner listing is a music page: its pages arrive through catalog.* calls,
            # which also carry the access_keys private playlists need. The recorder is
            # installed once per driver, so this has to be decided before create_driver.
            recorder_patterns=AUDIO_RECORDER_PATTERNS if owner else None,
        )

        if not args.no_scraping and not owner and not config.resolve_playlists_url():
            raise ConfigError(
                f"Nothing to scrape for {config.community_slug!r}. Pass --audios-url "
                "https://vk.com/audios<owner> (or --owner-id) for a person's or community's "
                "playlists, or --playlists-url with a https://vk.com/music/catalog/... address."
            )

        if not args.no_scraping:
            with browser_session(config) as session:
                # Phase 1: scroll the listing — an owner's audios page, else the catalog
                if owner:
                    playlists = scroll_owner_playlists(session.driver, config, owner)
                else:
                    playlists = scrape_playlists(session.driver, config)
                if not playlists:
                    raise ConfigError("No playlists found.")

                # Phase 2: download each playlist page. A personal collection holds private
                # and followed playlists whose pages will not open without the access_key
                # recorded during the scroll.
                keys = [p.id for p in playlists]
                owner_access_keys = access_keys(list(read_capture(config.capture_path("playlists")))) if owner else None
                run_with_session_retry(
                    session,
                    lambda d: download_playlists(
                        d,
                        keys,
                        config,
                        limit=config.download_limit,
                        access_keys=owner_access_keys,
                    ),
                )

        if args.no_parsing:
            return

        # Phase 3: parse the downloaded pages
        if not list_pages(config.playlists_cache_dir()):
            raise ConfigError(
                f"No playlist pages found in {config.playlists_cache_dir()} — run without --no-scraping first."
            )

        listed_playlists = extract_playlists_from_scrolls(config, owner_scrolls_dir(config, owner) if owner else None)
        # The playlist page cache is shared with every other command, so an owner run must
        # restrict the parse to its own keys or it reports the whole catalogue — 2000
        # community playlists — as this owner's.
        records = parse_playlists_from_pages(config, listed_playlists, keys=set(listed_playlists) if owner else None)

        # before the JSON is written, so each record can carry its cover's location
        if not args.no_images:
            download_and_stamp(playlist_image_refs(records, config), config, "playlist covers")

        out = config.json_path("playlists")
        write_json(
            payload={
                "community_slug": args.community_slug,
                "owner_id": owner,
                "source": "audios_section" if owner else "catalog",
                "playlists": [r.to_dict() for r in records],
            },
            path=out,
        )

        log.info(
            "Saved %d playlists (%d with tracks) of %d listed → %s",
            len(records),
            sum(1 for r in records if r.tracks),
            len(listed_playlists),
            out,
        )
