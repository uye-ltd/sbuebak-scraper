import logging
from argparse import ArgumentParser, Namespace
from typing import ClassVar

from src.cli.common import (
    add_common_args,
    browser_session,
    config_from_args,
    run_with_session_retry,
)
from src.cli.types import CommandName
from src.config import ConfigError
from src.helpers.io import list_pages
from src.images import download_and_stamp, post_image_refs
from src.output import POST_CSV_FIELDS, write_csv, write_json
from src.scrapers.posts import (
    download_playlist_pages,
    download_post_pages,
    extract_post_ids_from_scrolls,
    parse_posts_from_pages,
    scroll_wall,
)

log = logging.getLogger(__name__)


class PostsCommand:
    name: ClassVar[CommandName] = "posts"
    help: ClassVar[str] = "Scrape wall + download post pages + parse comments → data/{slug}/posts.json"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        add_common_args(parser)
        parser.add_argument(
            "--max-posts",
            type=int,
            default=None,
            metavar="N",
            help="Stop after N posts",
        )
        parser.add_argument(
            "--comment-pause",
            type=float,
            default=1.5,
            metavar="SEC",
            help="Pause when expanding comments (default: %(default)s)",
        )

    @staticmethod
    def run(args: Namespace) -> None:
        config = config_from_args(args, max_posts=args.max_posts, comment_pause_sec=args.comment_pause)

        if not args.no_scraping:
            with browser_session(config) as session:
                # Phase 1: scroll wall, saving snapshots
                scroll_wall(session.driver, config)
                # Phase 2: read the post ids back off those snapshots
                post_ids = extract_post_ids_from_scrolls(config)
                if not post_ids:
                    raise ConfigError("No posts collected.")
                # Phases 3-4: download post pages, then the playlists they attach
                run_with_session_retry(
                    session,
                    lambda d: download_post_pages(d, post_ids, config, limit=config.download_limit),
                )
                run_with_session_retry(
                    session,
                    lambda d: download_playlist_pages(d, config, limit=config.download_limit),
                )

        if args.no_parsing:
            return

        # Phase 5: parse the downloaded pages
        if not list_pages(config.individual_pages_dir("posts")):
            raise ConfigError(
                f"No individual pages found in {config.individual_pages_dir('posts')} — "
                "run without --no-scraping first."
            )

        posts = list(parse_posts_from_pages(config))

        # Phase 6: images. Runs before the JSON is written so each attachment can record
        # where its picture landed; needs no browser, so --no-scraping re-runs get it too.
        if not args.no_images:
            download_and_stamp(post_image_refs(posts, config), config, "post images")

        json_path = config.json_path("posts")
        write_json(
            payload={"community_slug": args.community_slug, "posts": [p.to_dict() for p in posts]},
            path=json_path,
        )
        log.info("JSON saved → %s (%d posts)", json_path, len(posts))

        csv_path = config.csv_path("posts")
        write_csv((p.to_csv_row() for p in posts), POST_CSV_FIELDS, csv_path)
        log.info("CSV saved → %s (%d posts)", csv_path, len(posts))

        log.info("Done → %s", config.data_dir)
