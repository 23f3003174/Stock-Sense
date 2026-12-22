from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.clock import today_ist
from app.seed import is_demo_shop

import httpx


def _location_key(lat: float, lng: float) -> str:
    return f"{lat:.2f},{lng:.2f}"


HISTORY_DAYS = 92  # past weather too, so the model can learn how weather moves this shop's sales
_REFETCH_HOURS = 6


def _open_meteo_url(lat: float, lng: float) -> str:
    return (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lng}"
        "&daily=temperature_2m_min,temperature_2m_max,precipitation_sum,relative_humidity_2m_mean"
        f"&forecast_days=7&past_days={HISTORY_DAYS}&timezone=Asia/Kolkata"
    )


def _store_daily(conn: sqlite3.Connection, loc_key: str, data: dict[str, Any]) -> int:
    """Save the days that have complete readings. Missing readings are skipped, not invented."""
    daily = data.get("daily", {})
    columns = [
        daily.get(k, [])
        for k in ("time", "temperature_2m_min", "temperature_2m_max", "precipitation_sum", "relative_humidity_2m_mean")
    ]
    today = today_ist().isoformat()
    stored = 0
    for d_str, tmin, tmax, rain, hum in zip(*columns):
        if tmin is None or tmax is None or rain is None or hum is None:
            continue
        conn.execute(
            """
            INSERT INTO weather_daily (location_key, date, temp_min, temp_max, rain_mm, humidity, aqi, is_forecast)
            VALUES (?, ?, ?, ?, ?, ?, 90, ?)
            ON CONFLICT(location_key, date) DO UPDATE SET
                temp_min = excluded.temp_min,
                temp_max = excluded.temp_max,
                rain_mm = excluded.rain_mm,
                humidity = excluded.humidity,
                is_forecast = excluded.is_forecast
            """,
            (loc_key, d_str, float(tmin), float(tmax), float(rain), float(hum), int(d_str >= today)),
        )
        stored += 1
    return stored


async def refresh_weather_from_open_meteo(
    conn: sqlite3.Connection,
    lat: float,
    lng: float,
) -> dict[str, Any]:
    """Fetch forecast + recent history from Open-Meteo (free, no API key). Keeps stored rows if offline."""
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(_open_meteo_url(lat, lng))
            resp.raise_for_status()
            return {"source": "open-meteo", "days_updated": _store_daily(conn, _location_key(lat, lng), resp.json())}
    except (httpx.HTTPError, ValueError):
        return {"source": "offline-cache", "days_updated": 0}


def ensure_recent_weather(conn: sqlite3.Connection, shop_id: int) -> None:
    """Fetch weather for the shop's area if it hasn't been tried in the last few hours, so the
    owner never has to press "refresh". Turn off with STOCKSENSE_LIVE_WEATHER=0."""
    if os.environ.get("STOCKSENSE_LIVE_WEATHER", "1") == "0":
        return
    shop = conn.execute("SELECT lat, lng FROM shops WHERE id = ?", (shop_id,)).fetchone()
    if not shop:
        return
    lat, lng = float(shop["lat"]), float(shop["lng"])
    # 0,0 = the owner didn't share a location. The demo shop keeps its sample weather.
    if (lat == 0 and lng == 0) or is_demo_shop(conn, shop_id):
        return
    key = _location_key(lat, lng)
    row = conn.execute("SELECT attempted_at FROM weather_fetches WHERE location_key = ?", (key,)).fetchone()
    now = datetime.now(timezone.utc)
    if row and now - datetime.fromisoformat(row["attempted_at"]) < timedelta(hours=_REFETCH_HOURS):
        return
    data = None
    try:
        resp = httpx.get(_open_meteo_url(lat, lng), timeout=4.0)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        pass  # offline or blocked by the host: keep using stored weather, try again later
    conn.execute(
        "INSERT INTO weather_fetches (location_key, attempted_at) VALUES (?, ?) "
        "ON CONFLICT(location_key) DO UPDATE SET attempted_at = excluded.attempted_at",
        (key, now.isoformat()),
    )
    if data:
        _store_daily(conn, key, data)
    conn.commit()  # don't hold the database while the model is being fitted


def get_weather_and_tips(
    conn: sqlite3.Connection,
    shop_id: int,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or today_ist()
    shop = conn.execute("SELECT id, type, lat, lng, address FROM shops WHERE id = ?", (shop_id,)).fetchone()
    if not shop:
        raise ValueError(f"Shop {shop_id} not found")

    loc_key = _location_key(float(shop["lat"]), float(shop["lng"]))
    end_day = (ref + timedelta(days=6)).isoformat()

    forecast_rows = conn.execute(
        """
        SELECT date, temp_min, temp_max, rain_mm, humidity, aqi
        FROM weather_daily
        WHERE location_key = ? AND date >= ? AND date <= ?
        ORDER BY date ASC
        """,
        (loc_key, ref.isoformat(), end_day),
    ).fetchall()

    # No fallback to other locations' rows: another city's weather would trigger wrong tips.
    # With no cached forecast for this shop, return no days/tips and ask for a refresh.
    days = [dict(r) for r in forecast_rows]
    max_rain = max((d["rain_mm"] for d in days), default=0.0)
    max_hum = max((d["humidity"] for d in days), default=50.0)
    max_temp = max((d["temp_max"] for d in days), default=28.0)
    min_temp = min((d["temp_max"] for d in days), default=28.0)
    temp_drop = round(days[0]["temp_max"] - min_temp, 1) if days else 0.0
    max_aqi = max((d["aqi"] for d in days), default=80)

    rules = conn.execute(
        "SELECT condition, threshold, product_categories, message FROM weather_rules WHERE shop_type = ?",
        (shop["type"],),
    ).fetchall()

    triggered_tips: list[dict[str, Any]] = []
    boosted_categories: set[str] = set()

    for rule in rules:
        cond = rule["condition"]
        thresh = float(rule["threshold"])
        cats = json.loads(rule["product_categories"])
        matched = False
        if cond == "rain_or_humidity" and (max_rain >= 5.0 or max_hum >= thresh):
            matched = True
        elif cond == "temp_drop" and temp_drop >= thresh:
            matched = True
        elif cond == "heatwave" and max_temp >= thresh:
            matched = True
        elif cond == "poor_aqi" and max_aqi >= thresh:
            matched = True

        if matched:
            triggered_tips.append(
                {
                    "condition": cond,
                    "message": rule["message"],
                    "categories": cats,
                }
            )
            boosted_categories.update(cats)

    return {
        "location": shop["address"],
        "days": days,
        "summary": {
            "max_rain_mm": max_rain,
            "max_humidity": max_hum,
            "temp_drop_c": temp_drop,
            "max_temp_c": max_temp,
        },
        "has_forecast": bool(days),
        "triggered_tips": triggered_tips,
        "categories": sorted(boosted_categories),
        "disclaimer": "Suggestions cover stock levels only, never medical treatment advice.",
    }
