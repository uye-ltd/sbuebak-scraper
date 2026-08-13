import logging
from argparse import ArgumentParser, Namespace
from typing import ClassVar

from src.cli.common import add_common_args, browser_session, config_from_args
from src.cli.types import CommandName
from src.config import ConfigError
from src.images import download_and_stamp, subscriber_image_refs
from src.output import SUBSCRIBER_CSV_FIELDS, write_json, write_records_csv
from src.scrapers.subscribers import parse_subscribers_from_capture, scroll_subscribers

log = logging.getLogger(__name__)


class SubscribersCommand:
    name: ClassVar[CommandName] = "subscribers"
    help: ClassVar[str] = "Scrape community members → data/{slug}/subscribers.json"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        add_common_args(parser)

    @staticmethod
    def run(args: Namespace) -> None:
        config = config_from_args(args)

        if not args.no_scraping:
            with browser_session(config) as session:
                # Single scrape phase: scrolling the modal makes VK fetch every page of
                # members, and the interceptor records them to the capture log.
                scroll_subscribers(session.driver, config)

        if args.no_parsing:
            return

        capture_path = config.capture_path("subscribers")
        if not capture_path.exists() and not config.scrolls_dir("subscribers").exists():
            raise ConfigError(f"Nothing collected in {capture_path.parent} — run without --no-scraping first.")

        subscribers, reported_total = parse_subscribers_from_capture(config)
        if not subscribers:
            raise ConfigError(f"No members recovered from {capture_path}.")

        # before the JSON is written, so each member can carry their avatar's location
        if not args.no_images:
            download_and_stamp(subscriber_image_refs(subscribers, config), config, "avatars")

        out = config.json_path("subscribers")
        write_json(
            {
                "community_slug": args.community_slug,
                "members_count": reported_total,
                "captured": len(subscribers),
                "subscribers": [s.to_dict() for s in subscribers],
            },
            out,
        )
        log.info("Done. %d subscribers → %s", len(subscribers), out)

        csv_path = config.csv_path("subscribers")
        write_records_csv(subscribers, SUBSCRIBER_CSV_FIELDS, csv_path)
        log.info("CSV saved → %s (%d subscribers)", csv_path, len(subscribers))

        # Truncated data looks perfectly valid — say so loudly rather than let a short
        # run pass for a complete one.
        if reported_total is not None and len(subscribers) < reported_total:
            log.warning(
                "INCOMPLETE: %d of %d members captured. Re-run to continue the scroll.",
                len(subscribers),
                reported_total,
            )
