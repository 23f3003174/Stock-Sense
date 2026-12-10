from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import db_session, init_db
from app.main import app
from app.schemas import ProductBatchCreate, SaleCreateRequest, SaleLineItem
from app.seed import seed_database
from app.services.expiry import classify_batch, get_expiry_summary, parse_expiry_date
from app.services.forecasting import generate_buy_suggestions
from app.services.inventory import add_product_batch, record_sale
from app.services.voice_ocr import parse_bill_text, parse_voice_transcript


from contextlib import contextmanager


@contextmanager
def logged_in_client():
    """Test client logged in as the demo shop owner (shop 1)."""
    with TestClient(app) as client:
        res = client.post("/api/auth/login", json={"phone": "+919829012345", "pin": "1234"})
        assert res.status_code == 200, res.text
        client.headers["Authorization"] = f"Bearer {res.json()['token']}"
        yield client


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_stocksaathi.db"
    monkeypatch.setenv("STOCKSAATHI_DB_PATH", str(db_file))
    with db_session(db_file) as conn:
        init_db(conn)
        seed_database(conn, reference_date=date(2026, 12, 10))
    return db_file


def test_parse_expiry_month_only_and_leap_years():
    # Month-only resolves to last day of month
    assert parse_expiry_date("03/2027") == date(2027, 3, 31)
    assert parse_expiry_date("March 2027") == date(2027, 3, 31)
    assert parse_expiry_date("2027-03") == date(2027, 3, 31)
    # Leap year vs non-leap year February
    assert parse_expiry_date("02/2028") == date(2028, 2, 29)
    assert parse_expiry_date("02/2027") == date(2027, 2, 28)


def test_expiry_and_return_window_classification():
    today = date(2026, 12, 10)
    # Expired 78 days ago, 90-day return window -> 12 days left to return
    c_ret = classify_batch(today - timedelta(days=78), 90, today)
    assert c_ret["status"] == "RETURN_NOW"
    assert c_ret["days_to_deadline"] == 12

    # Expired 95 days ago, 90-day return window -> LOST
    c_lost = classify_batch(today - timedelta(days=95), 90, today)
    assert c_lost["status"] == "LOST"

    # Expiring in 22 days -> EXPIRING_SOON
    c_soon = classify_batch(today + timedelta(days=22), 90, today)
    assert c_soon["status"] == "EXPIRING_SOON"

    # Expiring in 84 days -> WATCH
    c_watch = classify_batch(today + timedelta(days=84), 90, today)
    assert c_watch["status"] == "WATCH"


def test_fefo_sale_deduction_and_stock_out_logging(isolated_db: Path):
    with db_session(isolated_db) as conn:
        # Add two batches of a new product with different expiry dates
        b1 = add_product_batch(
            conn,
            ProductBatchCreate(
                shop_id=1,
                product_name="Test Amoxycillin 500",
                category="Tablets",
                unit="strip",
                batch_no="EARLY1",
                expiry_date="2027-01-15",
                qty=3,
                purchase_price=40,
                mrp=55,
            ),
            today=date(2026, 12, 10),
        )
        add_product_batch(
            conn,
            ProductBatchCreate(
                shop_id=1,
                product_name="Test Amoxycillin 500",
                category="Tablets",
                unit="strip",
                batch_no="LATE2",
                expiry_date="2027-09-30",
                qty=5,
                purchase_price=40,
                mrp=55,
            ),
            today=date(2026, 12, 10),
        )

        # Sell 4 strips -> should drain EARLY1 (3) first, then 1 from LATE2
        res = record_sale(
            conn,
            SaleCreateRequest(shop_id=1, items=[SaleLineItem(product_id=b1["product_id"], qty=4)]),
            today=date(2026, 12, 10),
        )
        assert res["deductions"][0]["batch_no"] == "EARLY1"
        assert res["deductions"][0]["deducted_qty"] == 3
        assert res["deductions"][1]["batch_no"] == "LATE2"
        assert res["deductions"][1]["deducted_qty"] == 1
        assert res["stock_outs_triggered"] == []

        # Sell remaining 4 strips -> triggers automatic StockOut logging
        res2 = record_sale(
            conn,
            SaleCreateRequest(shop_id=1, items=[SaleLineItem(product_id=b1["product_id"], qty=4)]),
            today=date(2026, 12, 10),
        )
        assert b1["product_id"] in res2["stock_outs_triggered"]


