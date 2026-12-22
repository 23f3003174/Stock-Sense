"""Does the model make a shop more money? Measured on simulated shops.

    uv run python -m evaluation.simulate --shops 12 --seed 1000

Real shop data doesn't exist yet, so shops are simulated with a *known* true demand: weekday
patterns, trends, sudden changes, weather effects, bulk orders and random noise. Each shop
first runs for `warmup` days with an owner buying by habit. Then the same future (same
customers, same days) is replayed under different ways of buying:

    habit      the owner keeps buying as before
    old        the first StockSense model
    new        the current model
    perfect    knows every future customer (the ceiling; impossible in real life)

Everything goes through the app's real database and services, so what is measured is what
owners get. Results are about simulated shops: they show the model is sound and better than
the old one, not how much a particular real shop will earn.
"""

from __future__ import annotations

import argparse
import math
import random
import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.db import init_db
from app.schemas import ProductBatchCreate, SaleCreateRequest, SaleLineItem, WastageCreate
from app.services.categories import insert_default_weather_rules
from app.services.forecasting import build_suggestions, fit, load_shop_data
from app.services.inventory import add_product_batch, record_sale, record_wastage
from evaluation import old_model

START = date(2026, 1, 5)
HOLDING_PER_DAY = 0.02 / 30


@dataclass
class Item:
    name: str
    category: str
    unit: str
    base: float
    cost: float
    price: float
    life: int
    integer: bool
    trend: float
    shift_day: int
    shift: float
    wx: float
    noise: float
    bulk_chance: float
    weekday: list[float]
    habit: float
    pid: int = 0


@dataclass
class World:
    kind: str
    items: list[Item]
    demand: list[list[float]]          # [day][item]
    expected: list[list[float]]        # noise-free demand
    rain: list[bool]
    review: int
    lead: int
    closed_weekday: int | None
    recorded: list[bool]


CATALOG = {
    "vendor": [
        ("Tomato", "Vegetables", 5), ("Onion", "Vegetables", 5), ("Potato", "Vegetables", 5),
        ("Cauliflower", "Vegetables", 5), ("Palak", "Leafy Vegetables", 2), ("Methi", "Leafy Vegetables", 2),
        ("Dhaniya", "Leafy Vegetables", 2), ("Banana", "Fruits", 5), ("Apple", "Fruits", 5),
    ],
    "pharmacy": [
        ("Dolo 650", "Fever & Pain", 500), ("Crocin", "Fever & Pain", 420), ("Cetirizine", "Allergy", 600),
        ("Benadryl", "Cough & Cold", 400), ("ORS", "ORS & Electrolytes", 360), ("Pan 40", "Stomach & Digestion", 500),
        ("Azithral", "Antibiotics", 300), ("Zincovit", "Vitamins & Supplements", 200), ("Odomos", "Mosquito Repellents", 500),
        ("Candid", "Antifungal & Skin", 90), ("Volini", "Muscle & Joint Pain", 300), ("Telma 40", "Diabetes & BP", 400),
    ],
    "kirana": [
        ("Milk", "Dairy", 2), ("Curd", "Dairy", 6), ("Bread", "Snacks & Packaged Food", 4), ("Atta", "Grains", 90),
        ("Toor dal", "Pulses", 180), ("Mustard oil", "Edible Oil", 270), ("Biscuit", "Snacks & Packaged Food", 120),
        ("Cold drink", "Beverages", 90), ("Soap", "Household", 700), ("Paneer", "Dairy", 7),
    ],
}
WET = {"Leafy Vegetables": 0.75, "Fever & Pain": 1.35, "ORS & Electrolytes": 1.25, "Mosquito Repellents": 1.5,
       "Antifungal & Skin": 1.3}


def _draw(rng: random.Random, mean: float, phi: float, integer: bool) -> float:
    if mean <= 0:
        return 0.0
    if integer:
        # Poisson with a gamma-varying rate = negative binomial
        rate = rng.gammavariate(mean / (phi - 1), phi - 1) if phi > 1.01 else mean
        L, k, p = math.exp(-min(rate, 700)), 0, 1.0
        while True:
            p *= rng.random()
            if p <= L:
                return float(k)
            k += 1
    return round(rng.gammavariate(mean / phi, phi) * 2) / 2


