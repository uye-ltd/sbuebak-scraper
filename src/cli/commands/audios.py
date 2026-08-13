import logging
from argparse import ArgumentParser, Namespace
from dataclasses import replace
from typing import ClassVar

from selenium import webdriver

from src.cli.common import (
    add_common_args,
    add_owner_args,
    browser_session,
    config_from_args,
    owner_from_args,
)
from src.cli.types import CommandName
from src.config import Config, ConfigError
from src.js import read_js
from src.output import TRACK_CSV_FIELDS, write_json, write_records_csv
from src.parsers.audios import collection_url, owner_from_url
from src.scrapers.audios import (
    AUDIO_RECORDER_PATTERNS,
    parse_audios_from_pages,
    scroll_audios,
)

log = logging.getLogger(__name__)


def _scoped(config: Config, *, owner: str) -> Config:
    """A copy of *config* whose output directories are the owner's ``audios{owner}``.

    Built with ``replace`` rather than assigned onto the existing Config: ``scope`` lands
    straight in a filesystem path and can originate in ``--owner-id``, so it has to go
    through ``__post_init__``'s ``check_dir_name``. Assigning the attribute skipped that,
    which is why this used to re-validate by hand.
    """
    return replace(config, scope=f"audios{owner}")


def _owner_from_page(driver: webdriver.Chrome) -> str | None:
    """The logged-in user's own id, for a bare ``scraper audios``.

    Two cheap oracles that agree in practice: ``window.vk.id``, and the left-menu
    ``/audios{id}`` link.
    """
    if owner := driver.execute_script("return (window.vk && window.vk.id) || null;"):
        return str(owner)
    return owner_from_url(driver.execute_script(read_js("audios_link_href")) or "")


class AudiosCommand:
    name: ClassVar[CommandName] = "audios"
    help: ClassVar[str] = "Scrape an audio collection → data/audios{owner}/audios.json"

    @staticmethod
    def add_args(parser: ArgumentParser) -> None:
        add_common_args(parser)
        add_owner_args(parser)

    @staticmethod
    def run(args: Namespace) -> None:
        config = config_from_args(args, recorder_patterns=AUDIO_RECORDER_PATTERNS)
        owner = owner_from_args(args)

        if not args.no_scraping:
            with browser_session(config) as session:
                owner = owner or _owner_from_page(session.driver)
                if not owner:
                    raise ConfigError("Could not determine the collection owner — pass --owner-id.")
                config = _scoped(config, owner=owner)
                log.info("Scraping collection of owner %s → %s", owner, config.data_dir)

                scroll_audios(session.driver, config, owner)

        if args.no_parsing:
            return

        if not owner:
            raise ConfigError("--no-scraping needs an owner: pass --owner-id or --audios-url.")

        config = _scoped(config, owner=owner)

        if not config.scrolls_dir("audios").exists():
            raise ConfigError(f"Nothing collected in {config.scrolls_dir('audios')} — run without --no-scraping first.")

        tracks, total = parse_audios_from_pages(config)
        if not tracks:
            raise ConfigError("No tracks recovered.")

        out = config.json_path("audios")
        write_json(
            payload={
                "owner_id": owner,
                "url": collection_url(owner),
                "audios_count": total,
                "captured": len(tracks),
                "audios": [t.to_dict() for t in tracks],
            },
            path=out,
        )
        log.info("Done. %d tracks → %s", len(tracks), out)

        csv_path = config.csv_path("audios")
        write_records_csv(records=tracks, fields=TRACK_CSV_FIELDS, path=csv_path)
        log.info("CSV saved → %s (%d tracks)", csv_path, len(tracks))

        if total is not None and len(tracks) < total:
            log.warning(
                "INCOMPLETE: %d of %d tracks captured. Re-run to continue the scroll.",
                len(tracks),
                total,
            )
