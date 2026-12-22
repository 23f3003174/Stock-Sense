"""The profit plan: what should this owner do next, in what order, and what is it worth?

Every step comes from the shop's own records and the demand model. Rules:

- Each rupee is counted once. An item is not listed as "buy less" and "clear it" and "dead".
- Money is labelled for what it is: per month, one time, or cash freed (not profit).
- Certain money (a supplier return) is separated from estimates.
- If there isn't enough data, the plan says so and says what to record. It never invents.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from statistics import median
from typing import Any

from app.clock import today_ist
from app.services.demand_model import ShopModel, monthly_profit_of_habit, play_out
from app.services.expiry import get_expiry_summary
from app.services.forecasting import (
    LEARNING_DAYS,
    Shop,
    ShopData,
    _cache_get,
    _cache_put,
    build_suggestions,
    item_cost,
    item_price,
    item_shelf_life,
    live_batches,
    open_shop,
    unsold_before_expiry,
)

# After the owner acts on a step, how long before it may come back if the problem persists
HIDE_DONE_DAYS = {"return": 3, "clear": 5, "restock": 1}
HIDE_DONE_DEFAULT = 14
HIDE_DISMISSED_DAYS = 30
MAX_STEPS = 7


class Memory:
    """What the owner already did or dismissed, item by item. Dismissing tomatoes must never
    hide mangoes that start spoiling next week."""

    def __init__(self, conn: sqlite3.Connection, shop_id: int, ref: date) -> None:
        self.ref = ref
        self.rows = {
            (r["kind"], r["item"]): (r["status"], date.fromisoformat(r["acted_on"]))
            for r in conn.execute(
                "SELECT kind, item, status, acted_on FROM plan_actions WHERE shop_id = ?", (shop_id,)
            )
        }

    def hidden(self, kind: str, item: Any) -> bool:
        row = self.rows.get((kind, str(item)))
        if row is None:
            return False
        limit = HIDE_DISMISSED_DAYS if row[0] == "dismissed" else HIDE_DONE_DAYS.get(kind, HIDE_DONE_DEFAULT)
        return (self.ref - row[1]).days < limit

    def came_back(self, kind: str, items: list[str]) -> bool:
        return any(self.rows.get((kind, i), ("",))[0] == "done" for i in items)


def _rs(x: float) -> str:
    n = int(round(x))
    s = str(abs(n))
    if len(s) > 3:  # Indian grouping: 1,23,456
        head, tail = s[:-3], s[-3:]
        parts = []
        while head:
            parts.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + "₹" + s


def _price(x: float) -> str:
    """A unit price: keep paise when they matter (₹24.50, not ₹24)."""
    return _rs(x) if abs(x - round(x)) < 0.05 else f"₹{x:.2f}".rstrip("0") if x < 1000 else _rs(x)


def _q(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".") if x < 20 else f"{x:.0f}"


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _in_days(n: int) -> tuple[str, str]:
    if n <= 0:
        return "last day today", "आज आख़िरी दिन"
    return f"expires in {n} day{'s' if n != 1 else ''}", f"{n} दिन में एक्सपायर"


def _sales_by_product(conn: sqlite3.Connection, shop_id: int, a: date, b: date) -> dict[int, dict[str, float]]:
    return {
        int(r["pid"]): {"units": float(r["units"]), "revenue": float(r["revenue"]), "cost": float(r["cost"])}
        for r in conn.execute(
            """SELECT b.product_id AS pid, SUM(si.qty) AS units, SUM(si.qty * si.price) AS revenue,
                      SUM(si.qty * b.purchase_price) AS cost
               FROM sales s JOIN sale_items si ON si.sale_id = s.id JOIN batches b ON b.id = si.batch_id
               WHERE s.shop_id = ? AND s.date >= ? AND s.date <= ? GROUP BY b.product_id""",
            (shop_id, a.isoformat(), b.isoformat()),
        )
    }


def _waste_by_product(conn: sqlite3.Connection, shop_id: int, a: date, b: date) -> dict[int, dict[str, float]]:
    return {
        int(r["pid"]): {"units": float(r["units"]), "value": float(r["value"])}
        for r in conn.execute(
            """SELECT product_id AS pid, SUM(qty) AS units, SUM(value) AS value FROM wastage
               WHERE shop_id = ? AND date >= ? AND date <= ? GROUP BY product_id""",
            (shop_id, a.isoformat(), b.isoformat()),
        )
    }


def build_plan(
    conn: sqlite3.Connection, shop_id: int, today: date | None = None,
    shop: Shop | None = None, hour: int | None = None,
) -> dict[str, Any]:
    ref = today or today_ist()
    shop = shop or open_shop(conn, shop_id, ref, hour)
    data, model = shop.data, shop.model
    memory = Memory(conn, shop_id, ref)
    ready = data.recording_days >= LEARNING_DAYS
    month_ago = ref - timedelta(days=30)
    sales = _sales_by_product(conn, shop_id, month_ago, ref)
    # Days of evidence in the last 30, to turn totals into "per month" for newer shops
    per_month = 30.0 / max(min(data.history_days, 30), 14)

    to_buy = [s for s in build_suggestions(data, model) if s["suggested_qty"] > 0]
    buying = {s["product_id"] for s in to_buy}

    steps: list[dict[str, Any]] = []
    steps += _return_steps(conn, shop_id, data, memory)
    clear, clearing = _clear_step(data, model, memory, buying)
    steps += clear
    habit = _habit_steps(conn, shop_id, data, model, memory, clearing)
    steps += habit
    # An item already in a "buy less / more" step isn't listed again with another number
    covered = {int(i) for s in habit for i in s["item_ids"]}
    steps += _restock_step(data, model, memory, [s for s in to_buy if s["product_id"] not in covered])
    steps += _price_step(data, sales, per_month, memory)
    if data.shop_type != "vendor":  # mandi prices change daily, so comparing them would mislead
        steps += _supplier_step(data, sales, per_month, memory)
    steps += _slow_stock_step(data, model, memory, clearing)
    steps += _requested_step(conn, shop_id, data, ref, memory)
    steps += _data_steps(data, sales, ready)

    for s in steps:
        s["came_back"] = memory.came_back(s["kind"], s["item_ids"])
    steps.sort(key=lambda s: -s.pop("_score"))
    shown = steps[:MAX_STEPS]
    return {
        "ready": ready,
        "days_to_ready": max(LEARNING_DAYS - data.recording_days, 0),
        "recording_days": data.recording_days,
        "steps": shown,
        "gain_per_month": round(sum(s["value"] for s in shown if s["value_kind"] == "per_month")),
        "gain_one_time": round(sum(s["value"] for s in shown if s["value_kind"] == "one_time")),
        "progress": _progress(conn, shop_id, data, model, ref),
    }


def _step(
    key: str, kind: str, title: tuple[str, str], why: tuple[str, str], how: list[tuple[str, str]],
    value: float = 0.0, value_kind: str = "none", certain: bool = False, deadline_days: int | None = None,
    items: list[dict[str, Any]] | None = None, item_ids: list[Any] | None = None,
    screen: str | None = None, score: float | None = None,
) -> dict[str, Any]:
    urgency = 1.0
    if deadline_days is not None:
        urgency = 2.0 if deadline_days <= 3 else 1.6 if deadline_days <= 10 else 1.2
    weight = {"per_month": 1.0, "one_time": 1.0, "protects": 0.6, "cash": 0.25, "none": 0.0}[value_kind]
    return {
        "key": key, "kind": kind,
        "title": title[0], "title_hi": title[1],
        "why": why[0], "why_hi": why[1],
        "how": [h[0] for h in how], "how_hi": [h[1] for h in how],
        "value": round(value), "value_kind": value_kind, "certain": certain,
        "deadline_days": deadline_days, "items": (items or [])[:6],
        "item_ids": [str(i) for i in item_ids or []], "screen": screen,
        "_score": score if score is not None else value * weight * urgency * (1.2 if certain else 1.0),
    }


def _item(name: str, en: str, hi: str, value: float = 0.0, **extra: Any) -> dict[str, Any]:
    return {"name": name, "detail": en, "detail_hi": hi, "value": round(value), **extra}


# ---- Money that can still be claimed ---------------------------------------------------


def _return_steps(conn: sqlite3.Connection, shop_id: int, data: ShopData, memory: Memory) -> list[dict[str, Any]]:
    by_supplier: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for x in get_expiry_summary(conn, shop_id, data.ref)["return_items"]:
        if memory.hidden("return", x["batch_id"]):
            continue
        by_supplier[x["supplier_id"]].append(x)
    out = []
    for sid, rows in by_supplier.items():
        rows.sort(key=lambda x: x["days_to_deadline"])
        total, name, days = sum(float(x["value"]) for x in rows), rows[0]["supplier_name"], rows[0]["days_to_deadline"]
        out.append(_step(
            f"return:{sid}", "return",
            (f"Return expired stock to {name}", f"{name} को एक्सपायर माल वापस करें"),
            (f"{len(rows)} item{'s' if len(rows) != 1 else ''} can still be returned within the return time you set for this supplier. The first closes in {days} day{'s' if days != 1 else ''}.",
             f"इस सप्लायर के लिए आपके डाले वापसी समय में {len(rows)} सामान अभी वापस हो सकते हैं। पहला समय {days} दिन में खत्म होगा।"),
            [("Open Expiry & returns and send the list to the supplier on WhatsApp.",
              "एक्सपायरी और वापसी खोलें और सप्लायर को व्हाट्सएप पर सूची भेजें।"),
             ("Mark them returned once the supplier takes them.", "सप्लायर के लेने पर 'वापस किया' दबाएँ।")],
            total, "one_time", certain=data.shop_type in ("pharmacy", "vet"), deadline_days=days, screen="expiry",
            item_ids=[x["batch_id"] for x in rows],
            items=[_item(x["product_name"], f"{_q(x['qty'])} {x['unit']} · {x['days_to_deadline']} days left",
                         f"{_q(x['qty'])} {x['unit']} · {x['days_to_deadline']} दिन बाकी", x["value"]) for x in rows],
        ))
    return out


# ---- Stock that will not sell in time --------------------------------------------------


def _clear_step(
    data: ShopData, model: ShopModel, memory: Memory, buying: set[int]
) -> tuple[list[dict[str, Any]], set[int]]:
    rows = [r for r in unsold_before_expiry(data, model) if r["value"] >= 20] if data.recording_days >= 5 else []
    clearing = {r["product_id"] for r in rows}
    rows = [r for r in rows if not memory.hidden("clear", _clear_id(r))]
    if sum(r["value"] for r in rows) < 50:
        return [], clearing
    total, soonest = sum(r["value"] for r in rows), min(r["days_left"] for r in rows)
    vendor = data.shop_type == "vendor"
    how = [
        ("Keep these in front and sell them first.", "इन्हें आगे रखें और पहले बेचें।"),
        ("Give a discount now. Any price you get is better than throwing it away.",
         "अभी छूट दें। फेंकने से कोई भी दाम बेहतर है।"),
    ]
    if not clearing & buying:
        how.append(("Don't buy more of these until they are sold.", "बिकने तक इन्हें और न खरीदें।"))
    if not vendor:
        how.insert(2, ("Ask your supplier if they take back near-expiry stock.",
                       "सप्लायर से पूछें कि क्या वे एक्सपायरी के पास वाला माल वापस लेते हैं।"))
    return [_step(
        "clear", "clear",
        (f"Sell {rows[0]['name']} fast" + (f" and {len(rows) - 1} more" if len(rows) > 1 else "") + " before it expires",
         f"{rows[0]['name']}" + (f" और {len(rows) - 1} सामान" if len(rows) > 1 else "") + " एक्सपायरी से पहले जल्दी बेचें"),
        ("At your usual selling speed, this stock will still be on the shelf when it expires.",
         "आपकी सामान्य बिक्री से यह माल एक्सपायरी तक नहीं बिकेगा।"),
        how, total, "one_time", deadline_days=soonest, screen="stock", item_ids=[_clear_id(r) for r in rows],
        items=[_item(
            r["name"], f"About {_q(r['units'])} {r['unit']} extra · {_in_days(r['days_left'])[0]} · sells {_q(r['per_day'])}/day",
            f"लगभग {_q(r['units'])} {r['unit']} ज़्यादा · {_in_days(r['days_left'])[1]} · रोज़ {_q(r['per_day'])} बिकता है",
            r["value"], product_id=r["product_id"]) for r in rows],
    )], clearing


def _clear_id(r: dict[str, Any]) -> str:
    return f"{r['product_id']}@{r['expiry'].isoformat()}"


# ---- Buying the right quantity ---------------------------------------------------------


def _habits(data: ShopData, model: ShopModel) -> list[dict[str, Any]]:
    """Items where buying a different quantity each time would clearly earn more.

    For each item with real waste or real sell-outs last month, plays out the usual quantity
    and several others against the same customers, day by day. A change is only suggested if
    it wins in most of those runs, and its gain can't exceed the money that was really lost.
    """
    out = []
    since = data.ref - timedelta(days=30)
    by_id = {s.product_id: s for s in data.series}
    waste = data.waste_30
    for pid, p in data.products.items():
        fc = model.forecasts.get(pid)
        # Last month's own prices and costs, matched, because this looks at last month
        price, cost = data.month.get(pid, (0.0, 0.0))
        if fc is None or fc.units_sold < 8 or fc.n_observed < LEARNING_DAYS or cost <= 0 or price <= cost:
            continue
        if item_price(data, pid) <= item_cost(data, pid):
            continue  # at today's prices it loses money: the price step handles it
        bought: dict[date, float] = defaultdict(float)
        for b in data.batches[pid]:
            got = date.fromisoformat(b["received_at"][:10])
            if since <= got < data.ref and b["received_qty"]:
                bought[got] += float(b["received_qty"])
        if len(bought) < 4:
            continue
        # This item's own usual quantity at its own buying rhythm
        usual = median(bought.values())
        dates = sorted(bought)
        every = max(round(median((b - a).days for a, b in zip(dates, dates[1:]))), 1)
        per_month = 30.0 / max(min(fc.n_observed + sum(1 for x in fc.lost_recent[-30:] if x > 0), 30), 14)
        wasted = waste.get(pid, 0.0) * per_month
        missed = sum(fc.lost_recent[-30:]) * per_month * (price - cost)
        if max(wasted, missed) < 30:
            continue
        pack = int(p["pack_size"])
        tries = [0.5, 0.6, 0.7, 0.8, 0.9] if wasted >= missed else [1.1, 1.2, 1.3]
        options = sorted({q for q in (_round_buy(usual * f, pack, fc.integer) for f in tries) if abs(q - usual) >= 0.1 * usual})
        # At most 30% more in one step; the next step comes after seeing how it sold
        options = [q for q in options if (q < usual) == (wasted >= missed) and q <= 1.35 * usual]
        # Leftovers of an item that keeps are still there next trip. Buying more than sells per
        # trip, every trip, piles up slowly and spoils weeks later.
        life = item_shelf_life(data, pid)
        if life >= 2 * every:
            options = [q for q in options if q < usual or q <= fc.mean(28) / 28 * every * 1.02]
        if not options:
            continue
        s = by_id[pid]
        last = [c for c, o in zip(s.censored[-30:], s.observed[-30:]) if o]
        # An average week, so a weekend doesn't distort "usual"
        week = [fc.day(7 + i) for i in range(7)]
        flat = replace(fc, daily=week * 4)
        sold_out = sum(last) / len(last) if last else 0.0
        base, *results = monthly_profit_of_habit(flat, [usual, *options], every, price, cost, life, sold_out)
        # One good or bad month must not change a habit that is already about right: the
        # advice must still pay off if real demand is on the unfavourable side of the estimate
        lean = (1 + fc.level_cv) if wasted >= missed else (1 - fc.level_cv)
        unlucky = replace(flat, daily=[x * lean for x in flat.daily])
        hard_base, *hard = monthly_profit_of_habit(unlucky, [usual, *options], every, price, cost, life, sold_out)
        # Also replay the shop's real last weeks: what sold plus what was likely missed
        n = min(len(s.qty), len(fc.lost_recent), 42)
        past = [q + x for q, x in zip(s.qty[-n:], fc.lost_recent[-n:])]

        def replay(q: float) -> float:
            return play_out(past, q, every, price, cost, life, sum(past) / n)

        best = None
        for q, res, worse in zip(options, results, hard):
            if sum(worse) <= sum(hard_base):
                continue
            gains = [b - a for a, b in zip(base, res)]
            mean = min(sum(gains) / len(gains), replay(q) - replay(usual))
            wins = sum(g > 0 for g in gains) / len(gains)
            # One packet more on a purchase of three is a big step, so it needs stronger proof
            big = abs(q - usual) > 0.2 * usual and fc.integer
            if mean >= (60 if big else 30) and wins >= (0.9 if big else 0.75) and (best is None or mean > best[1]):
                best = (q, mean)
        if best:
            q, gain = best
            out.append({
                "product_id": pid, "name": p["name"], "unit": p["unit"], "usual": usual, "target": q,
                "gain": min(gain, wasted if q < usual else missed), "less": q < usual,
            })
    return [h for h in out if h["gain"] >= 30]


def _habit_steps(
    conn: sqlite3.Connection, shop_id: int, data: ShopData, model: ShopModel, memory: Memory, clearing: set[int],
) -> list[dict[str, Any]]:
    if data.recording_days < LEARNING_DAYS:
        return []
    # Uses finished days only, so once a day is enough
    prices = "|".join(f"{pid}:{p['mrp']}:{p['price_confirmed']}" for pid, p in data.products.items())
    key = f"{data.history_key}|{hash_text(prices)}"
    habits = _cache_get(conn, shop_id, "habits", key)
    if habits is None:
        habits = _habits(data, model)
        _cache_put(conn, shop_id, "habits", key, habits)
        conn.commit()  # only this result was written; don't hold the database
    out = []
    for kind, less in (("buy_less", True), ("buy_more", False)):
        rows = [
            h for h in habits
            if h["less"] == less and not memory.hidden(kind, h["product_id"]) and (less or h["product_id"] not in clearing)
        ]
        if not rows:
            continue
        rows.sort(key=lambda h: -h["gain"])
        h = rows[0]
        guess = any(not data.products[r["product_id"]]["price_confirmed"] and r["product_id"] not in data.month for r in rows)
        if less:
            title = (f"Buy less {h['name']}: about {_q(h['target'])} {h['unit']} a time, not {_q(h['usual'])}",
                     f"{h['name']} कम खरीदें: एक बार में लगभग {_q(h['target'])} {h['unit']}, {_q(h['usual'])} नहीं")
            why = ("You are throwing away part of what you buy. These quantities should earn you more, even after a few missed sales.",
                   "आप खरीदे माल का कुछ हिस्सा फेंक रहे हैं। कुछ बिक्री छूटने के बाद भी इन मात्राओं से ज़्यादा कमाई होनी चाहिए।")
            how = [("Use these quantities on your next purchase.", "अगली खरीद में इतनी ही मात्रा लें।"),
                   ("Keep recording wastage so the numbers stay right.", "खराबी लिखते रहें ताकि आँकड़े सही रहें।")]
        else:
            title = (f"Buy a little more {h['name']}: about {_q(h['target'])} {h['unit']} a time, not {_q(h['usual'])}",
                     f"{h['name']} थोड़ा ज़्यादा खरीदें: एक बार में लगभग {_q(h['target'])} {h['unit']}, {_q(h['usual'])} नहीं")
            why = ("These run out and customers go elsewhere. This step up should earn more even if some is left over.",
                   "ये सामान खत्म हो जाते हैं और ग्राहक कहीं और चले जाते हैं। थोड़ा माल बचने पर भी इससे ज़्यादा कमाई होनी चाहिए।")
            how = [("Increase your next purchase to these quantities.", "अगली खरीद इतनी मात्रा तक बढ़ाएँ।"),
                   ("If some is left over, the app will lower it again.", "अगर माल बचता है, तो ऐप मात्रा फिर घटा देगा।")]
        if guess:
            why = (why[0] + " Some selling prices are guesses, so the amount may be off.",
                   why[1] + " कुछ बिक्री भाव अनुमान हैं, इसलिए राशि थोड़ी अलग हो सकती है।")
        out.append(_step(
            kind, kind, title, why, how, sum(r["gain"] for r in rows), "per_month", screen="forecast",
            item_ids=[r["product_id"] for r in rows],
            items=[_item(r["name"], f"Buy {_q(r['target'])} {r['unit']} instead of {_q(r['usual'])}",
                         f"{_q(r['usual'])} की जगह {_q(r['target'])} {r['unit']} लें", r["gain"], product_id=r["product_id"])
                   for r in rows],
        ))
    return out


def _round_buy(x: float, pack: int, whole: bool) -> float:
    """A quantity a person would say: 4.5, 9, 26, 110."""
    if pack > 1:
        return float(max(round(x / pack), 1) * pack)
    if whole and x < 100:
        return float(max(round(x), 1))
    if x < 10:
        return max(round(x * 2) / 2, 0.5)
    return float(round(x)) if x < 100 else float(round(x / 5) * 5)


def _restock_step(
    data: ShopData, model: ShopModel, memory: Memory, to_buy: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Good sellers that will run out before the next purchase."""
    rows = []
    for s in to_buy:
        fc = model.forecasts.get(s["product_id"])
        if s["confidence"] == "low" or fc is None or memory.hidden("restock", s["product_id"]):
            continue
        per_day = fc.mean(7) / 7
        lasts = s["have_qty"] / per_day if per_day > 0 else 99
        if s["expected_profit"] >= 10 and lasts < s["cover_days"] * 0.6:
            rows.append((s, lasts))
    if not rows:
        return []
    rows.sort(key=lambda x: -x[0]["expected_profit"])
    s, lasts = rows[0]
    more = len(rows) - 1

    def when(d: float) -> tuple[str, str]:
        if d < 0.5:
            return "finished or nearly finished", "खत्म या खत्म होने वाला"
        return f"lasts about {round(max(d, 1))} day{'s' if round(max(d, 1)) != 1 else ''}", f"लगभग {round(max(d, 1))} दिन चलेगा"

    return [_step(
        "restock", "restock",
        (f"Buy {s['product_name']}" + (f" and {more} more" if more else "") + (" tomorrow morning" if data.for_tomorrow else " now"),
         f"{s['product_name']}" + (f" और {more} सामान" if more else "") + (" कल सुबह खरीदें" if data.for_tomorrow else " अभी मँगाएँ")),
        ("These sell well and will run out before your next purchase.",
         "ये अच्छा बिकते हैं और अगली खरीद से पहले खत्म हो जाएँगे।"),
        [("Open Buy suggestions, check the quantities and send the list to your supplier.",
          "खरीद सुझाव खोलें, मात्रा देखें और सूची सप्लायर को भेजें।")],
        sum(r["expected_profit"] for r, _ in rows), "protects", deadline_days=1, screen="forecast",
        item_ids=[r["product_id"] for r, _ in rows],
        items=[_item(r["product_name"], f"Buy {_q(r['suggested_qty'])} {r['unit']} · {when(d)[0]}",
                     f"{_q(r['suggested_qty'])} {r['unit']} लें · {when(d)[1]}", r["expected_profit"], product_id=r["product_id"])
               for r, d in rows],
    )]