def make_world(kind: str, seed: int, days: int) -> World:
    rng = random.Random(seed)
    week = [1.0] * 7
    for d in (5, 6):
        week[d] = rng.uniform(1.0, 1.6)
    week[rng.randrange(5)] *= rng.uniform(0.7, 1.0)
    closed = rng.choice([None, None, 6, 1]) if kind != "vendor" else None
    items = []
    for name, cat, life in CATALOG[kind]:
        integer = kind != "vendor"
        base = math.exp(rng.uniform(math.log(0.3), math.log(9))) if integer else rng.uniform(4, 30)
        if life <= 7 and integer:
            base = rng.uniform(4, 25)
        cost = rng.uniform(12, 60) if kind != "pharmacy" else rng.uniform(15, 160)
        margin = rng.uniform(0.2, 0.7) if kind == "vendor" else rng.uniform(0.05, 0.3)
        wk = [w * rng.uniform(0.85, 1.15) for w in week]
        items.append(Item(
            name=name, category=cat, unit="kg" if kind == "vendor" else "pc", base=base,
            cost=round(cost, 1), price=round(cost * (1 + margin), 1), life=life, integer=integer,
            trend=rng.uniform(-0.004, 0.005) if rng.random() < 0.4 else 0.0,
            shift_day=rng.randrange(days) if rng.random() < 0.25 else -1,
            shift=rng.choice([0.45, 0.6, 1.6, 2.0]),
            wx=WET.get(cat, 1.0) ** rng.uniform(0.0, 1.6),
            noise=rng.uniform(1.0, 2.5) if integer else rng.uniform(0.3, 2.0),
            bulk_chance=0.01 if rng.random() < 0.3 else 0.0,
            weekday=wk, habit=rng.uniform(0.75, 1.7),
        ))
    rain, wet = [], False
    for _ in range(days + 14):
        wet = rng.random() < (0.6 if wet else 0.12)
        rain.append(wet)
    lag = 1 if kind == "vendor" else 3
    demand, expected = [], []
    for t in range(days):
        day = START + timedelta(days=t)
        row, exp = [], []
        for it in items:
            m = it.base * it.weekday[day.weekday()] * math.exp(it.trend * t)
            if 0 <= it.shift_day <= t:
                m *= it.shift
            if any(rain[max(t - i, 0)] for i in range(lag)):
                m *= it.wx
            if day.weekday() == closed:
                m = 0.0
            q = _draw(rng, m, max(it.noise, 1.0) if it.integer else it.noise, it.integer)
            if m > 0 and rng.random() < it.bulk_chance:
                q += round(it.base * rng.uniform(4, 10))
            row.append(q)
            exp.append(m)
        demand.append(row)
        expected.append(exp)
    recorded = [rng.random() > 0.03 for _ in range(days)]
    review = {"vendor": 1, "kirana": 7, "pharmacy": 7}[kind]
    return World(kind, items, demand, expected, rain, review, 0 if kind == "vendor" else 1, closed, recorded)


@dataclass
class Result:
    margin: float = 0.0
    waste: float = 0.0
    holding: float = 0.0
    missed: float = 0.0
    asked: float = 0.0
    served: float = 0.0
    abs_err: float = 0.0
    actual: float = 0.0
    avg_err: float = 0.0
    signed: float = 0.0
    inside: int = 0
    checked: int = 0
    orders: list = field(default_factory=list)

    @property
    def profit(self) -> float:
        return self.margin - self.waste - self.holding


def new_db(w: World) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_db(conn)
    conn.execute("INSERT INTO users (id, phone) VALUES (1, 'sim')")
    conn.execute("INSERT INTO shops (id, owner_id, name, type) VALUES (1, 1, 'Sim', ?)", (w.kind,))
    insert_default_weather_rules(conn)
    for i, r in enumerate(w.rain):
        d = (START + timedelta(days=i)).isoformat()
        conn.execute(
            "INSERT INTO weather_daily (location_key, date, temp_min, temp_max, rain_mm, humidity) VALUES ('26.91,75.79', ?, 18, 30, ?, 55)",
            (d, 12.0 if r else 0.0),
        )
    return conn


