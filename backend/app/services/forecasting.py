"""Reads a shop's records, runs the demand model and turns it into buying advice.

The maths lives in demand_model.py. This file decides what counts as evidence (which days
are "no demand" and which are "couldn't sell"), how often the shop buys, and what to say.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from statistics import median
from typing import Any

from app.clock import hour_ist, today_ist
from app.services.demand_model import (
    ProductForecast,
    ProductSeries,
    ShopModel,
    WeatherCondition,
    best_purchase,
    fit_shop,
)
from app.services.weather import _location_key

MODEL_VERSION = "StockSense 2"
HISTORY_LIMIT_DAYS = 760          # two years: one to learn from, one for time-of-year
LEARNING_DAYS = 14                # below this, advice is marked as early
EVENING_HOUR = 16                 # after this, a vendor's next mandi trip is tomorrow morning
FRESH_DAYS = 7                    # spoils within a week: bought little and often
DEFAULT_REVIEW_DAYS = {"vendor": 1, "kirana": 7, "pharmacy": 7, "vet": 7}

# Assumed weather effects before a shop has its own evidence. Small on purpose: the shop's
# own sales take over as they build up. The kirana rule is about storage, not demand.
WEATHER_PRIOR = {("vendor", "rain_or_humidity"): 0.90, ("kirana", "rain_or_humidity"): 1.0}
DEFAULT_WEATHER_PRIOR = 1.10

WEATHER_TEXT = {
    "rain_or_humidity": ("Rain / humidity ahead", "बारिश / नमी आने वाली है"),
    "temp_drop": ("Temperature drop ahead", "ठंड बढ़ने वाली है"),
    "heatwave": ("Heatwave ahead", "लू चलने वाली है"),
    "poor_aqi": ("Poor air quality ahead", "हवा खराब रहने वाली है"),
}


@dataclass
class ShopData:
    """Everything the model and the profit plan need, read once."""

    shop_type: str
    ref: date
    location_key: str
    products: dict[int, dict[str, Any]]
    series: list[ProductSeries]
    last_price: dict[int, tuple[str, float]]  # last day sold, and the average price of the last two such days
    month: dict[int, tuple[float, float]]      # average selling price and cost of what sold in 30 days
    sold_today: dict[int, float]
    waste_30: dict[int, float]         # rupees thrown away per product, last 30 finished days
    for_tomorrow: bool                 # a vendor checking in the evening buys for tomorrow
    conditions: list[WeatherCondition]
    batches: dict[int, list[dict[str, Any]]]
    suppliers: dict[int, str]
    recording_days: int               # distinct days with at least one sale
    history_days: int                 # first sale to yesterday
    review_days: dict[tuple[int | None, bool], int]
    first_sale: date | None
    history_key: str = ""              # identifies the finished days the model was fitted on


# ---- Reading the shop's records --------------------------------------------------------


def _d(text: str) -> date:
    return date.fromisoformat(text[:10])


def load_shop_data(conn: sqlite3.Connection, shop_id: int, ref: date, hour: int | None = None) -> ShopData:
    if hour is None:
        hour = hour_ist() if ref == today_ist() else 9
    shop = conn.execute("SELECT type, lat, lng FROM shops WHERE id = ?", (shop_id,)).fetchone()
    if not shop:
        raise ValueError(f"Shop {shop_id} not found")
    yesterday = ref - timedelta(days=1)
    oldest = ref - timedelta(days=HISTORY_LIMIT_DAYS)

    products = {
        int(r["id"]): dict(r)
        for r in conn.execute(
            "SELECT id, name, category, unit, shelf_life_days, pack_size, mrp, price_confirmed, price_set_on "
            "FROM products WHERE shop_id = ?",
            (shop_id,),
        )
    }
    batches: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        """SELECT b.id, b.product_id, b.supplier_id, b.expiry_date, b.qty, b.purchase_price, b.received_at,
                  (SELECT SUM(pi.qty) FROM purchase_items pi WHERE pi.batch_id = b.id) AS received_qty
           FROM batches b JOIN products p ON p.id = b.product_id
           WHERE p.shop_id = ? ORDER BY b.received_at, b.id""",
        (shop_id,),
    ):
        batches[int(r["product_id"])].append(dict(r))

    # Sales per product per day (today is left out: the day isn't over)
    sales: dict[int, dict[date, float]] = defaultdict(dict)
    for r in conn.execute(
        """SELECT b.product_id AS pid, s.date AS d, SUM(si.qty) AS q
           FROM sales s JOIN sale_items si ON si.sale_id = s.id JOIN batches b ON b.id = si.batch_id
           WHERE s.shop_id = ? AND s.date >= ? AND s.date <= ?
           GROUP BY b.product_id, s.date""",
        (shop_id, oldest.isoformat(), yesterday.isoformat()),
    ):
        sales[int(r["pid"])][_d(r["d"])] = float(r["q"])
    sale_days = sorted({d for days in sales.values() for d in days})
    first_sale = sale_days[0] if sale_days else None

    last_out, wasted_live = _batch_movements(conn, shop_id, batches)
    silent = _silent_days(sale_days, yesterday)
    days_off = _days_off(sale_days, yesterday)

    series: list[ProductSeries] = []
    for pid, p in products.items():
        seen = [_d(b["received_at"]) for b in batches[pid]] + ([min(sales[pid])] if sales[pid] else [])
        if not seen or first_sale is None:
            continue
        # Before the shop's first recorded sale, the owner was only entering stock
        start = max(min(seen), first_sale, oldest)
        n = (yesterday - start).days + 1
        if n <= 0:
            continue
        qty = [sales[pid].get(start + timedelta(days=i), 0.0) for i in range(n)]
        # Was there unexpired stock when the day began, and was any left when it ended?
        opened, closed = [False] * n, [False] * n
        for b in batches[pid]:
            got, exp, out = _d(b["received_at"]), _d(b["expiry_date"]), last_out.get(b["id"], _d(b["received_at"]))
            gone = b["qty"] <= 1e-6
            last_day = min(exp, out) if gone else exp
            for i in range(max((got - start).days, 0), min((last_day - start).days + 1, n)):
                opened[i] = True
                if not (gone and start + timedelta(days=i) == out):
                    closed[i] = True
        observed, censored, empty = [], [], []
        for i in range(n):
            day = start + timedelta(days=i)
            # On the weekly day off nobody comes, whether or not there was stock
            could_sell = opened[i] or qty[i] > 0 or day in days_off
            heard = day not in silent or qty[i] > 0
            observed.append(could_sell and heard)
            # Nothing to sell. A silent day is not evidence of turned-away customers.
            empty.append(not could_sell and heard)
            # Sold out: real demand may have been higher. Not if leftovers were thrown away
            # the same day, which means everyone was served.
            censored.append(qty[i] > 0 and not closed[i] and (pid, day) not in wasted_live)
        series.append(ProductSeries(pid, p["category"], start, qty, observed, censored, empty))

    by_day: dict[int, list[tuple[str, float, float]]] = defaultdict(list)
    totals: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in conn.execute(
        """SELECT b.product_id AS pid, s.date AS d, SUM(si.qty * si.price) AS revenue, SUM(si.qty) AS units,
                  SUM(si.qty * b.purchase_price) AS cost
           FROM sales s JOIN sale_items si ON si.sale_id = s.id JOIN batches b ON b.id = si.batch_id
           WHERE s.shop_id = ? AND s.date >= ? AND s.date <= ? GROUP BY b.product_id, s.date ORDER BY s.date""",
        (shop_id, (ref - timedelta(days=30)).isoformat(), ref.isoformat()),
    ):
        pid = int(r["pid"])
        by_day[pid].append((r["d"], float(r["revenue"]), float(r["units"])))
        for k, v in enumerate((r["revenue"], r["cost"], r["units"])):
            totals[pid][k] += float(v)
    last_price = {
        pid: (rows[-1][0], sum(x[1] for x in rows[-2:]) / sum(x[2] for x in rows[-2:]))
        for pid, rows in by_day.items() if sum(x[2] for x in rows[-2:]) > 0
    }
    month = {pid: (rev / units, cost / units) for pid, (rev, cost, units) in totals.items() if units > 0}
    sold_today = {
        int(r["pid"]): float(r["q"])
        for r in conn.execute(
            """SELECT b.product_id AS pid, SUM(si.qty) AS q
               FROM sales s JOIN sale_items si ON si.sale_id = s.id JOIN batches b ON b.id = si.batch_id
               WHERE s.shop_id = ? AND s.date = ? GROUP BY b.product_id""",
            (shop_id, ref.isoformat()),
        )
    }

    return ShopData(
        shop_type=shop["type"],
        ref=ref,
        location_key=_location_key(float(shop["lat"]), float(shop["lng"])),
        products=products,
        series=series,
        last_price=last_price,
        month=month,
        sold_today=sold_today,
        waste_30={
            int(r["product_id"]): float(r["v"])
            for r in conn.execute(
                "SELECT product_id, SUM(value) AS v FROM wastage WHERE shop_id = ? AND date >= ? AND date < ? GROUP BY product_id",
                (shop_id, (ref - timedelta(days=30)).isoformat(), ref.isoformat()),
            )
        },
        for_tomorrow=shop["type"] == "vendor" and hour >= EVENING_HOUR,
        conditions=_weather_conditions(conn, shop, ref),
        batches=batches,
        suppliers={
            int(r["id"]): r["name"] for r in conn.execute("SELECT id, name FROM suppliers WHERE shop_id = ?", (shop_id,))
        },
        recording_days=len(sale_days),
        history_days=(yesterday - first_sale).days + 1 if first_sale else 0,
        review_days=_review_days(products, batches, shop["type"], ref),
        first_sale=first_sale,
    )


def _batch_movements(
    conn: sqlite3.Connection, shop_id: int, batches: dict[int, list[dict[str, Any]]]
) -> tuple[dict[int, date], set[tuple[int, date]]]:
    """The last day each batch lost any stock (sold, thrown away or returned), and the days on
    which still-good stock was thrown away. Together with what is left now, this tells for
    every past day whether the shop had something to sell. Looking only at today's shelf
    would rewrite history whenever expired stock is returned or an item is restocked."""
    last: dict[int, date] = {}
    wasted_live: set[tuple[int, date]] = set()
    info = {b["id"]: (pid, _d(b["expiry_date"])) for pid, rows in batches.items() for b in rows}
    for r in conn.execute(
        """SELECT si.batch_id AS b, MAX(s.date) AS d FROM sales s JOIN sale_items si ON si.sale_id = s.id
           WHERE s.shop_id = :s GROUP BY si.batch_id
           UNION ALL
           SELECT ri.batch_id, MAX(c.created_at) FROM return_claims c JOIN return_items ri ON ri.claim_id = c.id
           WHERE c.shop_id = :s AND c.status = 'returned' GROUP BY ri.batch_id""",
        {"s": shop_id},
    ):
        last[r["b"]] = max(_d(r["d"]), last.get(r["b"], date.min))
    for r in conn.execute("SELECT batch_id AS b, date AS d FROM wastage WHERE shop_id = ?", (shop_id,)):
        if r["b"] in info:
            day, (pid, expiry) = _d(r["d"]), info[r["b"]]
            last[r["b"]] = max(day, last.get(r["b"], date.min))
            if expiry >= day:
                wasted_live.add((pid, day))
    return last, wasted_live


def _days_off(sale_days: list[date], yesterday: date) -> set[date]:
    """Days without any sale that fall on a weekday the shop is usually closed."""
    if len(sale_days) < 10:
        return set()
    sold, off = set(sale_days), set()
    for weekday in range(7):
        days = [sale_days[0] + timedelta(days=i) for i in range((yesterday - sale_days[0]).days + 1)]
        same = [d for d in days if d.weekday() == weekday][-10:]
        if len(same) >= 3 and sum(d not in sold for d in same) >= 0.7 * len(same):
            off.update(d for d in days if d.weekday() == weekday and d not in sold)
    return off


def _silent_days(sale_days: list[date], yesterday: date) -> set[date]:
    """Long gaps with no sale at all: the shop was shut or nobody recorded. A weekly day off
    is not a gap; it shows up as part of the weekday pattern."""
    if len(sale_days) < 5:
        return set()
    span = (yesterday - sale_days[0]).days + 1
    limit = 3 if len(sale_days) / span > 0.4 else 8
    silent: set[date] = set()
    for a, b in zip(sale_days, sale_days[1:] + [yesterday + timedelta(days=1)]):
        gap = (b - a).days - 1
        if gap >= limit:
            silent.update(a + timedelta(days=i) for i in range(1, gap + 1))
    return silent


def _review_days(
    products: dict[int, dict[str, Any]],
    batches: dict[int, list[dict[str, Any]]],
    shop_type: str,
    ref: date,
) -> dict[tuple[int | None, bool], int]:
    """How often the shop really buys, per supplier and separately for fresh goods: a kirana
    may take milk every morning but see its grocery distributor once a week."""
    dates: dict[tuple[int | None, bool], set[date]] = defaultdict(set)
    since = ref - timedelta(days=75)
    for rows in batches.values():
        for b in rows:
            got = _d(b["received_at"])
            if got >= since:
                fresh = (_d(b["expiry_date"]) - got).days <= FRESH_DAYS
                dates[(b["supplier_id"], fresh)].add(got)
    lo, hi = (1, 4) if shop_type == "vendor" else (1, 14)
    out = {}
    for key, days in dates.items():
        if len(days) >= 5:
            ordered = sorted(days)
            gap = median((b - a).days for a, b in zip(ordered, ordered[1:]))
            out[key] = int(min(max(round(gap), lo), hi))
    return out


def _weather_conditions(conn: sqlite3.Connection, shop: sqlite3.Row, ref: date) -> list[WeatherCondition]:
    key = _location_key(float(shop["lat"]), float(shop["lng"]))
    rows = {
        _d(r["date"]): r
        for r in conn.execute(
            "SELECT date, temp_max, rain_mm, humidity, aqi FROM weather_daily WHERE location_key = ? AND date <= ?",
            (key, (ref + timedelta(days=6)).isoformat()),
        )
    }
    if not rows:
        return []

    def raw(name: str, limit: float, day: date) -> bool:
        w = rows.get(day)
        if w is None:
            return False
        if name == "rain_or_humidity":
            return w["rain_mm"] >= 5.0 or w["humidity"] >= limit
        if name == "heatwave":
            return w["temp_max"] >= limit
        if name == "poor_aqi":
            return w["aqi"] >= limit
        if name == "temp_drop":
            before = [rows[day - timedelta(days=i)]["temp_max"] for i in range(1, 6) if day - timedelta(days=i) in rows]
            return bool(before) and max(before) - w["temp_max"] >= limit
        return False

    out = []
    # People fall ill a little after the weather turns; at a vegetable stall it's the same day
    lag = 1 if shop["type"] == "vendor" else 3
    for r in conn.execute(
        "SELECT condition, threshold, product_categories FROM weather_rules WHERE shop_type = ?", (shop["type"],)
    ):
        name, limit = r["condition"], float(r["threshold"])
        hits = {d for d in rows if raw(name, limit, d)}
        active = {d + timedelta(days=i) for d in hits for i in range(lag)}
        out.append(
            WeatherCondition(
                name=name,
                categories=frozenset(json.loads(r["product_categories"])),
                prior=WEATHER_PRIOR.get((shop["type"], name), DEFAULT_WEATHER_PRIOR),
                active=active.__contains__,
            )
        )
    return out


def fit(data: ShopData) -> ShopModel:
    return fit_shop(data.series, data.ref, data.conditions)


def load_model(conn: sqlite3.Connection, shop_id: int, data: ShopData) -> tuple[ShopModel, dict[str, Any] | None]:
    """The fitted model and its accuracy. The model only uses finished days, so it is fitted
    once a day and reused while the owner records today's sales."""
    ref = data.ref.isoformat()
    history = conn.execute(
        """
        SELECT
          (SELECT COUNT(*) || ':' || COALESCE(MAX(id),0) || ':' || COALESCE(SUM(total),0) FROM sales WHERE shop_id = :s AND date < :d),
          (SELECT COUNT(*) || ':' || COALESCE(SUM(LENGTH(b.expiry_date) + julianday(b.expiry_date)),0)
             FROM batches b JOIN products p ON p.id = b.product_id WHERE p.shop_id = :s AND b.received_at < :d),
          (SELECT COUNT(*) FROM wastage WHERE shop_id = :s AND date < :d),
          (SELECT group_concat(id || category) FROM products WHERE shop_id = :s),
          (SELECT COUNT(*) || ':' || COALESCE(SUM(rain_mm + humidity + temp_max),0) FROM weather_daily WHERE location_key = :k),
          (SELECT COALESCE(SUM(LENGTH(product_categories) + threshold),0) FROM weather_rules),
          (SELECT type || lat || lng FROM shops WHERE id = :s)
        """,
        {"s": shop_id, "d": ref, "k": data.location_key},
    ).fetchone()
    key = hashlib.sha256("|".join([MODEL_VERSION, ref, *(str(x) for x in history)]).encode()).hexdigest()
    data.history_key = key
    saved = _cache_get(conn, shop_id, "model", key)
    if saved is None:
        saved = {"model": fit(data).to_dict(), "score": backtest(data)}
        _cache_put(conn, shop_id, "model", key, saved)
    return ShopModel.from_dict(saved["model"]), saved["score"]


