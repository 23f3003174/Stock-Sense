"""Are the plan's rupee claims true? For "buy more" and "buy less", compares the claimed gain
with what really happens to a shop (known true demand) that follows the advice every trip.

    uv run python -m evaluation.claims
"""

from __future__ import annotations

import random
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta

from app.db import init_db
from app.schemas import ProductBatchCreate, SaleCreateRequest, SaleLineItem, WastageCreate
from app.services.advisor import build_plan
from app.services.inventory import add_product_batch, record_sale, record_wastage

TODAY = date(2026, 12, 10)
COST = 20.0


def _follow(true: float, noise: float, q: float, life: int, price: float, seed: int, days: int = 600) -> float:
    """Real monthly profit of buying `q` every day, over a long time."""
    rng, shelf, profit = random.Random(seed), [], 0.0
    for t in range(days):
        while shelf and shelf[0][1] < t:
            profit -= shelf.pop(0)[0] * COST
        shelf.append([q, t + life])
        want = rng.gammavariate(true / noise, noise)
        while want > 0 and shelf:
            take = min(want, shelf[0][0])
            shelf[0][0] -= take
            want -= take
            profit += take * (price - COST)
            if shelf[0][0] <= 1e-9:
                shelf.pop(0)
    return profit * 30 / days


def one(job):
    ratio, markup, life, seed = job
    usual, noise = 16.0, 1.2
    true, price = usual * ratio, round(COST * (1 + markup), 1)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_db(conn)
    conn.execute("INSERT INTO users (id, phone) VALUES (1, 'x')")
    conn.execute("INSERT INTO shops (id, owner_id, name, type, lat, lng) VALUES (1, 1, 'S', 'vendor', 0, 0)")
    rng = random.Random(seed)
    pid = None
    for i in range(35, 0, -1):
        day = TODAY - timedelta(days=i)
        if pid:
            bad = conn.execute("SELECT COALESCE(SUM(qty),0) FROM batches WHERE expiry_date < ?", (day.isoformat(),)).fetchone()[0]
            if bad > 0:
                record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=bad), today=day)
        pid = add_product_batch(conn, ProductBatchCreate(
            shop_id=1, product_name="Item", qty=usual, purchase_price=COST, mrp=price, unit="kg",
            expiry_date=(day + timedelta(days=life)).isoformat()), today=day)["product_id"]
        have = conn.execute("SELECT SUM(qty) FROM batches WHERE qty > 0").fetchone()[0]
        sold = min(have, round(rng.gammavariate(true / noise, noise), 1))
        if sold > 0:
            record_sale(conn, SaleCreateRequest(shop_id=1, items=[SaleLineItem(product_id=pid, qty=sold)]), today=day)
    for s in build_plan(conn, 1, TODAY)["steps"]:
        if s["kind"] in ("buy_less", "buy_more"):
            q = float(s["items"][0]["detail"].split()[1])
            real = _follow(true, noise, q, life, price, seed + 1) - _follow(true, noise, usual, life, price, seed + 1)
            return ratio, markup, life, s["kind"], s["value"], real
    return ratio, markup, life, None, 0, 0.0


def main() -> None:
    cases = [(r, m, life) for r in (0.5, 0.8, 1.0, 1.3, 2.0) for m, life in ((0.5, 1), (0.25, 2), (0.18, 4), (0.36, 20))]
    jobs = [(*c, seed) for c in cases for seed in range(10)]
    with ProcessPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(one, jobs, chunksize=5))
    print("Usual purchase 16 kg a day. Demand = true demand compared with that. 10 shops per line.\n")
    print(f"{'demand':>7}{'markup':>8}{'life':>6}{'advised':>9}{'claimed/mo':>12}{'real/mo':>9}{'lost money':>12}")
    claimed = real = bad = n = 0
    for c in cases:
        got = [r for r in rows if r[:3] == c and r[3]]
        cl, re = sum(r[4] for r in got), sum(r[5] for r in got)
        lost = sum(r[5] < 0 for r in got)
        claimed, real, bad, n = claimed + cl, real + re, bad + lost, n + len(got)
        k = max(len(got), 1)
        print(f"{c[0]:7.0%}{c[1]:8.0%}{c[2]:6}{len(got):9}{cl / k:12.0f}{re / k:9.0f}{lost:12}")
    print(f"\nAll advice: claimed {claimed:.0f}, real {real:.0f} ({real / claimed:.0%} of the claim); {bad} of {n} lost money")


if __name__ == "__main__":
    main()