def _buy(conn, w: World, it: Item, qty: float, day: date) -> None:
    if qty <= 0:
        return
    res = add_product_batch(conn, ProductBatchCreate(
        shop_id=1, product_name=it.name, category=it.category, unit=it.unit, mrp=it.price, supplier_name="S",
        expiry_date=(day + timedelta(days=it.life - 1)).isoformat(), qty=qty, purchase_price=it.cost,
        shelf_life_days=it.life,
    ), today=day)
    it.pid = res["product_id"]


def _stock(conn, pid: int, day: date) -> float:
    return conn.execute(
        "SELECT COALESCE(SUM(qty),0) FROM batches WHERE product_id = ? AND qty > 0 AND expiry_date >= ?",
        (pid, day.isoformat()),
    ).fetchone()[0]


def _suggest(conn, w: World, day: date, policy: str, t: int, res: Result) -> dict[int, float]:
    if policy == "old":
        horizon = w.review + w.lead
        out = old_model.generate_buy_suggestions(conn, 1, horizon_days=horizon, today=day)["suggestions"]
        return {s["product_id"]: float(s["suggested_qty"]) for s in out}
    data = load_shop_data(conn, 1, day)
    model = fit(data)
    for k, it in enumerate(w.items):
        fc = model.forecasts.get(it.pid)
        if fc and t + 7 <= len(w.demand):
            true = sum(w.demand[t + i][k] for i in range(7))
            res.abs_err += abs(true - fc.mean(7))
            res.actual += true
            res.signed += fc.mean(7) - true
            s = next(x for x in data.series if x.product_id == it.pid)
            res.avg_err += abs(true - sum(s.qty[-30:]) / max(len(s.qty[-30:]), 1) * 7)
            if fc.mean(7) > 0.5:
                res.checked += 1
                res.inside += fc.quantile(7, 0.1) <= true <= fc.quantile(7, 0.9)
    return {s["product_id"]: float(s["suggested_qty"]) for s in build_suggestions(data, model)}


def run(conn, w: World, start: int, end: int, policy: str, rng: random.Random) -> Result:
    res = Result()
    pending: list[tuple[int, Item, float]] = []
    for t in range(start, end):
        day = START + timedelta(days=t)
        # 1. Throw away what spoiled
        for it in w.items:
            if not it.pid:
                continue
            bad = conn.execute(
                "SELECT COALESCE(SUM(qty),0) FROM batches WHERE product_id = ? AND qty > 0 AND expiry_date < ?",
                (it.pid, day.isoformat()),
            ).fetchone()[0]
            if bad > 0:
                record_wastage(conn, WastageCreate(shop_id=1, product_id=it.pid, qty=bad), today=day)
                res.waste += bad * it.cost
        # 2. Deliveries, then ordering
        for due, it, q in [p for p in pending if p[0] <= t]:
            _buy(conn, w, it, q, day)
        pending = [p for p in pending if p[0] > t]
        order_day = (t - start) % w.review == 0 and day.weekday() != w.closed_weekday
        sugg = None
        if policy in ("old", "new") and (order_day or w.kind == "kirana"):
            sugg = _suggest(conn, w, day, policy, t, res)
        for k, it in enumerate(w.items):
            fresh = it.life <= 7
            if not (order_day or (fresh and day.weekday() != w.closed_weekday)):
                continue
            cover = 1 if fresh and w.kind != "vendor" else (w.review + (0 if fresh else w.lead))
            have = _stock(conn, it.pid, day) if it.pid else 0.0
            if policy == "habit" or not it.pid:
                target = it.base * cover * it.habit * rng.uniform(0.8, 1.2)
                q = max(target - have, 0.0)
                q = math.ceil(q) if it.integer else round(q * 2) / 2
            elif policy == "perfect":
                need = sum(w.demand[t + i][k] for i in range(cover) if t + i < len(w.demand))
                q = max(need - have, 0.0)
            else:
                q = sugg.get(it.pid, 0.0)
            if q > 0:
                if w.lead and not fresh and policy != "perfect":
                    if not any(p[1] is it for p in pending):
                        pending.append((t + w.lead, it, q))
                else:
                    _buy(conn, w, it, q, day)
        # 3. Customers
        for k, it in enumerate(w.items):
            want = w.demand[t][k]
            if want <= 0 or not it.pid:
                continue
            sold = min(want, _stock(conn, it.pid, day))
            res.asked += want * (it.price - it.cost)
            res.served += sold * (it.price - it.cost)
            res.margin += sold * (it.price - it.cost)
            res.missed += (want - sold) * (it.price - it.cost)
            if sold > 0 and (w.recorded[t] or policy != "habit"):
                record_sale(conn, SaleCreateRequest(shop_id=1, items=[SaleLineItem(product_id=it.pid, qty=sold, unit_price=it.price)]), today=day)
            elif sold > 0:
                # Sold but forgotten in the app: stock goes down with no sale recorded
                left = sold
                for b in conn.execute("SELECT id, qty FROM batches WHERE product_id = ? AND qty > 0 ORDER BY expiry_date", (it.pid,)).fetchall():
                    take = min(left, b["qty"])
                    conn.execute("UPDATE batches SET qty = qty - ? WHERE id = ?", (take, b["id"]))
                    left -= take
            res.holding += _stock(conn, it.pid, day) * it.cost * HOLDING_PER_DAY
    return res