# ---- Prices ----------------------------------------------------------------------------


def _price_step(data: ShopData, sales: dict, per_month: float, memory: Memory) -> list[dict[str, Any]]:
    rows = []
    for pid, s in sales.items():
        p = data.products.get(pid)
        if p is None or s["units"] < 3 or not p["price_confirmed"] or s["cost"] <= 0 or memory.hidden("price", pid):
            continue
        sell, cost = s["revenue"] / s["units"], s["cost"] / s["units"]
        if sell < cost * 1.03:
            target = cost * 1.10
            rows.append(((target - sell) * s["units"] * per_month, p, sell, cost, target, pid))
    if not rows:
        return []
    rows.sort(key=lambda x: -x[0])
    _, p, sell, cost, _, _ = rows[0]
    losing = sell < cost
    # The app knows what the owner charges, not the MRP printed on the pack
    mrp = ("", "") if data.shop_type == "vendor" else (" if the printed MRP allows", " (अगर छपा MRP इजाज़त दे)")
    return [_step(
        "price", "price",
        (f"{p['name']} sells {'below' if losing else 'at almost'} cost: fix the price",
         f"{p['name']} {'घाटे' if losing else 'लगभग लागत'} पर बिक रहा है: भाव ठीक करें"),
        ("You earn nothing on these. The amount is the gain from selling at 10% over cost, if sales stay the same.",
         "इन पर कोई कमाई नहीं। यह राशि लागत से 10% ऊपर बेचने पर फ़ायदा है, अगर बिक्री उतनी ही रहे।"),
        [("Raise the price." if data.shop_type == "vendor" else "Raise the price, but never above the printed MRP.",
          "भाव बढ़ाएँ।" if data.shop_type == "vendor" else "भाव बढ़ाएँ, पर छपे MRP से ऊपर कभी नहीं।"),
         ("If you can't, ask for a better purchase price or stop keeping the item.",
          "न हो सके तो सस्ता खरीद भाव माँगें या यह सामान रखना बंद करें।")],
        sum(r[0] for r in rows), "per_month", screen="stock", item_ids=[r[5] for r in rows],
        items=[_item(r[1]["name"], f"Selling at {_price(r[2])}, costs {_price(r[3])} · try {_price(r[4])}{mrp[0]}",
                     f"{_price(r[2])} में बेच रहे हैं, लागत {_price(r[3])} · {_price(r[4])} रखें{mrp[1]}", r[0], product_id=r[5]) for r in rows],
    )]