def _cache_get(conn: sqlite3.Connection, shop_id: int, kind: str, key: str) -> Any:
    row = conn.execute(
        "SELECT payload FROM model_cache WHERE shop_id = ? AND kind = ? AND key = ?", (shop_id, kind, key)
    ).fetchone()
    return json.loads(row["payload"]) if row else None


def _cache_put(conn: sqlite3.Connection, shop_id: int, kind: str, key: str, payload: Any) -> None:
    conn.execute(
        "INSERT INTO model_cache (shop_id, kind, key, payload) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(shop_id, kind) DO UPDATE SET key = excluded.key, payload = excluded.payload",
        (shop_id, kind, key, json.dumps(payload)),
    )


# ---- Item facts shared with the profit plan --------------------------------------------


def item_cost(data: ShopData, pid: int) -> float:
    """Latest purchase price that was actually entered."""
    for b in reversed(data.batches[pid]):
        if float(b["purchase_price"]) > 0:
            return float(b["purchase_price"])
    return 0.0


def item_price(data: ShopData, pid: int) -> float:
    """Today's selling price: what customers paid on the last days it sold, unless the owner
    has set a new price since. A monthly average would compare old prices with today's cost."""
    p = data.products[pid]
    last = data.last_price.get(pid)
    if last is None or (p["price_confirmed"] and p["price_set_on"] and p["price_set_on"] >= last[0]):
        return float(p["mrp"])
    return last[1]


