from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from app.schemas import PricePointCreate


def get_market_prices(
    conn: sqlite3.Connection,
    category: str = "all",
    location: str = "Jaipur",
    today: date | None = None,
) -> list[dict[str, Any]]:
    ref = today or date.today()
    week_start = (ref - timedelta(days=6)).isoformat()
    prev_week_start = (ref - timedelta(days=13)).isoformat()

    # Range (low/avg/high) uses only the last 7 days, so stale prices don't widen it.
    params: list[Any] = [prev_week_start, week_start, week_start, week_start, week_start, week_start, location, prev_week_start]
    cat_clause = ""
    if category.strip().lower() != "all":
        cat_clause = "AND LOWER(category) = LOWER(?)"
        params.append(category.strip())

    rows = conn.execute(
        f"""
        SELECT
            item_name,
            category,
            unit,
            AVG(CASE WHEN date >= ? AND date < ? THEN price END) AS prev_avg,
            MIN(CASE WHEN date >= ? THEN price END) AS low_price,
            AVG(CASE WHEN date >= ? THEN price END) AS avg_price,
            MAX(CASE WHEN date >= ? THEN price END) AS high_price,
            GROUP_CONCAT(DISTINCT CASE WHEN date >= ? THEN source END) AS sources
        FROM price_points
        WHERE LOWER(location) = LOWER(?) AND date >= ? {cat_clause}
        GROUP BY item_name, category, unit
        HAVING avg_price IS NOT NULL
        ORDER BY category ASC, item_name ASC
        """,
        params,
    ).fetchall()

    results: list[dict[str, Any]] = []
    for r in rows:
        lo = float(r["low_price"])
        av = round(float(r["avg_price"]), 1)
        hi = float(r["high_price"])
        # Real week-over-week change of the average price; None when last week has no data.
        prev = r["prev_avg"]
        trend_pct = round(((av - float(prev)) / float(prev)) * 100, 1) if prev else None
        results.append(
            {
                "item_name": r["item_name"],
                "category": r["category"],
                "unit": r["unit"],
                "low": lo,
                "avg": av,
                "high": hi,
                "trend_pct": trend_pct,
                "sources": r["sources"].split(",") if r["sources"] else [],
            }
        )
    return results


def add_price_point(conn: sqlite3.Connection, req: PricePointCreate) -> dict[str, Any]:
    cur = conn.execute(
        "INSERT INTO price_points (item_name, category, unit, location, price, source) VALUES (?, ?, ?, ?, ?, ?)",
        (req.item_name.strip(), req.category, req.unit, req.location, req.price, req.source),
    )
    return {"id": cur.lastrowid, "item_name": req.item_name.strip(), "price": req.price}
