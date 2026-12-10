"""Time zones and times for Exchange ActiveSync (MS-ASDTYPE, MS-ASCAL TimeZone).

ActiveSync carries a time zone as a base64 TIME_ZONE_INFORMATION (172 bytes: Bias, StandardName, StandardDate, StandardBias,
DaylightName, DaylightDate, DaylightBias). This module builds it from a zoneinfo zone (e.g. Europe/Berlin) and turns a blob of a
device back into a tzinfo – needed for all-day events, which are midnight *in the zone of the device*.
"""
from __future__ import annotations

import base64
import calendar
import datetime as dt
import struct
from typing import Optional, Tuple

UTC = dt.timezone.utc


# ---------------------------------------------------------------- times
def eas_compact(t: dt.datetime) -> str:
    """Calendar form: 20261201T180000Z."""
    return t.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def eas_long(t: dt.datetime) -> str:
    """Mail / contacts form: 2026-12-01T18:00:00.000Z."""
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_time(s: str) -> Optional[dt.datetime]:
    """Both forms (and a few variants) → aware UTC datetime."""
    s = str(s or "").strip()
    if not s:
        return None
    for f in ("%Y%m%dT%H%M%SZ", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y%m%dT%H%M%S", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, f).replace(tzinfo=UTC)
        except ValueError:
            continue
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except ValueError:
        return None


# ---------------------------------------------------------------- TIME_ZONE_INFORMATION
def _systime(month: int = 0, dow: int = 0, week: int = 0, hour: int = 0, minute: int = 0) -> bytes:
    return struct.pack("<8H", 0, month, dow, week, hour, minute, 0, 0)


def _name(s: str) -> bytes:
    return s.encode("utf-16-le")[:62].ljust(64, b"\0")


def _rule(t_utc: dt.datetime, before: dt.timedelta) -> bytes:
    """Transition instant → SYSTEMTIME rule 'n-th weekday of month at local hour' (week 5 = last)."""
    loc = (t_utc + before).replace(tzinfo=None)
    days = calendar.monthrange(loc.year, loc.month)[1]
    week = 5 if loc.day + 7 > days else (loc.day - 1) // 7 + 1
    return _systime(loc.month, (loc.weekday() + 1) % 7, week, loc.hour, loc.minute)


def _transitions(zone, year: int):
    """The DST start and end of a year (UTC instants), or None for zones without DST."""
    t = dt.datetime(year, 1, 1, tzinfo=UTC)
    last = t.astimezone(zone).utcoffset()
    found = []
    while t.year == year:
        n = t + dt.timedelta(hours=1)
        off = n.astimezone(zone).utcoffset()
        if off != last:
            found.append((n, last, off))
            last = off
        t = n
    return found if len(found) == 2 else None


def blob(zone_name: str = "Europe/Berlin", year: Optional[int] = None) -> str:
    """Base64 TIME_ZONE_INFORMATION of a zone (UTC if unknown)."""
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(zone_name)
    except Exception:  # noqa: BLE001
        return base64.b64encode(bytes(172)).decode()
    year = year or dt.datetime.now().year
    tr = _transitions(zone, year)
    if not tr:
        off = dt.datetime(year, 1, 15, tzinfo=UTC).astimezone(zone).utcoffset()
        bias = -int(off.total_seconds() // 60)
        raw = struct.pack("<i", bias) + _name(zone_name) + _systime() + struct.pack("<i", 0) + _name(zone_name) + _systime() + struct.pack("<i", 0)
        return base64.b64encode(raw).decode()
    (t1, o1a, o1b), (t2, o2a, o2b) = tr
    # northern: t1 = DST start (offset grows); southern: t1 = DST end
    if o1b > o1a:
        dst_start, std_off, dst_off, dst_end = t1, o1a, o1b, t2
    else:
        dst_end, dst_off, std_off, dst_start = t1, o1a, o1b, t2
    bias = -int(std_off.total_seconds() // 60)
    dbias = -int((dst_off - std_off).total_seconds() // 60)
    raw = (struct.pack("<i", bias) + _name(zone_name) + _rule(dst_end, dst_off) + struct.pack("<i", 0)
           + _name(zone_name + " DST") + _rule(dst_start, std_off) + struct.pack("<i", dbias))
    return base64.b64encode(raw).decode()


def _nth(year: int, st: Tuple[int, ...]) -> Optional[dt.datetime]:
    _, month, dow, week, hour, minute = st[:6]
    if not month:
        return None
    days = calendar.monthrange(year, month)[1]
    first = dt.date(year, month, 1)
    shift = (dow - (first.weekday() + 1) % 7) % 7
    day = 1 + shift + (max(1, min(week, 5)) - 1) * 7
    while day > days:
        day -= 7
    return dt.datetime(year, month, day, hour % 24, minute % 60)


class BlobTZ(dt.tzinfo):
    """tzinfo from a device's TIME_ZONE_INFORMATION."""

    def __init__(self, b64: str):
        raw = base64.b64decode(b64 or "") if b64 else b""
        raw = raw.ljust(172, b"\0")[:172]
        self.bias = struct.unpack_from("<i", raw, 0)[0]
        self._std = struct.unpack_from("<8H", raw, 68)
        self.std_bias = struct.unpack_from("<i", raw, 84)[0]
        self._dst = struct.unpack_from("<8H", raw, 152)
        self.dst_bias = struct.unpack_from("<i", raw, 168)[0]

    def _is_dst(self, local: dt.datetime) -> bool:
        if not self._std[1] or not self._dst[1]:
            return False
        a, b = _nth(local.year, self._dst), _nth(local.year, self._std)
        naive = local.replace(tzinfo=None)
        if a is None or b is None:
            return False
        return a <= naive < b if a < b else not (b <= naive < a)

    def utcoffset(self, d):
        if d is None:
            return dt.timedelta(minutes=-self.bias)
        extra = self.dst_bias if self._is_dst(d) else self.std_bias
        return dt.timedelta(minutes=-(self.bias + extra))

    def dst(self, d):
        return dt.timedelta(minutes=-self.dst_bias) if d is not None and self._is_dst(d) else dt.timedelta(0)

    def tzname(self, d):
        return "EAS"

    def local_date(self, t_utc: dt.datetime) -> dt.date:
        """The local day of an instant (all-day events: midnight local, sent as UTC – rounded to the nearest day)."""
        guess = (t_utc + dt.timedelta(minutes=-self.bias)).replace(tzinfo=None)
        off = self.utcoffset(guess)
        return (t_utc.astimezone(UTC).replace(tzinfo=None) + off + dt.timedelta(hours=12)).date()


def local_midnight(day: dt.date, zone_name: str) -> dt.datetime:
    try:
        from zoneinfo import ZoneInfo
        z = ZoneInfo(zone_name)
    except Exception:  # noqa: BLE001
        z = UTC
    return dt.datetime.combine(day, dt.time(), tzinfo=z).astimezone(UTC)