def _supplier_step(data: ShopData, sales: dict, per_month: float, memory: Memory) -> list[dict[str, Any]]:
    since = (data.ref - timedelta(days=120)).isoformat()
    rows = []
    for pid, p in data.products.items():
        latest: dict[int, tuple[str, float]] = {}
        for b in data.batches[pid]:
            if b["supplier_id"] and b["purchase_price"] > 0 and b["received_at"] >= since:
                latest[int(b["supplier_id"])] = (b["received_at"], float(b["purchase_price"]))
        units = sales.get(pid, {}).get("units", 0.0) * per_month
        if len(latest) < 2 or units < 3 or memory.hidden("supplier", pid):
            continue
        now_sid = max(latest, key=lambda k: latest[k][0])
        best_sid = min(latest, key=lambda k: latest[k][1])
        now, best = latest[now_sid][1], latest[best_sid][1]
        if best_sid != now_sid and now > best * 1.03:
            rows.append(((now - best) * units, p, now, best, best_sid, pid))
    rows = [r for r in rows if r[0] >= 20]
    if not rows:
        return []
    names = {i: data.suppliers.get(i, "?") for i in {r[4] for r in rows}}
    rows.sort(key=lambda x: -x[0])
    top = rows[0]
    return [_step(
        "supplier", "supplier",
        (f"Buy {top[1]['name']} from {names[top[4]]}: it is cheaper", f"{top[1]['name']} {names[top[4]]} से खरीदें: सस्ता है"),
        ("You already buy these from more than one supplier, and your last order was at the higher price.",
         "ये सामान आप एक से ज़्यादा सप्लायर से लेते हैं, और पिछली खरीद महँगे भाव पर थी।"),
        [("Check today's price with the cheaper supplier before ordering.", "ऑर्डर से पहले सस्ते सप्लायर का आज का भाव पूछें।"),
         ("Or show this price to your current supplier and ask them to match it.",
          "या मौजूदा सप्लायर को यह भाव दिखाकर उतना ही माँगें।")],
        sum(r[0] for r in rows), "per_month", item_ids=[r[5] for r in rows],
        items=[_item(r[1]["name"], f"{names[r[4]]}: {_price(r[3])} · last paid {_price(r[2])}",
                     f"{names[r[4]]}: {_price(r[3])} · पिछली बार {_price(r[2])}", r[0], product_id=r[5]) for r in rows],
    )]