def test_voice_and_bill_ocr_parsers(isolated_db: Path):
    with db_session(isolated_db) as conn:
        parsed = parse_voice_transcript(
            conn,
            1,
            "Dolo 650, das patte, batch AB123, expiry March 2027, rate 28 rupaye",
        )
        assert parsed["intent"] == "add_stock"
        assert parsed["extracted"]["product_name"] == "Dolo 650"
        assert parsed["extracted"]["qty"] == 10.0
        assert parsed["extracted"]["unit"] == "strip"
        assert parsed["extracted"]["batch_no"] == "AB123"
        assert parsed["extracted"]["expiry_date"] == "2027-03-31"
        assert parsed["extracted"]["purchase_price"] == 28.0
        assert parsed["requires_confirmation"] is True

        sale_parsed = parse_voice_transcript(conn, 1, "2 Dolo 650 becha")
        assert sale_parsed["intent"] == "record_sale"
        assert sale_parsed["extracted"]["qty"] == 2.0

        bill_raw = (
            "GUPTA PHARMA DISTRIBUTORS\n"
            "INV 4471 · 08/12/2026\n"
            "DOLO 650 15S  B:AB123 03/27  10  28.00\n"
            "ORS POWDER    B:OR882 11/27  24  16.50\n"
        )
        bill = parse_bill_text(conn, 1, bill_raw)
        assert bill["invoice_no"] == "4471"
        assert len(bill["items"]) == 2
        assert bill["items"][0]["batch_no"] == "AB123"
        assert bill["items"][1]["qty"] == 24.0


def test_forecasting_shelf_life_cap_and_api_flow(isolated_db: Path):
    with db_session(isolated_db) as conn:
        # Short shelf-life item shouldn't suggest buying more than sellable before expiry
        add_product_batch(
            conn,
            ProductBatchCreate(
                shop_id=1,
                product_name="Fresh Curd Cup",
                category="Dairy",
                unit="cup",
                batch_no="CD01",
                expiry_date="2026-12-28",
                qty=2,
                purchase_price=15,
                shelf_life_days=4,
            ),
            today=date(2026, 12, 10),
        )
        fc = generate_buy_suggestions(conn, 1, horizon_days=7, today=date(2026, 12, 10))
        curd = next(s for s in fc["suggestions"] if s["product_name"] == "Fresh Curd Cup")
        assert curd["suggested_qty"] == 0

    with logged_in_client() as client:
        assert client.get("/health").status_code == 200
        dash = client.get("/api/dashboard/1").json()
        assert dash["actions"]["return_count"] >= 5
        assert dash["stats"]["total_units"] > 0

        exp = client.get("/api/expiry/1").json()
        assert exp["returnable_value"] == 2340.0
        assert exp["lost_value"] == 310.0

        prices = client.get("/api/prices?category=Vegetables").json()
        assert len(prices["items"]) >= 5

        # Voice -> confirm -> add batch flow
        vp = client.post("/api/voice/parse", json={"shop_id": 1, "transcript": "Dolo 650, bees patte, batch XY99, expiry 04/2028, rate 27"}).json()
        assert vp["extracted"]["qty"] == 20.0
        assert vp["extracted"]["batch_no"] == "XY99"

        # Bill parse -> confirm
        bp = client.post("/api/bill/parse", json={
            "shop_id": 1,
            "raw_text": "GUPTA PHARMA\nINV 9001\nDOLO 650 15S B:DL99 05/28 12 27.50",
        }).json()
        assert bp["invoice_no"] == "9001"
        bc = client.post("/api/bill/confirm", json={
            "shop_id": 1,
            "supplier_name": bp["supplier_name"],
            "invoice_no": bp["invoice_no"],
            "items": bp["items"],
        }).json()
        assert bc["added_count"] == 1

        # Weather & forecast & suggestion action
        wt = client.get("/api/weather/1").json()
        assert len(wt["days"]) == 7
        assert len(wt["triggered_tips"]) >= 1

        fc_api = client.get("/api/forecast/1").json()
        first_sug = next(s for s in fc_api["suggestions"] if s["suggested_qty"] > 0)
        act = client.post(f"/api/forecast/suggestion/{first_sug['suggestion_id']}/action", json={"status": "accepted"}).json()
        assert act["status"] == "accepted"

        # Offline sync batch & DPDP export
        sync_res = client.post("/api/sync", json={
            "shop_id": 1,
            "actions": [
                {"client_id": "c1", "action_type": "unmet_request", "payload": {"item_text": "N95 Mask"}}
            ],
        }).json()
        assert sync_res["synced_count"] == 1

        exp_data = client.get("/api/shop/1/export").json()
        assert exp_data["shop"]["name"] == "Sharma Medical Store"
        assert len(exp_data["products"]) >= 13



