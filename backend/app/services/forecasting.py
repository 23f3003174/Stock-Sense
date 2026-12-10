from __future__ import annotations

import math
import sqlite3
from datetime import date, timedelta
from typing import Any

from app.services.weather import get_weather_and_tips


def _round_to_pack(qty: float, pack_size: int) -> int:
    if qty <= 0:
        return 0
    return int(math.ceil(qty / max(pack_size, 1)) * max(pack_size, 1))


def generate_buy_suggestions(
    conn: sqlite3.Connection,
    shop_id: int,
    horizon_days: int = 7,
    today: date | None = None,
) -> dict[str, Any]:
    """Generate demand forecasts (P10/P50/P90) and buy suggestions with shelf-life cap & reasons."""
    ref = today or date.today()
    weather = get_weather_and_tips(conn, shop_id, ref)
    boosted_cats: set[str] = set()
    # Reason text per category, so a product only shows the weather conditions that
    # actually apply to its category (not every condition that fired for the shop).
    weather_reasons_by_cat: dict[str, list[str]] = {}
    for tip in weather["triggered_tips"]:
        boosted_cats.update(tip["categories"])
        if tip["condition"] == "rain_or_humidity":
            text = "Rain + high humidity ahead"
        elif tip["condition"] == "temp_drop":
            text = f"{weather['summary']['temp_drop_c']:.0f}°C temp drop"
        elif tip["condition"] == "heatwave":
            text = "Heatwave ahead"
        elif tip["condition"] == "poor_aqi":
            text = "Poor air quality ahead"
        else:
            continue
        for cat in tip["categories"]:
            parts = weather_reasons_by_cat.setdefault(cat, [])
            if text not in parts:
                parts.append(text)

    # Count distinct days of sales history to determine model version (F9.1)
    hist_span = conn.execute(
        "SELECT MIN(date) AS min_d, MAX(date) AS max_d, COUNT(*) AS cnt FROM sales WHERE shop_id = ?",
        (shop_id,),
    ).fetchone()
    history_days = 0
    if hist_span and hist_span["min_d"] and hist_span["max_d"]:
        history_days = (date.fromisoformat(hist_span["max_d"]) - date.fromisoformat(hist_span["min_d"])).days
    model_version = "v1_rules_shared" if history_days < 90 else ("v2_seasonal" if history_days < 365 else "v3_ml")

    products = conn.execute(
        "SELECT id, name, category, unit, shelf_life_days, pack_size FROM products WHERE shop_id = ?",
        (shop_id,),
    ).fetchall()

    window_30_start = (ref - timedelta(days=30)).isoformat()
    safe_sell_cutoff = (ref + timedelta(days=14)).isoformat()

    suggestions: list[dict[str, Any]] = []
    for p in products:
        pid = int(p["id"])
        # Sales over last 30 days
        sales_row = conn.execute(
            """
            SELECT COALESCE(SUM(si.qty), 0) AS sold_30
            FROM sale_items si
            JOIN sales s ON s.id = si.sale_id
            JOIN batches b ON b.id = si.batch_id
            WHERE b.product_id = ? AND s.shop_id = ? AND s.date >= ?
            """,
            (pid, shop_id, window_30_start),
        ).fetchone()
        sold_30 = float(sales_row["sold_30"]) if sales_row else 0.0

        # Stock-out days correction (F9.5: don't treat stock-out days as zero demand)
        so_rows = conn.execute(
            "SELECT start_date, COALESCE(end_date, ?) AS end_d FROM stock_outs WHERE shop_id = ? AND product_id = ? AND start_date >= ?",
            (ref.isoformat(), shop_id, pid, window_30_start),
        ).fetchall()
        stock_out_days = 0
        for so in so_rows:
            s_d = max(date.fromisoformat(so["start_date"]), date.fromisoformat(window_30_start))
            e_d = min(date.fromisoformat(so["end_d"]), ref)
            stock_out_days += max(0, (e_d - s_d).days)
        active_days = max(30 - stock_out_days, 7)

        base_daily = sold_30 / active_days
        weather_mult = 1.45 if p["category"] in boosted_cats else 1.0
        forecast_daily = base_daily * weather_mult

        p50 = round(forecast_daily * horizon_days, 1)
        p10 = round(max(0.0, p50 * 0.78), 1)
        p90 = round(p50 * 1.25, 1)

        # Usable stock that won't expire in the next 14 days
        usable_row = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) AS usable FROM batches WHERE product_id = ? AND qty > 0 AND expiry_date >= ?",
            (pid, safe_sell_cutoff),
        ).fetchone()
        usable_stock = float(usable_row["usable"]) if usable_row else 0.0

        # Expiring soon stock warning
        soon_row = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) AS soon_qty FROM batches WHERE product_id = ? AND qty > 0 AND expiry_date >= ? AND expiry_date < ?",
            (pid, ref.isoformat(), (ref + timedelta(days=30)).isoformat()),
        ).fetchone()
        soon_qty = float(soon_row["soon_qty"]) if soon_row else 0.0

        safety_stock = round((p90 - p50) * 0.6, 1)
        raw_order = max(0.0, p50 + safety_stock - usable_stock)

        # Shelf-life cap (F9.3): never exceed what can be sold BEFORE EXPIRY
        shelf_life_days = int(p["shelf_life_days"])
        max_sellable_before_expiry = max(0.0, (forecast_daily * shelf_life_days * 0.85) - usable_stock)
        capped_order = min(raw_order, max_sellable_before_expiry)

        suggested_qty = _round_to_pack(capped_order, int(p["pack_size"])) if capped_order >= 0.5 else 0
        lo_qty = max(0, int(math.floor(max(0.0, p10 - usable_stock))))
        hi_qty = max(suggested_qty, int(math.ceil(min(max(0.0, p90 + safety_stock - usable_stock), max_sellable_before_expiry))))

        reasons: list[str] = []
        if weather_reasons_by_cat.get(p["category"]):
            reasons.append(" · ".join(weather_reasons_by_cat[p["category"]]))
        if sold_30 > 0:
            reasons.append(f"avg {base_daily:.1f}/day sold")
        else:
            reasons.append("slow seller")
        if soon_qty > 0:
            reasons.append(f"{soon_qty:g} left expire within 30d")
        else:
            reasons.append(f"{usable_stock:g} usable in stock")
        reason_str = " · ".join(reasons)

        # Persist one forecast row per product per day (the dashboard recomputes on every
        # load, so replace today's row instead of piling up duplicates).
        conn.execute(
            "DELETE FROM forecasts WHERE shop_id = ? AND product_id = ? AND made_on = ? AND horizon_days = ?",
            (shop_id, pid, ref.isoformat(), horizon_days),
        )
        conn.execute(
            """INSERT INTO forecasts (shop_id, product_id, made_on, horizon_days, p10, p50, p90, model_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (shop_id, pid, ref.isoformat(), horizon_days, p10, p50, p90, model_version),
        )

        # Upsert latest pending suggestion
        existing = conn.execute(
            "SELECT id, status, qty FROM buy_suggestions WHERE shop_id = ? AND product_id = ? ORDER BY id DESC LIMIT 1",
            (shop_id, pid),
        ).fetchone()
        if existing and existing["status"] == "pending":
            conn.execute(
                "UPDATE buy_suggestions SET qty = ?, p10 = ?, p90 = ?, have_qty = ?, reason = ? WHERE id = ?",
                (suggested_qty, lo_qty, hi_qty, usable_stock, reason_str, existing["id"]),
            )
            sug_id = int(existing["id"])
            status = "pending"
        else:
            cur = conn.execute(
                """INSERT INTO buy_suggestions (shop_id, product_id, qty, p10, p90, have_qty, reason, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')""",
                (shop_id, pid, suggested_qty, lo_qty, hi_qty, usable_stock, reason_str),
            )
            sug_id = int(cur.lastrowid)
            status = "pending"

        suggestions.append(
            {
                "suggestion_id": sug_id,
                "product_id": pid,
                "product_name": p["name"],
                "category": p["category"],
                "unit": p["unit"],
                "suggested_qty": suggested_qty,
                "range_low": lo_qty,
                "range_high": hi_qty,
                "have_qty": usable_stock,
                "p50_demand": p50,
                "reason": reason_str,
                "status": status,
            }
        )

    suggestions.sort(key=lambda x: (-x["suggested_qty"], x["product_name"]))

    # Backtest accuracy metric (WAPE on last 14 days vs prior 14 days moving average)
    wape = _compute_backtest_wape(conn, shop_id, ref)

    return {
        "model_version": model_version,
        "history_days": history_days,
        "horizon_days": horizon_days,
        # None until there are actual sales to back-test against (never show a made-up score).
        "accuracy_pct": round(max(0.0, 1.0 - wape) * 100, 1) if wape is not None else None,
        "wape": round(wape, 3) if wape is not None else None,
        "suggestions": suggestions,
        "disclaimer": "Quantities never exceed what you can sell before expiry. Stock levels only, never treatment advice.",
    }


def _compute_backtest_wape(conn: sqlite3.Connection, shop_id: int, ref: date) -> float | None:
    test_start = (ref - timedelta(days=14)).isoformat()
    train_start = (ref - timedelta(days=44)).isoformat()

    rows = conn.execute(
        """
        SELECT p.id,
            COALESCE(SUM(CASE WHEN s.date >= ? THEN si.qty ELSE 0 END), 0) AS actual_14,
            COALESCE(SUM(CASE WHEN s.date >= ? AND s.date < ? THEN si.qty ELSE 0 END), 0) AS train_30
        FROM products p
        LEFT JOIN batches b ON b.product_id = p.id
        LEFT JOIN sale_items si ON si.batch_id = b.id
        LEFT JOIN sales s ON s.id = si.sale_id AND s.shop_id = ?
        WHERE p.shop_id = ?
        GROUP BY p.id
        """,
        (test_start, train_start, test_start, shop_id, shop_id),
    ).fetchall()

    total_actual = 0.0
    total_abs_err = 0.0
    for r in rows:
        actual = float(r["actual_14"])
        pred = (float(r["train_30"]) / 30.0) * 14.0
        total_actual += actual
        total_abs_err += abs(actual - pred)

    if total_actual <= 0:
        return None
    # Report the real error; capping it would overstate accuracy.
    return total_abs_err / total_actual