# ---- Cash stuck in slow stock ----------------------------------------------------------


def _slow_stock_step(data: ShopData, model: ShopModel, memory: Memory, clearing: set[int]) -> list[dict[str, Any]]:
    rows = []
    for pid, p in data.products.items():
        if pid in clearing or memory.hidden("slow", pid) or not data.batches[pid] or data.recording_days < LEARNING_DAYS:
            continue
        age = (data.ref - date.fromisoformat(min(b["received_at"] for b in data.batches[pid])[:10])).days
        newest = (data.ref - date.fromisoformat(max(b["received_at"] for b in data.batches[pid])[:10])).days
        stock = sum(q for q, _ in live_batches(data, pid))
        fc = model.forecasts.get(pid)
        if stock <= 0 or age < 45 or fc is None or fc.n_observed < 30:
            continue
        per_day = fc.mean(28) / 28
        extra = stock - per_day * 60
        value = extra * item_cost(data, pid)
        if value >= 100 and newest >= 14:
            rows.append((value, p, stock, per_day, pid))
    if not rows:
        return []
    rows.sort(key=lambda x: -x[0])
    n = len(rows) - 1

    def lasts(stock: float, d: float) -> tuple[str, str]:
        if d * 365 < stock:
            return "over a year of stock", "एक साल से ज़्यादा का स्टॉक"
        return f"{stock / d:.0f} days of stock", f"{stock / d:.0f} दिन का स्टॉक"

    return [_step(
        "slow", "slow",
        (f"Stop buying {rows[0][1]['name']}" + (f" and {n} more" if n else "") + " for now",
         f"{rows[0][1]['name']}" + (f" और {n} सामान" if n else "") + " अभी खरीदना रोकें"),
        ("You have more than two months of stock. The amount is your cash stuck in it.",
         "आपके पास दो महीने से ज़्यादा का स्टॉक है। यह राशि इसमें फँसा आपका पैसा है।"),
        [("Skip these in your next orders.", "अगले ऑर्डर में इन्हें न लें।"),
         ("Return the extra if the supplier agrees, or sell it with fast-moving items.",
          "सप्लायर माने तो अतिरिक्त माल लौटाएँ, या तेज़ बिकने वाले सामान के साथ बेचें।")],
        sum(r[0] for r in rows), "cash", screen="stock", item_ids=[r[4] for r in rows],
        items=[_item(r[1]["name"], f"{_q(r[2])} {r[1]['unit']} · {lasts(r[2], r[3])[0]}",
                     f"{_q(r[2])} {r[1]['unit']} · {lasts(r[2], r[3])[1]}", r[0], product_id=r[4]) for r in rows],
    )]


