from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def club_tz(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def club_now(tz_name: str) -> datetime:
    return datetime.now(club_tz(tz_name))


def club_today(tz_name: str) -> date:
    return club_now(tz_name).date()


def parse_hhmm(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def combine_local(day: date, hhmm: str, tz_name: str) -> datetime:
    local = datetime.combine(day, parse_hhmm(hhmm), tzinfo=club_tz(tz_name))
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def to_club(dt: datetime, tz_name: str) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(club_tz(tz_name))


def week_bounds(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)