def test_sync_rolls_back_a_failed_action_without_losing_the_others(isolated_db: Path):
    with logged_in_client() as client:
        before = client.get("/api/inventory/1").json()["items"]
        before_total = sum(i["qty"] for i in before)
        some_pid = before[0]["product_id"]
        stock_of_pid = sum(i["qty"] for i in before if i["product_id"] == some_pid)

        res = client.post("/api/sync", json={
            "shop_id": 1,
            "actions": [
                # Two lines: the first could be deducted, the second is impossible -> whole action fails
                {"client_id": "bad", "action_type": "record_sale", "payload": {
                    "items": [{"product_id": some_pid, "qty": 1}, {"product_id": some_pid, "qty": stock_of_pid + 999}],
                }},
                {"client_id": "ok", "action_type": "unmet_request", "payload": {"item_text": "Zincovit Syrup"}},
            ],
        }).json()
        assert [r["ok"] for r in res["results"]] == [False, True]

        after_total = sum(i["qty"] for i in client.get("/api/inventory/1").json()["items"])
        assert after_total == before_total  # the failed sale left no partial deduction behind


def test_new_owner_registers_and_cannot_see_other_shops(isolated_db: Path):
    with TestClient(app) as client:
        res = client.post("/api/auth/register", json={
            "phone": "99999 00000", "pin": "4321", "owner_name": "Sita", "shop_name": "Sita Sabzi",
            "shop_type": "vendor",
        })
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["shop_id"] != 1
        h = {"Authorization": f"Bearer {body['token']}"}
        # Own shop works, the demo shop is refused
        assert client.get(f"/api/dashboard/{body['shop_id']}", headers=h).status_code == 200
        assert client.get("/api/dashboard/1", headers=h).status_code == 403
        assert client.get("/api/inventory/1", headers=h).status_code == 403
        # Writes always go to the caller's own shop, whatever shop_id the body says
        r = client.post("/api/inventory/batch", headers=h, json={
            "shop_id": 1, "product_name": "Palak", "qty": 10, "unit": "kg", "purchase_price": 20,
        })
        assert r.status_code == 200, r.text
        with db_session(isolated_db) as conn:
            row = conn.execute("SELECT shop_id, category FROM products WHERE name = 'Palak'").fetchone()
            assert row["shop_id"] == body["shop_id"]
            assert row["category"] == "Leafy Vegetables"  # no expiry needed for vegetables
        # No token -> 401; same phone can't register twice; wrong PIN refused
        assert client.get(f"/api/dashboard/{body['shop_id']}").status_code == 401
        assert client.post("/api/auth/register", json={
            "phone": "+919999900000", "pin": "1111", "owner_name": "X", "shop_name": "Y"}).status_code == 409
        assert client.post("/api/auth/login", json={"phone": "9999900000", "pin": "0000"}).status_code == 401
        ok = client.post("/api/auth/login", json={"phone": "9999900000", "pin": "4321"}).json()
        assert ok["shop_id"] == body["shop_id"]