def _requested_step(conn: sqlite3.Connection, shop_id: int, data: ShopData, ref: date, memory: Memory) -> list[dict[str, Any]]:
    stocked = {
        p["name"].strip().lower() for pid, p in data.products.items() if live_batches(data, pid)
    }
    rows = [
        (r["item"], r["n"])
        for r in conn.execute(
            """SELECT LOWER(TRIM(item_text)) AS item, COUNT(*) AS n FROM unmet_requests
               WHERE shop_id = ? AND date >= ? GROUP BY item HAVING n >= 3 ORDER BY n DESC LIMIT 5""",
            (shop_id, (ref - timedelta(days=30)).isoformat()),
        )
        if r["item"] not in stocked and not memory.hidden("requested", r["item"])
    ]
    if not rows:
        return []
    return [_step(
        "requested", "requested",
        (f"Try keeping {rows[0][0].title()}", f"{rows[0][0].title()} रखकर देखें"),
        (f"Customers asked for it {rows[0][1]} times this month and you didn't have it.",
         f"इस महीने ग्राहकों ने {rows[0][1]} बार माँगा और आपके पास नहीं था।"),
        [("Start with a small quantity and see if it sells.", "थोड़ी मात्रा से शुरू करें और देखें कि बिकता है या नहीं।")],
        item_ids=[n for n, _ in rows],
        items=[_item(n.title(), f"Asked {c} times", f"{c} बार माँगा") for n, c in rows],
        score=60.0 + 25.0 * rows[0][1],
    )]