def compare(kind: str, seed: int, warmup: int, horizon: int, policies: list[str]) -> dict[str, Result]:
    w = make_world(kind, seed, warmup + horizon)
    base = new_db(w)
    run(base, w, 0, warmup, "habit", random.Random(seed + 1))
    out = {}
    for p in policies:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        base.commit()
        base.backup(conn)
        out[p] = run(conn, w, warmup, warmup + horizon, p, random.Random(seed + 2))
        conn.close()
    base.close()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shops", type=int, default=6, help="shops per type")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--warmup", type=int, default=60)
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--kinds", default="vendor,kirana,pharmacy")
    args = ap.parse_args()
    policies = ["habit", "old", "new", "perfect"]
    for kind in args.kinds.split(","):
        rows = [compare(kind, args.seed + i, args.warmup, args.days, policies) for i in range(args.shops)]
        print(f"\n{kind}: {args.shops} shops, {args.warmup} days of history, {args.days} days measured")
        print(f"{'':9}{'profit/mo':>10}{'waste/mo':>10}{'missed/mo':>10}{'demand met':>11}{'vs habit':>10}")
        for p in policies:
            k = 30 / args.days / args.shops
            prof = sum(r[p].profit for r in rows)
            habit = sum(r["habit"].profit for r in rows)
            print(f"{p:9}{prof * k:10.0f}{sum(r[p].waste for r in rows) * k:10.0f}{sum(r[p].missed for r in rows) * k:10.0f}"
                  f"{sum(r[p].served for r in rows) / sum(r[p].asked for r in rows):11.0%}{prof / habit - 1:+10.0%}")
        n = [r["new"] for r in rows]
        wins = sum(r["new"].profit > r["old"].profit for r in rows)
        wins_h = sum(r["new"].profit > r["habit"].profit for r in rows)
        print(f"new beats old in {wins}/{len(rows)} shops, beats habit in {wins_h}/{len(rows)}; "
              f"7-day error {sum(x.abs_err for x in n) / max(sum(x.actual for x in n), 1):.1%} "
              f"(plain 30-day average {sum(x.avg_err for x in n) / max(sum(x.actual for x in n), 1):.1%}, "
              f"bias {sum(x.signed for x in n) / max(sum(x.actual for x in n), 1):+.1%}); "
              f"80% range right {sum(x.inside for x in n) / max(sum(x.checked for x in n), 1):.0%} of the time")
        if len(rows) > 2:
            gains = [r["new"].profit / r["habit"].profit - 1 for r in rows if r["habit"].profit > 0]
            print(f"gain vs habit per shop: worst {min(gains):+.0%}, median {statistics.median(gains):+.0%}, best {max(gains):+.0%}")


if __name__ == "__main__":
    main()