def test_medicine_still_needs_expiry(isolated_db: Path):
    with logged_in_client() as client:
        r = client.post("/api/inventory/batch", json={"product_name": "Dolo 650", "qty": 5, "purchase_price": 20})
        assert r.status_code == 400
        assert "Expiry" in r.json()["detail"]


def test_bill_confirm_rejects_bad_expiry_without_partial_import(isolated_db: Path):
    with logged_in_client() as client:
        before = len(client.get("/api/inventory/1").json()["items"])
        res = client.post("/api/bill/confirm", json={
            "shop_id": 1,
            "supplier_name": "Gupta Pharma Distributors",
            "items": [
                {"product_name": "Good Row", "batch_no": "GR01", "expiry_date": "05/2028", "qty": 5},
                {"product_name": "Bad Row", "batch_no": "BR01", "expiry_date": "someday", "qty": 5},
            ],
        })
        assert res.status_code == 400
        assert len(client.get("/api/inventory/1").json()["items"]) == before


def test_dead_stock_ignores_products_selling_from_a_sold_out_batch(isolated_db: Path):
    today = date(2026, 12, 10)
    with db_session(isolated_db) as conn:
        old = add_product_batch(conn, ProductBatchCreate(
            shop_id=1, product_name="Fast Mover", batch_no="FM01", expiry_date="2027-12", qty=2, purchase_price=10,
        ), today=today)
        add_product_batch(conn, ProductBatchCreate(
            shop_id=1, product_name="Fast Mover", batch_no="FM02", expiry_date="2028-06", qty=5, purchase_price=10,
        ), today=today)
        # Sells out the earlier batch only (FEFO), so the remaining batch has no sales of its own
        record_sale(conn, SaleCreateRequest(shop_id=1, items=[SaleLineItem(product_id=old["product_id"], qty=2)]), today=today)
        from app.services.inventory import get_dead_stock
        dead = get_dead_stock(conn, 1, inactive_days=60, today=today)
        assert all(d["product_name"] != "Fast Mover" for d in dead)


def test_return_claim_only_accepts_this_suppliers_batches(isolated_db: Path):
    with logged_in_client() as client:
        exp = client.get("/api/expiry/1").json()
        groups = exp["return_by_supplier"]
        assert len(groups) >= 2
        a, b = groups[0], groups[1]
        res = client.post("/api/returns", json={
            "shop_id": 1, "supplier_id": a["supplier_id"], "batch_ids": [i["batch_id"] for i in b["items"]],
        })
        assert res.status_code == 400


def test_delete_shop_data_erases_shop_and_owner(isolated_db: Path):
    with logged_in_client() as client:
        assert client.delete("/api/shop/1/data").json()["deleted"] is True
        # The owner and their login sessions are gone too
        assert client.get("/api/shop/1").status_code == 401
    with db_session(isolated_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM products WHERE shop_id = 1").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM suppliers WHERE shop_id = 1").fetchone()[0] == 0


