"""Parse VK's Russian date strings into Unix timestamps."""

import re
from datetime import datetime, timedelta, timezone

# VK renders dates in Moscow time regardless of the viewer's locale.
MOSCOW_TZ = timezone(timedelta(hours=3))

_MONTHS = {
    "янв": 1,
    "фев": 2,
    "мар": 3,
    "апр": 4,
    "май": 5,
    "июн": 6,
    "июл": 7,
    "авг": 8,
    "сен": 9,
    "окт": 10,
    "ноя": 11,
    "дек": 12,
}

_MONTH_NAMES = {n: name for name, n in _MONTHS.items()}

_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")
_RELATIVE_RE = re.compile(r"(\d+)\s+(минут|час|часа|часов)\s+назад")


def parse_vk_date(raw: str) -> int | None:
    """Convert a VK date string to a Unix timestamp, or None if unparseable.

    Handles:
      "сегодня в HH:MM"
      "вчера в HH:MM"
      "D MON в HH:MM"          (current year)
      "D MON YYYY в HH:MM"
      "N минут назад"
      "N час/часа/часов назад"
    """
    if not raw:
        return None
    raw = raw.strip().lower()
    now = datetime.now()

    # "N минут/час назад"
    if m := _RELATIVE_RE.search(raw):
        n = int(m.group(1))
        unit = m.group(2)
        delta = timedelta(minutes=n) if unit == "минут" else timedelta(hours=n)
        return int((now - delta).timestamp())

    # extract time component
    time_match = _TIME_RE.search(raw)
    hour = int(time_match.group(1)) if time_match else 0
    minute = int(time_match.group(2)) if time_match else 0

    if raw.startswith("сегодня"):
        dt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return int(dt.timestamp())

    if raw.startswith("вчера"):
        dt = (now - timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return int(dt.timestamp())

    # "D MON [YYYY] в HH:MM"
    parts = raw.split()
    if len(parts) >= 2:
        try:
            day = int(parts[0])
            month = _MONTHS.get(parts[1][:3])
            if month:
                year = now.year
                # look for 4-digit year in parts
                for p in parts[2:]:
                    if re.fullmatch(r"\d{4}", p):
                        year = int(p)
                        break
                dt = datetime(year, month, day, hour, minute)
                return int(dt.timestamp())
        except (ValueError, IndexError):
            pass

    return None


def parse_vk_datetime(raw: str | None) -> int | None:
    """Convert a ``<time datetime="DD/MM/YYYY, HH:MM:SS">`` attribute to a Unix timestamp.

    The ``datetime`` attribute on a rendered VK date is machine-readable and day-first, so it
    needs no month-name table and no "today"/"yesterday" guessing — unlike the *text* of the
    same element. The playlist header's "обновлён 17 апреля 2017 4:28" carries both, and this
    is the half that is unambiguous.

    The string is Moscow time like every other VK date, verified against the API's
    ``update_time`` on 714 playlists: the rendered value is that timestamp + 3 h, to the
    second.
    """
    if not raw:
        return None
    try:
        parsed = datetime.strptime(raw.strip(), "%d/%m/%Y, %H:%M:%S")
    except ValueError:
        return None

    return int(parsed.replace(tzinfo=MOSCOW_TZ).timestamp())


def format_vk_date(timestamp: int | None) -> str:
    """Render a unix timestamp the way VK labels a post: "25 ноя 2016"."""
    if timestamp is None:
        return ""
    dt = datetime.fromtimestamp(timestamp, MOSCOW_TZ)
    return f"{dt.day} {_MONTH_NAMES[dt.month]} {dt.year}"
