"""Sunrise and sunset (NOAA / Almanac algorithm), accurate to a few minutes. Used when Open-Meteo daily data is absent."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

ZENITH = 90.833


def _event(d: date, lat: float, lon: float, rising: bool, tz_h: float) -> datetime | None:
    n = d.timetuple().tm_yday
    lng_hour = lon / 15.0
    t = n + ((6 - lng_hour) / 24.0 if rising else (18 - lng_hour) / 24.0)
    m = 0.9856 * t - 3.289
    rad = math.radians
    l_ = (m + 1.916 * math.sin(rad(m)) + 0.020 * math.sin(rad(2 * m)) + 282.634) % 360
    ra = math.degrees(math.atan(0.91764 * math.tan(rad(l_)))) % 360
    ra += math.floor(l_ / 90) * 90 - math.floor(ra / 90) * 90
    ra /= 15.0
    sin_dec = 0.39782 * math.sin(rad(l_))
    cos_dec = math.cos(math.asin(sin_dec))
    cos_h = (math.cos(rad(ZENITH)) - sin_dec * math.sin(rad(lat))) / (cos_dec * math.cos(rad(lat)))
    if cos_h > 1 or cos_h < -1:
        return None
    h = (360 - math.degrees(math.acos(cos_h))) if rising else math.degrees(math.acos(cos_h))
    h /= 15.0
    t_local = h + ra - 0.06571 * t - 6.622
    ut = (t_local - lng_hour) % 24
    local_h = (ut + tz_h) % 24
    return datetime(d.year, d.month, d.day) + timedelta(hours=local_h)


def sunrise_sunset(d: date, lat: float, lon: float, tz_h: float = 5.5):
    return _event(d, lat, lon, True, tz_h), _event(d, lat, lon, False, tz_h)