def test_products_are_classified_by_use_not_dosage_form():
    from app.services.categories import classify_product, resolve_category

    assert classify_product("Dolo 650") == "Fever & Pain"
    assert classify_product("Paracetamol 650") == "Fever & Pain"
    assert classify_product("Pan 40") == "Stomach & Digestion"
    assert classify_product("Azithral 500") == "Antibiotics"
    assert classify_product("Benadryl Syrup 100ml") == "Cough & Cold"
    assert classify_product("Cetirizine 10") == "Allergy"
    assert classify_product("ORS Powder") == "ORS & Electrolytes"
    assert classify_product("Odomos Cream") == "Mosquito Repellents"
    assert classify_product("Ivermectin (Vet) 10ml") == "Vet Medicines"
    assert classify_product("Cold drink 750ml") == "Beverages"
    assert classify_product("Front doors") == "General"  # "ors" only matches as a whole word
    assert classify_product("Some Unknown Brand") == "General"
    # An old dosage-form value is replaced; a real choice by the owner is kept
    assert resolve_category("Dolo 650", "Tablets") == "Fever & Pain"
    assert resolve_category("Dolo 650", "Cough & Cold") == "Cough & Cold"
    assert resolve_category("Unknown Gel", "Topicals") == "General"


def test_rain_boosts_fever_medicine_but_not_antacids(isolated_db: Path):
    with db_session(isolated_db) as conn:
        fc = generate_buy_suggestions(conn, 1, horizon_days=7, today=date(2026, 12, 10))
        by_name = {s["product_name"]: s for s in fc["suggestions"]}
        assert "Rain" in by_name["Paracetamol 650"]["reason"]
        assert "Rain" not in by_name["Pan 40"]["reason"]
        assert "Rain" not in by_name["Azithral 500"]["reason"]


def test_existing_database_is_upgraded_to_use_based_categories(isolated_db: Path):
    import json
    from app.services.categories import migrate_to_use_based_categories

    with db_session(isolated_db) as conn:
        # Simulate a database created before this change
        conn.execute("UPDATE products SET category = 'Tablets' WHERE name IN ('Pan 40', 'Dolo 650')")
        conn.execute("UPDATE products SET category = 'Electrolytes' WHERE name = 'ORS Powder'")
        conn.execute("DELETE FROM weather_rules")
        conn.execute(
            "INSERT INTO weather_rules (shop_type, condition, threshold, product_categories, message) "
            "VALUES ('pharmacy', 'rain_or_humidity', 80, ?, 'old rule')",
            (json.dumps(["Electrolytes", "Tablets"]),),
        )
        res = migrate_to_use_based_categories(conn)
        assert res["products_recategorised"] == 3
        assert res["weather_rules_replaced"] > 0
        cats = dict(conn.execute("SELECT name, category FROM products").fetchall())
        assert cats["Pan 40"] == "Stomach & Digestion"
        assert cats["Dolo 650"] == "Fever & Pain"
        assert cats["ORS Powder"] == "ORS & Electrolytes"
        # Running again changes nothing
        assert migrate_to_use_based_categories(conn) == {"products_recategorised": 0, "weather_rules_replaced": 0}


def test_new_product_from_voice_gets_a_use_based_category(isolated_db: Path):
    with logged_in_client() as client:
        vp = client.post("/api/voice/parse", json={
            "shop_id": 1, "transcript": "Crocin Advance, 10 patte, batch CR01, expiry 05/2028, rate 20",
        }).json()
        assert vp["extracted"]["category"] == "Fever & Pain"
        cats = client.get("/api/categories/1").json()
        assert "Fever & Pain" in cats["categories"]


def test_voice_matcher_ignores_quantities_units_and_forms(isolated_db: Path):
    from app.services.voice_ocr import fuzzy_match_product

    with db_session(isolated_db) as conn:
        def match(text):
            m, score = fuzzy_match_product(conn, 1, text)
            return (m["name"] if m else None), score

        # New medicines must not be pre-filled as an existing product
        assert match("Crocin Advance, 10 patte")[0] is None          # was "Cetirizine 10"
        assert match("Ascoril syrup 5 bottle")[0] is None            # was "Benadryl Syrup 100ml"
        # Same brand, different strength: guessed but flagged for checking (< 0.75)
        name, score = match("Pan D 10 patte")
        assert name == "Pan 40" and score < 0.75
        # Real matches still work
        assert match("Dolo 650 2 patte becha")[0] == "Dolo 650"
        assert match("Benadryl syrup 2 bottle")[0] == "Benadryl Syrup 100ml"