# ---- Making the numbers trustworthy ----------------------------------------------------


def _data_steps(data: ShopData, sales: dict, ready: bool) -> list[dict[str, Any]]:
    out = []
    if not ready:
        left = LEARNING_DAYS - data.recording_days
        fresh = data.shop_type == "vendor"
        out.append(_step(
            "learning", "learning",
            (f"Record every sale for {left} more days", f"{left} दिन और हर बिक्री लिखें"),
            ("The app needs about two weeks of your sales before its advice is reliable.",
             "भरोसेमंद सलाह के लिए ऐप को लगभग दो हफ़्ते की बिक्री चाहिए।"),
            [("Record purchases, sales and wastage every day.", "रोज़ खरीद, बिक्री और खराबी लिखें।"),
             ("Until then, buy small: about one day's need of things that spoil." if fresh
              else "Until then, buy small quantities, especially of new items.",
              "तब तक कम खरीदें: जल्दी खराब होने वाला माल एक दिन जितना।" if fresh
              else "तब तक कम मात्रा में खरीदें, खासकर नए सामान।")],
            screen="voice", score=1e9,
        ))
    guess = [(s["revenue"], data.products[pid], pid) for pid, s in sales.items()
             if pid in data.products and not data.products[pid]["price_confirmed"]]
    total = sum(s["revenue"] for s in sales.values())
    if guess and total > 0:
        guess.sort(key=lambda x: -x[0])
        share = sum(g[0] for g in guess) / total
        out.append(_step(
            "set_price", "set_price",
            (f"Enter your selling price for {len(guess)} item{'s' if len(guess) != 1 else ''}", f"{len(guess)} सामान का बिक्री भाव डालें"),
            ("You haven't told the app what you sell these for, so it assumes cost + 18%. Your profit figures are only a guess until you do.",
             "आपने इनका बिक्री भाव नहीं बताया, इसलिए ऐप लागत + 18% मान रहा है। भाव डालने तक मुनाफ़े के आँकड़े अनुमान हैं।"),
            [("Type the real price next to each item below.", "नीचे हर सामान के आगे असली भाव लिखें।")],
            items=[_item(g[1]["name"], f"Now assumed: {_price(g[1]['mrp'])} per {g[1]['unit']}",
                         f"अभी माना गया: {_price(g[1]['mrp'])} प्रति {g[1]['unit']}", product_id=g[2], needs_price=True)
                   for g in guess],
            item_ids=[g[2] for g in guess],
            score=1e8 if share > 0.25 else 150.0,
        ))
    return out


