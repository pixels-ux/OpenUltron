"""MET Norway weather fallback ported from Mark-LVIII.

Used only when Ultron's existing Open-Meteo call fails. Places come from
OpenStreetMap Nominatim (cached for the process), forecasts from api.met.no.
Data from MET Norway (CC BY 4.0); place from OpenStreetMap contributors (ODbL).
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any

IDENT = "Ultron-assistant"
_PROJECT_PAGE = "https://github.com/FatihMakes/Mark-LVIII"
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOCK = threading.Lock()
_GEO_LAST = [0.0]
_GEO_GAP = 1.1

_WMO = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "depositing rime fog", 51: "light drizzle", 53: "drizzle",
    55: "dense drizzle", 61: "slight rain", 63: "rain", 65: "heavy rain",
    71: "slight snow", 73: "snow", 75: "heavy snow", 80: "rain showers",
    81: "rain showers", 82: "violent rain showers", 95: "thunderstorm",
}


def _fetch(url: str, timeout: int = 12) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"{IDENT} (+{_PROJECT_PAGE})", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _geocode(place: str) -> dict[str, Any] | None:
    with _LOCK:
        stamp, cached = _CACHE.get("geo:" + place.lower(), (0.0, {}))
        if cached and time.time() - stamp < 86400 * 30:
            return cached
        wait = _GEO_GAP - (time.monotonic() - _GEO_LAST[0])
        if wait > 0:
            time.sleep(wait)
        _GEO_LAST[0] = time.monotonic()
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": place, "format": "jsonv2", "limit": 1}
    )
    try:
        rows = _fetch(url)
    except Exception:
        return None
    if not isinstance(rows, list) or not rows:
        return None
    row = rows[0]
    out = {
        "name": row.get("name") or place,
        "latitude": round(float(row["lat"]), 4),
        "longitude": round(float(row["lon"]), 4),
        "display": row.get("display_name") or place,
    }
    with _LOCK:
        _CACHE["geo:" + place.lower()] = (time.time(), out)
    return out


def fetch_weather(location: str) -> dict[str, Any]:
    """Same shape as Ultron's get_weather, or {'error': ...} on failure."""
    place = _geocode(str(location or "").strip())
    if place is None:
        return {"error": f"Place not found: {location}"}
    key = f"wx:{place['latitude']},{place['longitude']}"
    with _LOCK:
        stamp, cached = _CACHE.get(key, (0.0, {}))
        if cached and time.time() - stamp < 1200:
            return cached
    url = (
        "https://api.met.no/weatherapi/locationforecast/2.0/compact"
        f"?lat={place['latitude']}&lon={place['longitude']}"
    )
    doc = _fetch(url)
    timeseries = (doc.get("properties") or {}).get("timeseries") or []
    if not timeseries:
        return {"error": "MET Norway returned no forecast"}
    first = timeseries[0]
    details = ((first.get("data") or {}).get("instant") or {}).get("details") or {}
    next1 = (((first.get("data") or {}).get("next_1_hours") or {}).get("summary") or {})
    symbol = str(next1.get("symbol_code") or "")
    sky = _symbol_sky(symbol)
    today = _day_summary(timeseries, 0)
    tomorrow = _day_summary(timeseries, 1)
    out = {
        "place": place.get("display") or place.get("name"),
        "now": {
            "temp_c": details.get("air_temperature"),
            "feels_like_c": details.get("air_temperature"),
            "humidity_pct": details.get("relative_humidity"),
            "wind_kmh": round(float(details.get("wind_speed") or 0) * 3.6, 1),
            "sky": sky,
        },
        "today": today,
        "tomorrow": tomorrow,
        "source": "MET Norway (CC BY 4.0); place from OpenStreetMap contributors (ODbL)",
    }
    with _LOCK:
        _CACHE[key] = (time.time(), out)
    return out


def _symbol_sky(symbol: str) -> str:
    s = symbol.lower()
    if "thunder" in s:
        return "thunderstorm"
    if "snow" in s or "sleet" in s:
        return "snow"
    if "rain" in s or "shower" in s or "drizzle" in s:
        return "rain"
    if "fog" in s:
        return "fog"
    if "cloud" in s or "overcast" in s:
        return "cloudy"
    if "clear" in s or "fair" in s:
        return "clear sky"
    return "unknown"


def _day_summary(series: list[dict[str, Any]], offset: int) -> dict[str, Any]:
    from datetime import timezone

    now = datetime.now(timezone.utc)
    day = now.date().toordinal() + offset
    temps, skies, rain = [], [], []
    for row in series:
        when = str(row.get("time") or "")
        try:
            dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.date().toordinal() != day:
            continue
        details = ((row.get("data") or {}).get("instant") or {}).get("details") or {}
        if details.get("air_temperature") is not None:
            temps.append(float(details["air_temperature"]))
        summary = (((row.get("data") or {}).get("next_6_hours") or {}).get("summary") or {})
        if summary.get("symbol_code"):
            skies.append(_symbol_sky(str(summary["symbol_code"])))
        details6 = ((row.get("data") or {}).get("next_6_hours") or {}).get("details") or {}
        if details6.get("probability_of_precipitation") is not None:
            rain.append(float(details6["probability_of_precipitation"]))
    return {
        "max_c": max(temps) if temps else None,
        "min_c": min(temps) if temps else None,
        "rain_chance_pct": max(rain) if rain else None,
        "sky": max(set(skies), key=skies.count) if skies else "unknown",
    }
