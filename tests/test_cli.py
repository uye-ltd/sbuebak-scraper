"""CLI plumbing: flag parsing, owner resolution, and the browser-restart loop.

The restart loop is the one with teeth. It used to retry forever, so a browser that could
not be reopened at all — Chrome gone, the window closed by hand — span silently, prompting
for a login nobody was there to give.
"""

import logging

import pytest
from selenium.common.exceptions import InvalidSessionIdException
from src.cli.cli import build_parser, logging_level
from src.cli.common import (
    MAX_SESSION_RESTARTS,
    config_from_args,
    owner_from_args,
    run_with_session_retry,
    window_size,
)
from src.config import ConfigError


class FakeSession:
    """A BrowserSession stand-in: counts restarts, hands out a dummy driver."""

    def __init__(self) -> None:
        self.driver = object()
        self.restarts = 0

    def restart(self) -> None:
        self.restarts += 1


def args_for(*argv: str):
    return build_parser().parse_args(list(argv))


class TestRunWithSessionRetry:
    def test_returns_once_the_phase_succeeds(self):
        session = FakeSession()

        run_with_session_retry(session, lambda _driver: None)

        assert session.restarts == 0

    def test_restarts_and_retries_a_dead_session(self):
        session, calls = FakeSession(), {"n": 0}

        def phase(_driver):
            calls["n"] += 1
            if calls["n"] < 3:
                raise InvalidSessionIdException("session deleted")

        run_with_session_retry(session, phase)

        assert (calls["n"], session.restarts) == (3, 2)

    def test_gives_up_instead_of_looping_forever(self):
        session = FakeSession()

        def always_dead(_driver):
            raise InvalidSessionIdException("session deleted")

        with pytest.raises(InvalidSessionIdException):
            run_with_session_retry(session, always_dead, max_restarts=2)

        assert session.restarts == 2

    def test_the_default_bound_is_finite(self):
        assert 0 < MAX_SESSION_RESTARTS < 100


class TestWindowSize:
    @pytest.mark.parametrize("value,expected", [("1440x900", (1440, 900)), ("800X600", (800, 600))])
    def test_parses_wxh(self, value, expected):
        assert window_size(value) == expected

    @pytest.mark.parametrize("value", ["1440", "1440x", "axb", "", "1440*900"])
    def test_rejects_anything_else(self, value):
        with pytest.raises(Exception):  # argparse.ArgumentTypeError
            window_size(value)


class TestOwnerFromArgs:
    def test_prefers_the_audios_url(self):
        args = args_for("audios", "--audios-url", "https://vk.com/audios79176324")

        assert owner_from_args(args) == "79176324"

    def test_falls_back_to_owner_id(self):
        assert owner_from_args(args_for("audios", "--owner-id", "-109302706")) == "-109302706"

    def test_none_when_no_owner_is_named(self):
        assert owner_from_args(args_for("audios")) is None

    def test_a_community_url_keeps_its_sign(self):
        args = args_for("playlists", "--audios-url", "https://vk.com/audios-109302706")

        assert owner_from_args(args) == "-109302706"


class TestConfigFromArgs:
    def test_headless_without_a_profile_is_refused(self):
        # Nobody can log in to an invisible browser, and every page phase needs a login.
        with pytest.raises(ConfigError):
            config_from_args(args_for("posts", "--headless"))

    def test_headless_with_a_profile_is_allowed(self, tmp_path):
        config = config_from_args(args_for("posts", "--headless", "--chrome-profile", str(tmp_path)))

        assert config.headless is True
        assert config.chrome_profile == tmp_path

    def test_window_size_reaches_the_config(self):
        assert config_from_args(args_for("posts", "--window-size", "800x600")).window_size == (
            800,
            600,
        )


class TestLoggingFlags:
    def test_default_is_info(self):
        assert logging_level(args_for("posts")) == logging.INFO

    def test_verbose_is_debug(self):
        assert logging_level(args_for("posts", "-v")) == logging.DEBUG

    def test_quiet_wins_over_verbose(self):
        assert logging_level(args_for("posts", "-v", "-q")) == logging.WARNING

    def test_every_subcommand_takes_them(self):
        for command in ("posts", "playlists", "subscribers", "audios", "status", "compress"):
            assert logging_level(args_for(command, "-q")) == logging.WARNING

    def test_log_file_is_a_path(self, tmp_path):
        assert args_for("posts", "--log-file", str(tmp_path / "run.log")).log_file.name == "run.log"