def item_shelf_life(data: ShopData, pid: int) -> float:
    """Days from delivery to expiry, from the batches this shop really received."""
    lives = [
        (_d(b["expiry_date"]) - _d(b["received_at"])).days
        for b in data.batches[pid][-8:]
    ]
    lives = [x for x in lives if x >= 0]  # 0 = must be sold the day it arrives
    return float(median(lives)) if lives else float(data.products[pid]["shelf_life_days"])


def live_batches(data: ShopData, pid: int) -> list[tuple[float, float]]:
    return [
        (float(b["qty"]), float((_d(b["expiry_date"]) - data.ref).days))
        for b in data.batches[pid]
        if b["qty"] > 0 and _d(b["expiry_date"]) >= data.ref
    ]


def cover_days(data: ShopData, pid: int, horizon_days: int | None = None) -> float:
    """How long a purchase made today must last: until the next one arrives."""
    life = item_shelf_life(data, pid)
    fresh = life <= FRESH_DAYS
    review = horizon_days
    if review is None:
        rows = data.batches[pid]
        supplier = rows[-1]["supplier_id"] if rows else None
        default = 1 if fresh else DEFAULT_REVIEW_DAYS.get(data.shop_type, 7)
        review = data.review_days.get((supplier, fresh), default)
        if fresh:
            review = min(review, max(1, int(life // 2)))
    lead = 0 if data.shop_type == "vendor" or fresh else 1
    return float(review + lead)


def unsold_before_expiry(data: ShopData, model: ShopModel, within_days: int = 120) -> list[dict[str, Any]]:
    """Stock that, at the expected selling speed, will still be there when it expires."""
    out = []
    for pid, p in data.products.items():
        fc = model.forecasts.get(pid)
        batches = sorted(
            (b for b in data.batches[pid] if b["qty"] > 0 and _d(b["expiry_date"]) >= data.ref),
            key=lambda b: b["expiry_date"],
        )
        used = units = value = 0.0
        first = None
        for b in batches:
            left = (_d(b["expiry_date"]) - data.ref).days
            can_sell = max((fc.mean(left + 1) if fc else 0.0) - used, 0.0)
            sold = min(float(b["qty"]), can_sell)
            used += sold
            extra = float(b["qty"]) - sold
            if left <= within_days and extra >= 0.5:
                units += extra
                value += extra * float(b["purchase_price"])
                first = first or _d(b["expiry_date"])
        if value >= 1 and first:
            out.append({
                "product_id": pid, "name": p["name"], "unit": p["unit"], "units": round(units, 1),
                "value": value, "expiry": first, "days_left": (first - data.ref).days,
                "per_day": fc.mean(7) / 7 if fc else 0.0,
            })
    out.sort(key=lambda x: -x["value"])
    return out


STEP_UP = 1.4


def most_to_buy(data: ShopData, pid: int) -> float | None:
    """Raise quantities step by step: at most 1.4x the biggest purchase of the last month.
    When an item always sells out, demand above that is an estimate, and one huge purchase
    on an estimate can cost more than it earns. None for items without a buying history."""
    since = data.ref - timedelta(days=45)
    per_day: dict[str, float] = defaultdict(float)
    for b in data.batches[pid]:
        if _d(b["received_at"]) >= since and b["received_qty"]:
            per_day[b["received_at"][:10]] += float(b["received_qty"])
    return STEP_UP * max(per_day.values()) if len(per_day) >= 3 else None


def confidence(fc: ProductForecast) -> str:
    if fc.n_observed >= 42 and fc.units_sold >= 40:
        return "high"
    if fc.n_observed >= LEARNING_DAYS and fc.units_sold >= 12:
        return "medium"
    return "low"


# ---- Buy suggestions -------------------------------------------------------------------


def _num(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".") if abs(x) < 100 else f"{x:.0f}"


def remaining_demand(data: ShopData, fc: ProductForecast) -> ProductForecast:
    """The forecast from this moment on. What was already sold today isn't needed again, and
    in the evening a vendor is planning tomorrow's trip."""
    if data.for_tomorrow:
        return replace(fc, daily=fc.daily[1:])
    sold = data.sold_today.get(fc.product_id, 0.0)
    if sold <= 0 or not fc.daily:
        return fc
    return replace(fc, daily=[max(fc.daily[0] - sold, 0.0), *fc.daily[1:]])


def _stock_for_plan(data: ShopData, pid: int) -> list[tuple[float, float]]:
    """Unexpired stock with days left, counted from the day being planned."""
    shift = 1 if data.for_tomorrow else 0
    return [(q, left - shift) for q, left in live_batches(data, pid) if left - shift >= 0]


def _rate(per_day: float) -> tuple[str, str]:
    if per_day >= 0.95:
        return f"Sells about {_num(per_day)} a day", f"रोज़ लगभग {_num(per_day)} बिकता है"
    if per_day <= 0:
        return "Hardly sells", "मुश्किल से बिकता है"
    n = round(1 / per_day)
    if n <= 1:
        return "Sells about 1 a day", "रोज़ लगभग 1 बिकता है"
    return f"Sells about 1 every {n} days", f"लगभग {n} दिन में 1 बिकता है"


def build_suggestions(data: ShopData, model: ShopModel, horizon_days: int | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pid, p in data.products.items():
        fitted = model.forecasts.get(pid)
        stock_now = sum(q for q, _ in live_batches(data, pid))
        item: dict[str, Any] = {
            "product_id": pid,
            "product_name": p["name"],
            "category": p["category"],
            "unit": p["unit"],
            "suggested_qty": 0,
            "range_low": 0,
            "range_high": 0,
            "have_qty": round(stock_now, 2),
            "p10": 0.0,
            "p50_demand": 0.0,
            "p90": 0.0,
            "cover_days": cover_days(data, pid, horizon_days),
            "for_tomorrow": data.for_tomorrow,
            "daily_demand": 0.0,
            "expected_profit": 0.0,
            "confidence": "low",
            "price_confirmed": bool(p["price_confirmed"]),
        }
        why: list[tuple[str, str]] = []
        last_sale = _last_sale(fitted, data, pid)
        cost, price = item_cost(data, pid), item_price(data, pid)

        if fitted is None or fitted.units_sold <= 0:
            waiting = fitted is None or fitted.n_observed < LEARNING_DAYS
            item["state"] = "learning" if waiting else "not_selling"
            why.append(
                ("No sales recorded yet", "अभी कोई बिक्री दर्ज नहीं")
                if waiting
                else (f"No sale in {fitted.n_observed} days", f"{fitted.n_observed} दिन से बिक्री नहीं")
            )
        elif last_sale is not None and (data.ref - last_sale).days > 60:
            item["state"] = "not_selling"
            n = (data.ref - last_sale).days
            why.append((f"Not sold for {n} days", f"{n} दिन से नहीं बिका"))
        elif cost > 0 and price <= cost and p["price_confirmed"]:
            # Selling more of a loss-maker loses more. Fixing the price comes first.
            item["state"] = "fix_price"
            item["daily_demand"] = round(fitted.mean(7) / 7, 2)
            why.append((
                "You sell this at or below what you pay. Fix the price before buying more",
                "आप इसे लागत या उससे कम पर बेचते हैं। और खरीदने से पहले भाव ठीक करें",
            ))
        else:
            fc = remaining_demand(data, fitted)
            cover = item["cover_days"]
            life = item_shelf_life(data, pid)
            stock = _stock_for_plan(data, pid)
            decision = best_purchase(
                fc, stock, price, cost, life, cover, int(p["pack_size"]), most=most_to_buy(data, pid)
            )
            if decision.qty > 0 and decision.expected_profit < 1 and decision.usable_stock > 0:
                decision = replace(decision, qty=0.0)  # not worth a trip
            p10, p50, p90 = (fc.quantile(cover, q) for q in (0.1, 0.5, 0.9))
            conf = confidence(fitted)
            per_day = fitted.mean(7) / 7
            item.update(
                suggested_qty=int(decision.qty) if decision.qty == int(decision.qty) else decision.qty,
                range_low=round(max(p10 - decision.usable_stock, 0.0), 1),
                range_high=round(max(p90 - decision.usable_stock, decision.qty), 1),
                p10=round(p10, 1),
                p50_demand=round(p50, 1),
                p90=round(p90, 1),
                daily_demand=round(per_day, 2),
                expected_profit=round(max(decision.expected_profit, 0.0), 0),
                chance_of_running_out=round(decision.chance_of_running_out, 2),
                confidence=conf,
                state="buy" if decision.qty > 0 else "enough",
            )
            wx = _weather_reason(data, model, p["category"], cover)
            if wx:
                why.append(wx)
            if fitted.trend_pct is not None:
                up = fitted.trend_pct > 0
                why.append((
                    f"Sales {'up' if up else 'down'} {abs(fitted.trend_pct):.0f}% in 2 weeks",
                    f"2 हफ़्ते में बिक्री {abs(fitted.trend_pct):.0f}% {'बढ़ी' if up else 'घटी'}",
                ))
            why.append(_rate(per_day))
            if decision.usable_stock + 0.5 < stock_now:
                why.append((
                    f"Only {_num(decision.usable_stock)} of the {_num(stock_now)} in stock will help before it expires or you buy again",
                    f"स्टॉक के {_num(stock_now)} में से {_num(decision.usable_stock)} ही एक्सपायरी या अगली खरीद से पहले काम आएगा",
                ))
            else:
                why.append((f"{_num(stock_now)} in stock", f"स्टॉक में {_num(stock_now)}"))
            if life <= 10 and decision.qty > 0:
                why.append(("Kept low because it spoils fast", "जल्दी खराब होता है, इसलिए कम रखा"))
            if conf == "low":
                why.append(("Early estimate, still learning", "शुरुआती अनुमान, अभी सीख रहा है"))
        item["reason"] = " · ".join(w[0] for w in why)
        item["reason_hi"] = " · ".join(w[1] for w in why)
        out.append(item)
    out.sort(key=lambda x: (-(x["suggested_qty"] > 0), -x["expected_profit"], x["product_name"]))
    return out


def _last_sale(fc: ProductForecast | None, data: ShopData, pid: int) -> date | None:
    if fc is None:
        return None
    s = next((s for s in data.series if s.product_id == pid), None)
    if s is None:
        return None
    for i in range(len(s.qty) - 1, -1, -1):
        if s.qty[i] > 0:
            return s.start + timedelta(days=i)
    return None


def _weather_reason(data: ShopData, model: ShopModel, category: str, cover: float) -> tuple[str, str] | None:
    first = 1 if data.for_tomorrow else 0
    days = [data.ref + timedelta(days=first + i) for i in range(int(math.ceil(cover)))]
    best = None
    for c in data.conditions:
        if category not in c.categories or not any(c.active(d) for d in days):
            continue
        factor, learned = model.weather_effects.get((c.name, category), (1.0, 0.0))
        pct = (factor - 1) * 100
        if abs(pct) >= 3 and (best is None or abs(pct) > abs(best[0])):
            best = (pct, learned, WEATHER_TEXT.get(c.name, (c.name, c.name)))
    if not best:
        return None
    pct, learned, (en, hi) = best
    # Say plainly whether this is this shop's own pattern or a general assumption
    src = ("from your past sales", "आपकी पिछली बिक्री से") if learned >= 0.5 else ("general estimate", "सामान्य अनुमान")
    return f"{en}: {pct:+.0f}% ({src[0]})", f"{hi}: {pct:+.0f}% ({src[1]})"


# ---- Accuracy, measured honestly -------------------------------------------------------


def backtest(data: ShopData, weeks: int = 4, horizon: int = 7) -> dict[str, Any] | None:
    """Re-run the model as if it were 1, 2, 3 and 4 weeks ago, using only what was known then,
    and compare its forecast with what really sold. Also scores a plain 30-day average, so
    the number can be judged. None until there is enough history."""
    # Shops with many items: score the 60 best sellers, which make up most of the sales
    scored = sorted(data.series, key=lambda s: -s.units_sold)[:60]
    err = base_err = actual_total = 0.0
    inside = checked = 0
    for w in range(1, weeks + 1):
        origin = data.ref - timedelta(days=7 * w)
        past = []
        for s in scored:
            n = (origin - s.start).days
            if n >= 14:
                past.append(ProductSeries(s.product_id, s.category, s.start, s.qty[:n], s.observed[:n], s.censored[:n]))
        if not past:
            continue
        model = fit_shop(past, origin, data.conditions, window=horizon)
        by_id = {s.product_id: s for s in data.series}
        for s in past:
            full = by_id[s.product_id]
            a = (origin - full.start).days
            days = range(a, min(a + horizon, len(full.qty)))
            # Only days when real demand could be seen
            ok = [i for i in days if full.observed[i] and not full.censored[i]]
            if len(ok) < 5:
                continue
            fc = model.forecasts[s.product_id]
            actual = sum(full.qty[i] for i in ok)
            share = sum(fc.day(i - a) for i in ok)
            recent = [q for q, o in zip(s.qty[-30:], s.observed[-30:]) if o]
            base = (sum(recent) / len(recent) if recent else 0.0) * len(ok)
            actual_total += actual
            err += abs(actual - share)
            base_err += abs(actual - base)
            if len(ok) == horizon and share > 0.5:
                checked += 1
                inside += fc.quantile(horizon, 0.1) <= actual <= fc.quantile(horizon, 0.9)
    if actual_total < 20:
        return None
    return {
        "wape": err / actual_total,
        "baseline_wape": base_err / actual_total,
        "range_hit_rate": inside / checked if checked >= 10 else None,
    }


# ---- Public entry point ----------------------------------------------------------------


@dataclass
class Shop:
    """One shop's records and fitted model, loaded once and used by every screen."""

    data: ShopData
    model: ShopModel
    score: dict[str, Any] | None


def open_shop(conn: sqlite3.Connection, shop_id: int, today: date | None = None, hour: int | None = None) -> Shop:
    data = load_shop_data(conn, shop_id, today or today_ist(), hour)
    model, score = load_model(conn, shop_id, data)
    # Only the saved model was written. Release the database now, so that recording a sale in
    # another shop never waits for this page. (Only pages that read use this function.)
    conn.commit()
    return Shop(data, model, score)


def _save_forecasts(conn: sqlite3.Connection, shop_id: int, ref: date, suggestions: list[dict[str, Any]]) -> None:
    """One saved forecast per product per day, so past forecasts can be audited later."""
    conn.execute("DELETE FROM forecasts WHERE shop_id = ? AND made_on = ?", (shop_id, ref.isoformat()))
    conn.executemany(
        """INSERT INTO forecasts (shop_id, product_id, made_on, horizon_days, p10, p50, p90, model_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (shop_id, s["product_id"], ref.isoformat(), int(s["cover_days"]), s["p10"], s["p50_demand"], s["p90"], MODEL_VERSION)
            for s in suggestions
        ],
    )


def generate_buy_suggestions(
    conn: sqlite3.Connection,
    shop_id: int,
    horizon_days: int | None = None,
    today: date | None = None,
    shop: Shop | None = None,
    hour: int | None = None,
) -> dict[str, Any]:
    """What to buy now and why. With no `horizon_days`, uses how often this shop buys."""
    ref = today or today_ist()
    shop = shop or open_shop(conn, shop_id, ref, hour)
    data, score = shop.data, shop.score
    suggestions = build_suggestions(data, shop.model, horizon_days)
    _save_forecasts(conn, shop_id, ref, suggestions)
    _attach_status(conn, shop_id, ref, suggestions)
    return {
        "model_version": MODEL_VERSION,
        "history_days": data.history_days,
        "recording_days": data.recording_days,
        "ready": data.recording_days >= LEARNING_DAYS,
        "days_to_ready": max(LEARNING_DAYS - data.recording_days, 0),
        "horizon_days": horizon_days or DEFAULT_REVIEW_DAYS.get(data.shop_type, 7),
        "for_tomorrow": data.for_tomorrow,
        # None until there are real sales to test against (never show a made-up score)
        "accuracy_pct": round(max(0.0, 1.0 - score["wape"]) * 100, 1) if score else None,
        "wape": round(score["wape"], 3) if score else None,
        "simple_average_accuracy_pct": round(max(0.0, 1.0 - score["baseline_wape"]) * 100, 1) if score else None,
        "range_hit_rate": score["range_hit_rate"] if score else None,
        "suggestions": suggestions,
        "disclaimer": "Estimates from your own records. They cover stock levels only, never treatment advice.",
    }


def _attach_status(conn: sqlite3.Connection, shop_id: int, ref: date, suggestions: list[dict[str, Any]]) -> None:
    """Link each suggestion to its saved row. A suggestion the owner accepted or ignored today
    stays that way for the rest of the day instead of coming straight back."""
    latest = {
        int(r["product_id"]): r
        for r in conn.execute(
            """SELECT id, product_id, status, acted_on FROM buy_suggestions
               WHERE id IN (SELECT MAX(id) FROM buy_suggestions WHERE shop_id = ? GROUP BY product_id)""",
            (shop_id,),
        )
    }
    for s in suggestions:
        row = latest.get(s["product_id"])
        values = (s["suggested_qty"], s["range_low"], s["range_high"], s["have_qty"], s["reason"])
        if row and row["status"] == "pending":
            conn.execute(
                "UPDATE buy_suggestions SET qty = ?, p10 = ?, p90 = ?, have_qty = ?, reason = ? WHERE id = ?",
                (*values, row["id"]),
            )
            s["suggestion_id"], s["status"] = int(row["id"]), "pending"
        elif row and row["acted_on"] == ref.isoformat():
            s["suggestion_id"], s["status"] = int(row["id"]), row["status"]
        else:
            cur = conn.execute(
                """INSERT INTO buy_suggestions (shop_id, product_id, qty, p10, p90, have_qty, reason, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')""",
                (shop_id, s["product_id"], *values),
            )
            s["suggestion_id"], s["status"] = int(cur.lastrowid), "pending"