def test_loss_analysis_finds_wastage_stockouts_and_returns(isolated_db: Path):
    from app.schemas import UnmetRequestCreate, WastageCreate
    from app.services.insights import analyze_shop
    from app.services.inventory import record_unmet_request, record_wastage

    today = date(2026, 12, 10)
    with db_session(isolated_db) as conn:
        base = analyze_shop(conn, 1, days=30, today=today)
        types = {i["type"]: i for i in base["issues"]}
        # Seeded shop: expired stock inside the return window, and a batch past it
        assert types["returnable"]["value"] > 0 and types["returnable"]["kind"] == "recoverable"
        assert types["expired_lost"]["value"] > 0
        # Expired stock is not counted again as dead stock
        dead_names = {x["name"] for x in types.get("dead_stock", {"items": []})["items"]}
        returnable_names = {x["name"] for x in types["returnable"]["items"]}
        assert not (dead_names & returnable_names)
        assert base["summary"]["revenue"] > 0 and base["summary"]["gross_margin_pct"] is not None

        # Throw away 4 strips of Paracetamol and record that customers asked for Crocin
        pid = conn.execute("SELECT id FROM products WHERE name = 'Paracetamol 650'").fetchone()[0]
        w = record_wastage(conn, WastageCreate(shop_id=1, product_id=pid, qty=4, reason="damaged"), today=today)
        assert w["value"] > 0
        record_unmet_request(conn, UnmetRequestCreate(shop_id=1, item_text="Crocin"))
        after = analyze_shop(conn, 1, days=30, today=today)
        types = {i["type"]: i for i in after["issues"]}
        assert types["wastage"]["value"] == round(w["value"])
        assert after["summary"]["money_lost"] == base["summary"]["money_lost"] + round(w["value"])
        assert any(x["name"] == "Crocin" for x in types["stockouts"]["items"])
        assert after["top_actions"], "owner always gets a first action"


def test_wastage_cannot_exceed_stock_and_api_works(isolated_db: Path):
    with logged_in_client() as client:
        pid = client.get("/api/inventory/1").json()["items"][0]["product_id"]
        assert client.post("/api/wastage", json={"product_id": pid, "qty": 100000}).status_code == 400
        r = client.post("/api/wastage", json={"product_id": pid, "qty": 1, "reason": "spoiled"})
        assert r.status_code == 200, r.text
        assert client.get("/api/wastage/1").json()["total_value"] > 0
        health = client.get("/api/insights/1").json()
        assert any(i["type"] == "wastage" for i in health["issues"])
        assert client.get("/api/dashboard/1").json()["health"]["money_lost"] > 0


def test_vendor_voice_entry_without_expiry(isolated_db: Path):
    with TestClient(app) as client:
        reg = client.post("/api/auth/register", json={
            "phone": "9876500000", "pin": "2468", "owner_name": "Raju", "shop_name": "Raju Sabzi", "shop_type": "vendor",
        }).json()
        h = {"Authorization": f"Bearer {reg['token']}"}
        vp = client.post("/api/voice/parse", headers=h, json={"transcript": "das kilo pyaz 22 rupaye"}).json()
        ex = vp["extracted"]
        assert (ex["product_name"], ex["qty"], ex["unit"], ex["purchase_price"]) == ("pyaz", 10.0, "kg", 22.0)
        assert ex["category"] == "Vegetables" and ex["supplier_name"] == "Mandi"
        r = client.post("/api/inventory/batch", headers=h, json={
            "product_name": ex["product_name"], "category": ex["category"], "qty": ex["qty"], "unit": "kg",
            "purchase_price": ex["purchase_price"], "supplier_name": ex["supplier_name"],
        })
        assert r.status_code == 200, r.text
        sale = client.post("/api/voice/parse", headers=h, json={"transcript": "3 kilo pyaz becha"}).json()
        assert sale["intent"] == "record_sale" and sale["extracted"]["product_name"].lower() == "pyaz"
