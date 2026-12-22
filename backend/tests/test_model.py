"""The demand model, buying decision and profit plan."""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import db_session, init_db
from app.main import app
from app.schemas import ProductBatchCreate, SaleCreateRequest, SaleLineItem, UnmetRequestCreate, WastageCreate
from app.services.advisor import build_plan, record_plan_action
from app.services.demand_model import (
    ProductSeries, WeatherCondition, best_purchase, fit_shop, monthly_profit_of_habit, quantiles, season_effects, usable_stock,
)
from app.services.forecasting import generate_buy_suggestions, load_shop_data
from app.services.insights import analyze_shop
from app.services.inventory import add_product_batch, record_sale, record_unmet_request, record_wastage
from app.services.categories import insert_default_weather_rules

from tests.conftest import TODAY


def series(values, pid=1, cat="General", censored=None, observed=None, end=TODAY):
    n = len(values)
    return ProductSeries(pid, cat, end - timedelta(days=n), [float(v) for v in values],
                         observed or [True] * n, censored or [False] * n)


def forecast(values, **kw):
    s = series(values, **kw)
    return fit_shop([s], TODAY).forecasts[1]


@pytest.fixture()
def shop():
    """An empty shop; returns (connection, make(type))."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    insert_default_weather_rules(conn)
    conn.execute("INSERT INTO users (id, phone) VALUES (1, 'x')")

    def make(kind: str) -> sqlite3.Connection:
        conn.execute("INSERT INTO shops (id, owner_id, name, type, lat, lng) VALUES (1, 1, 'S', ?, 20, 80)", (kind,))
        return conn

    yield make
    conn.close()


def buy(conn, name, qty, day, cost=20.0, price=30.0, life=300, supplier="S", **kw):
    return add_product_batch(conn, ProductBatchCreate(
        shop_id=1, product_name=name, qty=qty, purchase_price=cost, mrp=price, supplier_name=supplier,
        expiry_date=(day + timedelta(days=life)).isoformat(), shelf_life_days=max(life, 1), **kw), today=day)["product_id"]


def sell(conn, pid, qty, day, price=None):
    record_sale(conn, SaleCreateRequest(shop_id=1, items=[SaleLineItem(product_id=pid, qty=qty, unit_price=price)]), today=day)


def one(conn, pid=None):
    s = generate_buy_suggestions(conn, 1, today=TODAY)["suggestions"]
    return next(x for x in s if pid is None or x["product_id"] == pid)


# ---- Forecast --------------------------------------------------------------------------


def test_steady_sales_are_forecast_correctly():
    rng = random.Random(1)
    fc = forecast([max(0, round(rng.gauss(10, 3))) for _ in range(60)])
    assert fc.mean(7) / 7 == pytest.approx(10, rel=0.12)
    assert fc.quantile(7, 0.1) < 70 < fc.quantile(7, 0.9)


def test_weekday_pattern_and_weekly_day_off_do_not_bias_the_forecast():
    # Closed on Sunday, double on Saturday
    start = TODAY - timedelta(days=70)
    pattern = [10, 10, 10, 10, 10, 20, 0]
    fc = forecast([pattern[(start + timedelta(days=i)).weekday()] for i in range(70)])
    assert fc.mean(7) == pytest.approx(70, rel=0.05)
    by_day = {(TODAY + timedelta(days=i)).weekday(): fc.day(i) for i in range(7)}
    assert by_day[5] > 1.4 * by_day[2] and by_day[6] < 0.35 * by_day[2]


def test_out_of_stock_days_are_not_counted_as_no_demand():
    values = [8] * 20 + [0] * 20 + [8] * 10
    observed = [True] * 20 + [False] * 20 + [True] * 10
    assert forecast(values, observed=observed).mean(7) == pytest.approx(56, rel=0.05)


@pytest.mark.parametrize("stock_level", [16, 20, 24])
def test_sell_out_days_mean_demand_was_higher(stock_level):
    """True demand is 20 a day but only `stock_level` can be sold. Averaged over shops, the
    model must recover the truth, while a plain average stays well below it."""
    model = naive = 0.0
    for seed in range(12):
        rng = random.Random(seed)
        real = [max(0, rng.gauss(20, 4.5)) for _ in range(60)]
        sold = [min(d, stock_level) for d in real]
        naive += sum(sold) / 60 / 12
        model += forecast(sold, censored=[d > stock_level for d in real]).mean(7) / 7 / 12
    assert model == pytest.approx(20, rel=0.08)
    assert abs(model - 20) < abs(naive - 20) + 0.3


def test_one_freak_bulk_order_does_not_distort_the_forecast():
    values = [5, 4, 6, 5, 5, 4, 6] * 8
    calm = forecast(values).mean(7)
    values[-5] = 200
    assert forecast(values).mean(7) < 1.5 * calm


def test_forecast_follows_a_lasting_change():
    fc = forecast([5, 6, 4, 5] * 12 + [12, 13, 11, 12] * 7)
    assert fc.mean(7) / 7 > 9.5
    assert fc.trend_pct is None or fc.trend_pct > 0


def test_random_noise_is_not_reported_as_a_trend():
    false_alarms = 0
    for seed in range(40):
        rng = random.Random(seed)
        false_alarms += forecast([sum(rng.random() < 0.3 for _ in range(10)) for _ in range(60)]).trend_pct is not None
    assert false_alarms <= 3


def test_weather_effect_starts_as_assumption_and_is_learned_from_sales():
    wet = {TODAY - timedelta(days=i) for i in range(2, 120, 5)}
    cond = WeatherCondition("rain", frozenset({"Fever & Pain"}), 1.10, wet.__contains__)
    days = [TODAY - timedelta(days=120 - i) for i in range(120)]
    s = series([30 if d in wet else 15 for d in days], cat="Fever & Pain")
    factor, learned = fit_shop([s], TODAY, [cond]).weather_effects[("rain", "Fever & Pain")]
    assert factor > 1.7 and learned > 0.7
    few = series([5] * 14, cat="Fever & Pain")
    factor, learned = fit_shop([few], TODAY, [cond]).weather_effects[("rain", "Fever & Pain")]
    assert 0.95 < factor < 1.2 and learned < 0.5


def test_time_of_year_is_learned_only_from_real_seasons():
    busy = series([30 if 350 <= 400 - i <= 364 else 10 for i in range(400)], cat="Beverages")
    assert season_effects([busy], TODAY)["Beverages"] > 1.4
    assert season_effects([series([10] * 200, cat="Beverages")], TODAY) == {}
    # Shut for 20 days before this date last year: not a season
    shut = [365 <= 400 - i <= 385 for i in range(400)]
    closed = series([0 if x else 10 for x in shut], cat="A", observed=[not x for x in shut])
    assert season_effects([closed], TODAY).get("A", 1.0) == pytest.approx(1.0, abs=0.05)
    # A second item added about a year ago: not a season either
    old, new = series([10] * 400, pid=1, cat="B"), series([10] * 366, pid=2, cat="B")
    assert season_effects([old, new], TODAY)["B"] == pytest.approx(1.0, abs=0.01)


def test_quantiles_are_ordered_and_centred():
    for mean, var, whole in ((0.4, 0.6, True), (6, 9, True), (90, 200, True), (12.5, 8, False)):
        q = quantiles(mean, var, [0.1, 0.5, 0.9], whole)
        assert 0 <= q[0] <= q[1] <= q[2]
        assert abs(q[1] - mean) <= max(1.0, 0.15 * mean)


# ---- Buying decision -------------------------------------------------------------------


def test_fresh_stock_counts_as_stock():
    """The first model ignored anything expiring within 14 days, so a vendor with a full
    stall was told to buy everything again."""
    fc = forecast([10] * 40)
    full = best_purchase(fc, [(25.0, 3.0)], 40, 20, 4, 1)
    assert full.usable_stock == 25 and full.qty == 0


def test_only_stock_that_can_sell_before_expiry_counts():
    fc = forecast([10] * 40)
    assert usable_stock([(100.0, 1.0)], fc, 7) == pytest.approx(20, rel=0.1)   # today and tomorrow
    assert usable_stock([(100.0, 60.0)], fc, 7) == 100


def test_buys_less_when_it_spoils_and_more_when_profit_is_high():
    rng = random.Random(5)
    fc = forecast([max(0, round(rng.gauss(20, 8))) for _ in range(60)])
    spoils = best_purchase(fc, [], price=24, cost=20, shelf_life=0, cover=1)
    keeps = best_purchase(fc, [], price=24, cost=20, shelf_life=300, cover=1)
    rich = best_purchase(fc, [], price=60, cost=20, shelf_life=0, cover=1)
    assert spoils.qty < keeps.qty and spoils.qty < rich.qty
    assert best_purchase(fc, [], price=30, cost=20, shelf_life=300, cover=7, pack=10).qty % 10 == 0


def test_never_buys_more_than_can_sell_before_expiry():
    for seed in range(20):
        rng = random.Random(seed)
        rate, life = rng.uniform(1, 30), rng.randrange(0, 6)
        fc = forecast([max(0, round(rng.gauss(rate, rate ** 0.5))) for _ in range(50)])
        d = best_purchase(fc, [], rng.uniform(21, 60), 20, life, rng.randrange(1, 8))
        assert 0 <= d.qty <= fc.quantile(life + 1, 0.99) + 1
        assert d.expected_waste <= 0.35 * d.qty + 1


# ---- Reading real records --------------------------------------------------------------


def test_new_shop_gets_no_made_up_numbers(shop):
    conn = shop("vendor")
    pid = buy(conn, "Tamatar", 20, TODAY, life=4)
    s = one(conn, pid)
    assert s["suggested_qty"] == 0 and s["state"] == "learning"
    r = generate_buy_suggestions(conn, 1, today=TODAY)
    assert r["accuracy_pct"] is None and r["ready"] is False
    plan = build_plan(conn, 1, TODAY)
    assert plan["steps"][0]["kind"] == "learning" and plan["gain_per_month"] == 0 and plan["progress"] is None


def test_throwing_away_the_last_stock_starts_an_out_of_stock_period(shop):
    conn = shop("vendor")
    pid = buy(conn, "Palak", 10, TODAY - timedelta(days=5), life=2)
    sell(conn, pid, 6, TODAY - timedelta(days=5))
    record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=4), today=TODAY - timedelta(days=3))
    s = load_shop_data(conn, 1, TODAY).series[0]
    assert s.observed == [True, True, True, False, False]
    assert not any(s.censored)  # leftovers existed, so nobody was turned away


def test_weeks_without_recording_do_not_look_like_no_demand(shop):
    conn = shop("kirana")
    pid = buy(conn, "Atta", 500, TODAY - timedelta(days=60))
    for i in [*range(60, 30, -1), *range(10, 0, -1)]:
        sell(conn, pid, 4, TODAY - timedelta(days=i))
    assert one(conn, pid)["daily_demand"] == pytest.approx(4, rel=0.08)


def test_items_that_never_sold_never_show_missed_profit(shop):
    conn = shop("pharmacy")
    dolo = buy(conn, "Dolo 650", 400, TODAY - timedelta(days=50))
    buy(conn, "Azithral", 6, TODAY - timedelta(days=50), life=10)  # expired, never sold
    for i in range(45, 0, -1):
        sell(conn, dolo, 5, TODAY - timedelta(days=i))
    assert analyze_shop(conn, 1, today=TODAY)["summary"]["profit_missed"] == 0


def test_model_is_reused_during_the_day_and_updates_stock(shop):
    conn = shop("pharmacy")
    pid = buy(conn, "Dolo 650", 300, TODAY - timedelta(days=30))
    for i in range(30, 0, -1):
        sell(conn, pid, 6, TODAY - timedelta(days=i))
    before = one(conn, pid)
    key = conn.execute("SELECT key FROM model_cache WHERE kind = 'model'").fetchone()[0]
    sell(conn, pid, 100, TODAY)
    after = one(conn, pid)
    assert conn.execute("SELECT key FROM model_cache WHERE kind = 'model'").fetchone()[0] == key
    assert after["daily_demand"] == before["daily_demand"] and after["have_qty"] == before["have_qty"] - 100
    assert after["suggested_qty"] > before["suggested_qty"]


def test_accepting_a_suggestion_lasts_for_the_day(shop):
    conn = shop("pharmacy")
    pid = buy(conn, "Dolo 650", 181, TODAY - timedelta(days=30))
    for i in range(30, 0, -1):
        sell(conn, pid, 6, TODAY - timedelta(days=i))
    s = one(conn, pid)
    assert s["suggested_qty"] > 0 and s["status"] == "pending"
    conn.execute("UPDATE buy_suggestions SET status = 'accepted', acted_on = ? WHERE id = ?", (TODAY.isoformat(), s["suggestion_id"]))
    assert one(conn, pid)["status"] == "accepted"
    tomorrow = generate_buy_suggestions(conn, 1, today=TODAY + timedelta(days=1))["suggestions"][0]
    assert tomorrow["status"] == "pending"


def test_quantity_rises_in_steps_not_in_one_jump(shop):
    conn = shop("vendor")
    for i in range(30, 0, -1):  # always sells out of 10 kg
        day = TODAY - timedelta(days=i)
        pid = buy(conn, "Gobhi", 10, day, life=4)
        sell(conn, pid, 10, day)
    assert 10 < one(conn, pid)["suggested_qty"] <= 16


def test_leafy_vegetables_are_cut_not_raised_before_rain(shop):
    """The first model told vendors "buy less" in words and raised the quantity by 45%."""
    conn = shop("vendor")
    for i in range(30, 0, -1):
        day = TODAY - timedelta(days=i)
        pid = buy(conn, "Palak", 30, day, life=2)
        sell(conn, pid, 20 + i % 5, day)
        record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=10 - i % 5), today=day)
    dry = one(conn, pid)["p50_demand"]
    for i in range(-31, 3):
        conn.execute(
            "INSERT INTO weather_daily (location_key, date, temp_min, temp_max, rain_mm, humidity) VALUES ('20.00,80.00', ?, 15, 25, ?, 50)",
            ((TODAY + timedelta(days=i)).isoformat(), 20.0 if i >= 0 else 0.0))
    wet = one(conn, pid)
    assert wet["p50_demand"] < dry and "Rain" in wet["reason"] and "general estimate" in wet["reason"]


# ---- Profit plan -----------------------------------------------------------------------


def steps(conn, today=TODAY):
    return {s["kind"]: s for s in build_plan(conn, 1, today)["steps"]}


def test_plan_says_buy_less_when_stock_is_thrown_away(shop):
    conn = shop("vendor")
    for i in range(30, 0, -1):
        day = TODAY - timedelta(days=i)
        pid = buy(conn, "Palak", 20, day, life=1)
        sell(conn, pid, 9 + i % 3, day)
        record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=11 - i % 3), today=day)
    s = steps(conn)["buy_less"]
    assert "Palak" in s["title"] and s["value_kind"] == "per_month"
    # About 10 of 20 kg a day at Rs 20 is wasted: ~Rs 6,000 a month, and not all is avoidable
    assert 3500 < s["value"] <= 6000


def test_buying_less_often_is_not_mistaken_for_buying_too_much(shop):
    conn = shop("vendor")
    pid = None
    for i in range(30, 0, -1):
        day = TODAY - timedelta(days=i)
        if i % 3 == 0:
            pid = buy(conn, "Pyaz", 31, day, life=20)
        sell(conn, pid, 10, day)
    assert "buy_less" not in steps(conn)


def test_plan_finds_low_prices_cheaper_supplier_and_requested_items(shop):
    conn = shop("pharmacy")
    d = lambda n: TODAY - timedelta(days=n)  # noqa: E731
    a = buy(conn, "Volini", 100, d(40), cost=100, price=120, supplier="Mehta")
    buy(conn, "Volini", 100, d(20), cost=112, price=120, supplier="Gupta")
    b = buy(conn, "Soap", 200, d(40), cost=30, price=28)
    for i in range(30, 0, -1):
        sell(conn, a, 2, d(i))
        sell(conn, b, 3, d(i))
    for i in (2, 5, 9):
        record_unmet_request(conn, UnmetRequestCreate(shop_id=1, item_text=" Crocin "), today=d(i))
    st = steps(conn)
    assert "Mehta" in st["supplier"]["title"] and st["supplier"]["value"] == pytest.approx(12 * 60, rel=0.05)
    assert "Soap" in st["price"]["title"] and "below cost" in st["price"]["title"]
    assert st["price"]["value"] == pytest.approx((33 - 28) * 90, rel=0.05)
    assert "Crocin" in st["requested"]["title"] and st["requested"]["value_kind"] == "none"


def test_done_steps_stay_away_and_return_only_if_the_problem_continues(shop):
    conn = shop("pharmacy")
    b = buy(conn, "Soap", 2000, TODAY - timedelta(days=60), cost=30, price=28)
    for i in range(50, -20, -1):
        sell(conn, b, 3, TODAY - timedelta(days=i))
    assert "price" in steps(conn)
    record_plan_action(conn, 1, "price", [str(b)], "done", TODAY)
    assert "price" not in steps(conn)
    again = steps(conn, TODAY + timedelta(days=15))
    assert again["price"]["came_back"] is True
    record_plan_action(conn, 1, "price", [str(b)], "dismissed", TODAY)
    assert "price" not in steps(conn, TODAY + timedelta(days=15))


def test_guessed_selling_price_is_flagged_until_the_owner_gives_one(shop):
    conn = shop("vendor")
    pid = add_product_batch(conn, ProductBatchCreate(
        shop_id=1, product_name="Aloo", qty=500, purchase_price=10, expiry_date="2027-06-01"), today=TODAY - timedelta(days=30))["product_id"]
    for i in range(25, 0, -1):
        sell(conn, pid, 5, TODAY - timedelta(days=i))
    st = steps(conn)
    assert st["set_price"]["items"][0]["needs_price"] is True
    assert analyze_shop(conn, 1, today=TODAY)["summary"]["guessed_price_pct"] == 100
    sell(conn, pid, 1, TODAY, price=16)
    row = conn.execute("SELECT mrp, price_confirmed FROM products WHERE id = ?", (pid,)).fetchone()
    assert (row["mrp"], row["price_confirmed"]) == (16, 1)
    assert "set_price" not in steps(conn)


def test_progress_compares_equal_periods_and_sees_improvement(shop):
    conn = shop("vendor")
    for i in range(62, 0, -1):
        day = TODAY - timedelta(days=i)
        waste = 8 if i > 30 else 1
        pid = buy(conn, "Palak", 10 + waste, day, life=1)
        sell(conn, pid, 10, day)
        record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=waste), today=day)
    p = build_plan(conn, 1, TODAY)["progress"]
    assert p["days"] == 30 and p["now"]["wasted"] == 600 and p["before"]["wasted"] == 4800
    assert p["now"]["profit"] == 3000 - 600


def test_all_screens_agree_on_stock_that_will_expire(shop):
    conn = shop("kirana")
    pid = buy(conn, "Biscuit", 300, TODAY - timedelta(days=40), life=60)
    for i in range(30, 0, -1):
        sell(conn, pid, 3, TODAY - timedelta(days=i))
    clear = steps(conn)["clear"]
    risk = next(i for i in analyze_shop(conn, 1, today=TODAY)["issues"] if i["type"] == "expiry_risk")
    assert clear["value"] == risk["value"] > 0


def test_every_step_has_hindi_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.seed import seed_database

    with db_session(tmp_path / "d.db") as conn:
        init_db(conn)
        seed_database(conn, TODAY)
        plan = build_plan(conn, 1, TODAY)
        assert len(plan["steps"]) >= 4
        for s in plan["steps"]:
            for text in (s["title_hi"], s["why_hi"], *s["how_hi"]):
                assert any("\u0900" <= ch <= "\u097f" for ch in text), text
        kinds = [s["kind"] for s in plan["steps"]]
        assert kinds[0] == "return"  # certain money with a deadline comes first


# ---- Problems proved by the independent review -----------------------------------------


def steady(conn, name="Dolo", per_day=5, days=60, life=300, **kw):
    pid = buy(conn, name, per_day * days, TODAY - timedelta(days=days), life=life, **kw)
    for i in range(days, 0, -1):
        sell(conn, pid, per_day, TODAY - timedelta(days=i))
    return pid


def expired_leftovers(shop):
    """Sold 5 a day until everything on the shelf expired 20 days ago."""
    conn = shop("pharmacy")
    pid = buy(conn, "Dolo", 220, TODAY - timedelta(days=60), life=40)
    for i in range(60, 20, -1):
        sell(conn, pid, 5, TODAY - timedelta(days=i))
    return conn, pid


@pytest.mark.parametrize("what", ["nothing", "return", "throw away", "restock"])
def test_clearing_expired_stock_does_not_erase_demand(shop, what):
    from app.services.expiry import create_return_claim

    conn, pid = expired_leftovers(shop)
    if what == "return":
        b = conn.execute("SELECT id, supplier_id FROM batches").fetchone()
        create_return_claim(conn, 1, b["supplier_id"], [b["id"]], True)
    elif what == "throw away":
        record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=20, reason="expired"), today=TODAY)
    elif what == "restock":
        buy(conn, "Dolo", 10, TODAY)
    for later in (0, 1, 15):
        s = generate_buy_suggestions(conn, 1, today=TODAY + timedelta(days=later))["suggestions"][0]
        if what == "restock" and later == 15:
            continue  # by then 10 really are unsold
        assert s["daily_demand"] == pytest.approx(5, rel=0.1), (what, later)
        assert "down" not in s["reason"]


def test_an_old_expired_batch_does_not_inflate_a_slow_item(shop):
    conn = shop("pharmacy")
    buy(conn, "Syrup", 2, TODAY - timedelta(days=90), life=30)
    pid = buy(conn, "Syrup", 12, TODAY - timedelta(days=85), life=400)
    other = buy(conn, "Dolo", 900, TODAY - timedelta(days=90))
    for i in range(89, 0, -1):
        sell(conn, other, 5, TODAY - timedelta(days=i))
        if i % 7 == 6:
            sell(conn, pid, 1, TODAY - timedelta(days=i))
    assert one(conn, pid)["daily_demand"] < 0.22


def test_a_loss_maker_is_never_recommended(shop):
    conn = shop("kirana")
    pid = steady(conn, "Atta", cost=50, price=45)
    s = one(conn, pid)
    assert s["suggested_qty"] == 0 and s["state"] == "fix_price"
    st = steps(conn)
    assert "restock" not in st and "price" in st


def test_dismissing_one_item_never_hides_another(shop):
    conn = shop("kirana")
    a = buy(conn, "Rusk", 200, TODAY - timedelta(days=30), life=40)
    for i in range(30, 0, -1):
        sell(conn, a, 1, TODAY - timedelta(days=i))
    clear = steps(conn)["clear"]
    record_plan_action(conn, 1, "clear", clear["item_ids"], "dismissed", TODAY)
    assert "clear" not in steps(conn)
    b = buy(conn, "Paneer", 100, TODAY, life=9)
    after = steps(conn)["clear"]
    assert [i["product_id"] for i in after["items"]] == [b]


def test_todays_sales_are_not_needed_twice(shop):
    conn = shop("kirana")
    pid = buy(conn, "Atta", 610, TODAY - timedelta(days=60))
    for i in range(60, 0, -1):
        sell(conn, pid, 10, TODAY - timedelta(days=i))
    morning = one(conn, pid)["suggested_qty"]
    sell(conn, pid, 10, TODAY)
    # A little less is right (less is still uncertain); the bug asked for 10 more
    assert morning - 6 <= one(conn, pid)["suggested_qty"] <= morning


def test_vendor_in_the_evening_plans_tomorrow(shop):
    conn = shop("vendor")
    off = (TODAY + timedelta(days=1)).weekday()  # closed on the weekday that is tomorrow
    pid = None
    for i in range(42, 0, -1):
        day = TODAY - timedelta(days=i)
        if day.weekday() != off:
            pid = buy(conn, "Palak", 30, day, life=1)
            sell(conn, pid, 30, day)
    evening = generate_buy_suggestions(conn, 1, today=TODAY, hour=20)
    assert evening["for_tomorrow"] is True
    morning = generate_buy_suggestions(conn, 1, today=TODAY, hour=6)
    assert morning["for_tomorrow"] is False
    assert evening["suggestions"][0]["p50_demand"] < 0.35 * morning["suggestions"][0]["p50_demand"]


def test_plan_does_not_say_buy_and_dont_buy_the_same_item(shop):
    conn = shop("pharmacy")
    pid = steady(conn, "Syrup", per_day=3, days=40)
    buy(conn, "Syrup", 12, TODAY - timedelta(days=1), life=2)
    st = steps(conn)
    assert one(conn, pid)["suggested_qty"] > 0 and "clear" in st
    assert not any("Don't buy" in h for h in st["clear"]["how"])


def test_quantity_advice_is_always_a_real_change():
    from evaluation.simulate import START, make_world, new_db, run

    seen = 0
    for seed in range(6):
        w = make_world("kirana", 300 + seed, 40)
        for it in w.items:
            it.base = min(it.base, 3.0)
        conn = new_db(w)
        run(conn, w, 0, 40, "habit", random.Random(seed))
        for s in build_plan(conn, 1, START + timedelta(days=40))["steps"]:
            if s["kind"] in ("buy_less", "buy_more"):
                for i in s["items"]:
                    words = i["detail"].split()
                    new, old = float(words[1]), float(words[-1])
                    assert new < old if s["kind"] == "buy_less" else new > old
                    seen += 1
    assert seen


def test_profit_uses_what_customers_really_pay(shop):
    conn = shop("pharmacy")
    pid = buy(conn, "Dolo", 305, TODAY - timedelta(days=60), cost=28, price=33)
    for i in range(60, 0, -1):
        sell(conn, pid, 5, TODAY - timedelta(days=i), price=29)
    s = one(conn, pid)
    assert 0 < s["expected_profit"] <= 1.05 * s["suggested_qty"]


def test_grocers_and_vendors_are_not_promised_supplier_refunds(shop):
    for kind, window in (("kirana", 0),):
        conn = shop(kind)
        buy(conn, "Milk", 15, TODAY - timedelta(days=20), life=3, supplier="Dairy")
        assert conn.execute("SELECT return_window_days FROM suppliers").fetchone()[0] == window
        assert "return" not in steps(conn)
        assert analyze_shop(conn, 1, today=TODAY)["summary"]["money_lost"] == 300


def test_playing_out_a_habit_counts_spoilage_and_missed_sales():
    fc = forecast([10] * 60)
    low, right, high = (sum(r) / len(r) for r in monthly_profit_of_habit(fc, [5, 10, 20], 1, 30, 20, 0))
    assert right > low and right > high
    assert low == pytest.approx(5 * 10 * 30, rel=0.03)            # sells all 5, Rs 10 each
    assert high == pytest.approx((10 * 10 - 10 * 20) * 30, rel=0.12)  # half is thrown away


def test_a_cost_rise_with_a_price_rise_does_not_block_buying(shop):
    conn = shop("vendor")
    for i in range(35, 0, -1):
        day = TODAY - timedelta(days=i)
        cost, price = (18, 28) if i > 5 else (40, 55)
        pid = buy(conn, "Tamatar", 12, day, cost=cost, price=price, life=3)
        sell(conn, pid, 12, day, price=price)
    s = one(conn, pid)
    assert s["suggested_qty"] > 0 and s["state"] == "buy"


def test_fixing_the_price_unblocks_buying_at_once(shop):
    conn = shop("kirana")
    pid = steady(conn, "Atta", cost=50, price=45)
    assert one(conn, pid)["state"] == "fix_price"
    conn.execute("UPDATE products SET mrp = 60, price_set_on = ? WHERE id = ?", (TODAY.isoformat(), pid))
    assert one(conn, pid)["suggested_qty"] > 0


def test_a_price_cut_below_cost_is_noticed_at_once(shop):
    conn = shop("kirana")
    pid = buy(conn, "Rice", 300, TODAY - timedelta(days=60), cost=22, price=55)
    for i in range(60, 0, -1):
        sell(conn, pid, 5, TODAY - timedelta(days=i), price=20 if i <= 2 else 55)
    assert one(conn, pid)["state"] == "fix_price"


def test_an_item_the_owner_stopped_keeping_is_not_a_growing_loss(shop):
    conn = shop("vendor")
    other = buy(conn, "Aloo", 2000, TODAY - timedelta(days=90), life=300)
    pid = buy(conn, "Aam", 200, TODAY - timedelta(days=90), cost=60, price=80, life=60)
    for i in range(90, 0, -1):
        sell(conn, other, 20, TODAY - timedelta(days=i))
        if i > 50:
            sell(conn, pid, 5, TODAY - timedelta(days=i))
    assert analyze_shop(conn, 1, today=TODAY)["summary"]["profit_missed"] == 0


def test_items_sold_the_day_they_arrive_are_bought_for_one_day(shop):
    conn = shop("kirana")
    for i in range(30, 0, -1):
        day = TODAY - timedelta(days=i)
        pid = buy(conn, "Idli", 14, day, life=0)
        sell(conn, pid, 11 + i % 4, day)
        left = 14 - (11 + i % 4)
        if left:
            record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=left), today=day)
    s = one(conn, pid)
    assert s["cover_days"] == 1 and s["suggested_qty"] <= 16


def test_decimal_kilos_sell_out_cleanly(shop):
    conn = shop("vendor")
    pid = buy(conn, "Adrak", 0.3, TODAY - timedelta(days=2), life=20)
    for _ in range(3):
        sell(conn, pid, 0.1, TODAY - timedelta(days=2))
    pid2 = buy(conn, "Lahsun", 1.1, TODAY - timedelta(days=2), life=20)
    sell(conn, pid2, 0.7, TODAY - timedelta(days=2))
    sell(conn, pid2, 0.4, TODAY - timedelta(days=2))
    assert [r[0] for r in conn.execute("SELECT qty FROM batches")] == [0, 0]
    assert all(s.censored[0] for s in load_shop_data(conn, 1, TODAY).series)


def test_slow_whole_unit_items_bought_about_right_are_left_alone(shop):
    """Sells 1 a day, buys 3 every 3 days: "buy 4" would pile up and spoil."""
    conn = shop("kirana")
    names = [f"Item {n}" for n in range(12)]
    rng = random.Random(9)
    for i in range(42, 0, -1):
        day = TODAY - timedelta(days=i)
        for n in names:
            if i % 3 == 0:
                pid = buy(conn, n, 3, day, life=10)
            else:
                pid = conn.execute("SELECT id FROM products WHERE name = ?", (n,)).fetchone()[0]
            have = conn.execute("SELECT SUM(qty) FROM batches WHERE product_id = ? AND expiry_date >= ?", (pid, day.isoformat())).fetchone()[0] or 0
            want = sum(rng.random() < 0.25 for _ in range(4))
            if min(have, want):
                sell(conn, pid, min(have, want), day)
    assert "buy_more" not in steps(conn)


def test_spoken_total_is_not_saved_as_unit_price(client):
    sid, h = login(client)
    r = client.post("/api/voice/parse", headers=h, json={"transcript": "5 Dolo 650 165 rupaye me becha"}).json()
    assert r["intent"] == "record_sale" and r["extracted"]["purchase_price"] == 33
    r = client.post("/api/voice/parse", headers=h, json={"transcript": "5 Dolo 650 32 rupaye becha"}).json()
    assert r["extracted"]["purchase_price"] == 32
    # A stated rate is never divided, even if it is unusual
    r = client.post("/api/voice/parse", headers=h, json={"transcript": "5 Dolo 650 rate 150 becha"}).json()
    assert r["extracted"]["purchase_price"] == 150
    # The same for purchases: 10 strips for Rs 280 is Rs 28 each
    r = client.post("/api/voice/parse", headers=h, json={"transcript": "Dolo 650, 10 patte, 280 rupaye"}).json()
    assert r["intent"] == "add_stock" and r["extracted"]["purchase_price"] == 28


def test_impossible_quantities_are_rejected(client):
    _, h = login(client)
    r = client.post("/api/inventory/batch", headers={**h, "Content-Type": "application/json"},
                    content='{"product_name": "X", "qty": 1e999, "expiry_date": "2027-01-01"}')
    assert r.status_code == 422


def test_upgrade_from_first_release_keeps_real_data_and_fixes_filled_in_values(tmp_path: Path):
    with db_session(tmp_path / "old.db") as conn:
        init_db(conn)
        conn.execute("ALTER TABLE products DROP COLUMN price_confirmed")
        conn.execute("INSERT INTO users (id, phone) VALUES (1, 'a')")
        conn.execute("INSERT INTO shops (id, owner_id, name, type) VALUES (1, 1, 'V', 'vendor')")
        conn.execute("INSERT INTO suppliers (id, shop_id, name) VALUES (1, 1, 'Mandi')")
        for pid, mrp in ((1, 23.6), (2, 40.0)):
            conn.execute("INSERT INTO products (id, shop_id, name, mrp) VALUES (?, 1, ?, ?)", (pid, f"P{pid}", mrp))
            conn.execute("INSERT INTO batches (product_id, supplier_id, expiry_date, qty, purchase_price) VALUES (?, 1, '2027-01-01', 5, 20)", (pid,))
        init_db(conn)
        assert [r[0] for r in conn.execute("SELECT price_confirmed FROM products ORDER BY id")] == [0, 1]
        assert tuple(conn.execute("SELECT lat, lng FROM shops").fetchone()) == (0, 0)
        assert conn.execute("SELECT return_window_days FROM suppliers").fetchone()[0] == 0
        conn.execute("UPDATE shops SET lat = 26.9124, lng = 75.7873")
        init_db(conn)  # later starts change nothing
        assert conn.execute("SELECT lat FROM shops").fetchone()[0] == 26.9124


# ---- API -------------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STOCKSENSE_DB_PATH", str(tmp_path / "api.db"))
    with TestClient(app) as c:
        yield c


def login(client, phone="9829012345", pin="1234"):
    r = client.post("/api/auth/login", json={"phone": phone, "pin": pin}).json()
    return r["shop_id"], {"Authorization": f"Bearer {r['token']}"}


def test_plan_api_is_private_to_each_shop(client):
    demo, h = login(client)
    r = client.get(f"/api/plan/{demo}", headers=h)
    assert r.status_code == 200 and r.json()["steps"]
    assert client.get(f"/api/plan/{demo}").status_code == 401
    other = client.post("/api/auth/register", json={
        "phone": "9000000009", "pin": "4321", "owner_name": "A", "shop_name": "B", "shop_type": "vendor"}).json()
    h2 = {"Authorization": f"Bearer {other['token']}"}
    assert client.get(f"/api/plan/{demo}", headers=h2).status_code == 403
    assert client.post(f"/api/plan/{demo}/action", headers=h2, json={"kind": "clear", "items": ["1"], "status": "done"}).status_code == 403
    pid = client.get(f"/api/inventory/{demo}", headers=h).json()["items"][0]["product_id"]
    assert client.post(f"/api/products/{pid}/price", headers=h2, json={"price": 5}).status_code == 404
    assert client.post(f"/api/shop/{demo}/location", headers=h2, json={"lat": 1, "lng": 1}).status_code == 403


def test_real_shops_never_see_sample_prices_or_another_citys_weather(client):
    reg = client.post("/api/auth/register", json={
        "phone": "9000000008", "pin": "4321", "owner_name": "A", "shop_name": "B", "shop_type": "vendor"}).json()
    h, sid = {"Authorization": f"Bearer {reg['token']}"}, reg["shop_id"]
    assert client.get("/api/prices", headers=h).json() == {"sample": False, "items": []}
    assert client.get(f"/api/dashboard/{sid}", headers=h).json()["top_prices"] == []
    w = client.get(f"/api/weather/{sid}", headers=h).json()
    assert w["location_known"] is False and w["days"] == [] and w["triggered_tips"] == []
    client.post("/api/inventory/batch", headers=h, json={"product_name": "Tamatar", "qty": 5, "unit": "kg", "purchase_price": 18})
    assert client.get("/api/prices", headers=h).json()["items"][0]["avg"] == 18
    _, demo = login(client)
    assert client.get("/api/prices", headers=demo).json()["sample"] is True


def test_demo_shop_refreshes_itself_when_old(client, monkeypatch):
    import sys

    first, h = login(client)
    later = TODAY + timedelta(days=60)
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and hasattr(module, "today_ist"):
            monkeypatch.setattr(module, "today_ist", lambda: later)
    shop_id, h = login(client)
    dash = client.get(f"/api/dashboard/{shop_id}", headers=h).json()
    assert shop_id != first and dash["actions"]["min_return_days_left"] == 9
