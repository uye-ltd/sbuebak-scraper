"""VK's Russian date labels → unix timestamps.

Only the DOM path needs these — the API payload carries an exact ``date`` — but that path is
the fallback for every page VK served without a prefetch blob, so the labels still have to
parse.
"""

from datetime import datetime, timedelta

import pytest
from src.helpers.dates import format_vk_date, parse_vk_date, parse_vk_datetime


def at(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp)


class TestParseVkDate:
    def test_absolute_date_with_a_year(self):
        parsed = at(parse_vk_date("25 ноя 2016 в 14:30"))

        assert (parsed.year, parsed.month, parsed.day) == (2016, 11, 25)
        assert (parsed.hour, parsed.minute) == (14, 30)

    @pytest.mark.parametrize(
        ("month_name", "month"),
        [
            ("янв", 1),
            ("фев", 2),
            ("мар", 3),
            ("апр", 4),
            ("май", 5),
            ("июн", 6),
            ("июл", 7),
            ("авг", 8),
            ("сен", 9),
            ("окт", 10),
            ("ноя", 11),
            ("дек", 12),
        ],
    )
    def test_every_month_abbreviation(self, month_name, month):
        assert at(parse_vk_date(f"3 {month_name} 2020 в 00:00")).month == month

    def test_a_full_month_name_still_matches_on_its_stem(self):
        assert at(parse_vk_date("3 января 2020 в 00:00")).month == 1

    def test_a_date_without_a_year_means_this_year(self):
        assert at(parse_vk_date("3 мар в 10:00")).year == datetime.now().year

    def test_today(self):
        parsed = at(parse_vk_date("сегодня в 09:05"))

        assert parsed.date() == datetime.now().date()
        assert (parsed.hour, parsed.minute) == (9, 5)

    def test_yesterday(self):
        parsed = at(parse_vk_date("вчера в 23:59"))

        assert parsed.date() == (datetime.now() - timedelta(days=1)).date()
        assert (parsed.hour, parsed.minute) == (23, 59)

    def test_minutes_ago(self):
        delta = datetime.now() - at(parse_vk_date("15 минут назад"))

        assert timedelta(minutes=14) < delta < timedelta(minutes=16)

    @pytest.mark.parametrize("label", ["2 часа назад", "5 часов назад", "1 час назад"])
    def test_hours_ago(self, label):
        hours = int(label.split()[0])
        delta = datetime.now() - at(parse_vk_date(label))

        assert timedelta(hours=hours) - timedelta(minutes=1) < delta

    @pytest.mark.parametrize("raw", ["", "не дата", "просто текст"])
    def test_unparseable_input_is_none(self, raw):
        assert parse_vk_date(raw) is None

    def test_an_impossible_date_is_none_not_a_crash(self):
        assert parse_vk_date("31 фев 2020 в 10:00") is None


class TestParseVkDatetime:
    """``<time datetime="DD/MM/YYYY, HH:MM:SS">`` — the attribute, not the Russian text."""

    def test_parses_a_day_first_attribute_in_moscow_time(self):
        # the same value the API reports as update_time for that playlist
        assert parse_vk_datetime("17/04/2017, 04:28:31") == 1492392511

    def test_three_hours_ahead_of_utc(self):
        # 03:00 Moscow is 00:00 UTC — the epoch of New Year 2020
        assert parse_vk_datetime("01/01/2020, 03:00:00") == 1577836800

    @pytest.mark.parametrize("raw", ["", None, "вчера", "17.04.2017 04:28", "17/04/2017"])
    def test_unparseable_input_is_none(self, raw):
        assert parse_vk_datetime(raw) is None

    def test_an_impossible_date_is_none_not_a_crash(self):
        assert parse_vk_datetime("31/02/2020, 10:00:00") is None


class TestFormatVkDate:
    def test_renders_the_way_vk_labels_a_post(self):
        # 1480075200 = 25 Nov 2016 15:20 Moscow
        assert format_vk_date(1480075200) == "25 ноя 2016"

    def test_none_is_empty(self):
        assert format_vk_date(None) == ""

    def test_round_trips_through_parse(self):
        assert format_vk_date(parse_vk_date("25 ноя 2016 в 14:30")) == "25 ноя 2016"
