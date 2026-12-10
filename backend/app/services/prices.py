from __future__ import annotations

import sqlite3
from typing import Any

from app.schemas import PricePointCreate


def get_market_prices(
    conn: sqlite3.Connection,
    category: str = "all",
    location: str = "Jaipur",
) -> list[dict[str, Any]]:
    params: list[Any] = [location]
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
            MIN(price) AS low_price,
            ROUND(AVG(price), 1) AS avg_price,
            MAX(price) AS high_price,
            GROUP_CONCAT(DISTINCT source) AS sources,
            COUNT(*) AS points_count
        FROM price_points
        WHERE LOWER(location) = LOWER(?) {cat_clause}
        GROUP BY item_name, category, unit
        ORDER BY category ASC, item_name ASC
        """,
        params,
    ).fetchall()

    # Deterministic visual trend arrows derived from spread around avg
    results: list[dict[str, Any]] = []
    for r in rows:
        lo = float(r["low_price"])
        av = float(r["avg_price"])
        hi = float(r["high_price"])
        mid = (lo + hi) / 2.0
        trend_pct = round(((av - mid) / mid) * 100, 1) if mid > 0 else 0.0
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
    conn.commit()
    return {"id": cur.lastrowid, "item_name": req.item_name.strip(), "price": req.price}
