from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from typing import Any

import httpx


def _location_key(lat: float, lng: float) -> str:
    return f"{lat:.2f},{lng:.2f}"


async def refresh_weather_from_open_meteo(
    conn: sqlite3.Connection,
    lat: float,
    lng: float,
) -> dict[str, Any]:
    """Fetch 7-day forecast from Open-Meteo (free, no API key). Falls back to cached rows offline."""
    loc_key = _location_key(lat, lng)
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lng}"
        "&daily=temperature_2m_min,temperature_2m_max,precipitation_sum,relative_humidity_2m_mean"
        "&forecast_days=7&timezone=Asia/Kolkata"
    )
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            daily = data.get("daily", {})
            dates = daily.get("time", [])
            tmins = daily.get("temperature_2m_min", [])
            tmaxs = daily.get("temperature_2m_max", [])
            rains = daily.get("precipitation_sum", [])
            hums = daily.get("relative_humidity_2m_mean", [])
            for i, d_str in enumerate(dates):
                conn.execute(
                    """
                    INSERT INTO weather_daily (location_key, date, temp_min, temp_max, rain_mm, humidity, aqi, is_forecast)
                    VALUES (?, ?, ?, ?, ?, ?, 90, 1)
                    ON CONFLICT(location_key, date) DO UPDATE SET
                        temp_min = excluded.temp_min,
                        temp_max = excluded.temp_max,
                        rain_mm = excluded.rain_mm,
                        humidity = excluded.humidity
                    """,
                    (
                        loc_key,
                        d_str,
                        float(tmins[i]) if i < len(tmins) else 15.0,
                        float(tmaxs[i]) if i < len(tmaxs) else 28.0,
                        float(rains[i]) if i < len(rains) else 0.0,
                        float(hums[i]) if i < len(hums) and hums[i] is not None else 60.0,
                    ),
                )
            conn.commit()
            return {"source": "open-meteo", "days_updated": len(dates)}
    except Exception:
        return {"source": "offline-cache", "days_updated": 0}


def get_weather_and_tips(
    conn: sqlite3.Connection,
    shop_id: int,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or date.today()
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

    # Fallback to any cached forecast rows if coordinates changed
    if not forecast_rows:
        forecast_rows = conn.execute(
            """
            SELECT date, temp_min, temp_max, rain_mm, humidity, aqi
            FROM weather_daily
            ORDER BY date ASC
            LIMIT 7
            """
        ).fetchall()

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

    # Stock-level suggestions (never treatment advice)
    suggested_items: list[dict[str, Any]] = []
    if boosted_categories:
        products = conn.execute(
            """
            SELECT p.id, p.name, p.category, p.unit, COALESCE(SUM(b.qty), 0) AS have_qty
            FROM products p
            LEFT JOIN batches b ON b.product_id = p.id AND b.qty > 0 AND b.expiry_date >= ?
            WHERE p.shop_id = ?
            GROUP BY p.id
            """,
            (ref.isoformat(), shop_id),
        ).fetchall()
        for p in products:
            if p["category"] in boosted_categories:
                have = float(p["have_qty"])
                target = max(int(have * 2), 15) if p["category"] != "Electrolytes" else max(int(have * 2.5), 60)
                add_qty = max(0, int(target - have))
                if add_qty > 0:
                    suggested_items.append(
                        {
                            "product_id": p["id"],
                            "product_name": p["name"],
                            "unit": p["unit"],
                            "have_qty": have,
                            "suggested_total": target,
                            "add_qty": add_qty,
                        }
                    )

    return {
        "location": shop["address"],
        "days": days,
        "summary": {
            "max_rain_mm": max_rain,
            "max_humidity": max_hum,
            "temp_drop_c": temp_drop,
            "max_temp_c": max_temp,
        },
        "triggered_tips": triggered_tips,
        "suggested_items": suggested_items,
        "disclaimer": "Suggestions cover stock levels only, never medical treatment advice.",
    }