# ---- Owner's response and progress -----------------------------------------------------


def record_plan_action(
    conn: sqlite3.Connection, shop_id: int, kind: str, items: list[str], status: str, today: date | None = None
) -> None:
    conn.executemany(
        """INSERT INTO plan_actions (shop_id, kind, item, status, acted_on) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(shop_id, kind, item) DO UPDATE SET status = excluded.status, acted_on = excluded.acted_on""",
        [(shop_id, kind, str(i)[:120], status, (today or today_ist()).isoformat()) for i in items],
    )


def _progress(
    conn: sqlite3.Connection, shop_id: int, data: ShopData, model: ShopModel, ref: date
) -> dict[str, Any] | None:
    """Is the shop losing less than before? Compares equal, finished periods, and only when
    both were recorded properly."""
    for days in (30, 14):
        end = ref - timedelta(days=1)
        mid, start = end - timedelta(days=days), end - timedelta(days=2 * days)
        if data.first_sale is None or data.first_sale > start + timedelta(days=1):
            continue
        counts = [
            conn.execute(
                "SELECT COUNT(DISTINCT date) FROM sales WHERE shop_id = ? AND date > ? AND date <= ?",
                (shop_id, a.isoformat(), b.isoformat()),
            ).fetchone()[0]
            for a, b in ((mid, end), (start, mid))
        ]
        if min(counts) < days * 0.4 or min(counts) < 0.7 * max(counts):
            continue

        def period(a: date, b: date, offset: int) -> dict[str, int]:
            sold = _sales_by_product(conn, shop_id, a + timedelta(days=1), b)
            thrown = _waste_by_product(conn, shop_id, a + timedelta(days=1), b)
            missed = 0.0
            for pid, fc in model.forecasts.items():
                window = fc.lost_recent[-days:] if offset == 0 else fc.lost_recent[-2 * days:-days]
                margin = max(item_price(data, pid) - item_cost(data, pid), 0.0)
                missed += sum(window) * margin
            revenue = sum(x["revenue"] for x in sold.values())
            profit = revenue - sum(x["cost"] for x in sold.values())
            wasted = sum(x["value"] for x in thrown.values())
            return {"sales": round(revenue), "wasted": round(wasted), "missed": round(missed), "profit": round(profit - wasted)}

        return {"days": days, "now": period(mid, end, 0), "before": period(start, mid, 1)}
    return None
