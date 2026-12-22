from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, timedelta

from app.clock import today_ist
from app.auth import hash_pin
from app.services.categories import insert_default_weather_rules

# Demo shop login: phone 98290 12345, PIN 1234. Real owners create their own shop.
DEMO_PIN = "1234"
DEMO_PHONE = "+919829012345"
# A point in the open sea, so the demo's sample weather can never be a real shop's weather
DEMO_LOCATION = (0.01, 0.01)
DEMO_LOCATION_KEY = "0.01,0.01"
SAMPLE_SOURCE = "Sample data"


def ensure_demo_pin(conn: sqlite3.Connection) -> None:
    """Databases created before PIN login: give the demo owner the demo PIN so it can log in."""
    conn.execute(
        "UPDATE users SET pin_hash = ? WHERE phone = ? AND pin_hash = ''",
        (hash_pin(DEMO_PIN), DEMO_PHONE),
    )


def is_demo_shop(conn: sqlite3.Connection, shop_id: int) -> bool:
    row = conn.execute(
        "SELECT u.phone FROM shops s JOIN users u ON u.id = s.owner_id WHERE s.id = ?", (shop_id,)
    ).fetchone()
    return bool(row) and row["phone"] == DEMO_PHONE


def refresh_demo_if_stale(conn: sqlite3.Connection, today: date | None = None, max_age_days: int = 2) -> None:
    """Rebuild the demo shop when its sample data is a few days old. Otherwise its return
    deadlines pass and its sales stop, and the demo no longer shows what the app does."""
    ref = today or today_ist()
    row = conn.execute(
        """SELECT s.id, u.id AS user_id, (SELECT MAX(date) FROM demo_seed) AS seeded
           FROM shops s JOIN users u ON u.id = s.owner_id WHERE u.phone = ?""",
        (DEMO_PHONE,),
    ).fetchone()
    if row is None or (row["seeded"] and (ref - date.fromisoformat(row["seeded"])).days <= max_age_days):
        return
    conn.execute("DELETE FROM shops WHERE id = ?", (row["id"],))
    # The first version labelled its sample prices with official names; remove those too
    conn.execute(
        "DELETE FROM price_points WHERE source IN (?, 'Agmarknet', 'e-NAM', 'Consumer Affairs')", (SAMPLE_SOURCE,)
    )
    conn.execute("DELETE FROM weather_daily WHERE location_key = ?", (DEMO_LOCATION_KEY,))
    _seed_demo_shop(conn, int(row["user_id"]), ref)


def seed_database(conn: sqlite3.Connection, reference_date: date | None = None) -> None:
    """Add the weather rules and a realistic demo pharmacy to an empty database."""
    if conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0] > 0:
        return
    today = reference_date or today_ist()
    if conn.execute("SELECT COUNT(*) FROM weather_rules").fetchone()[0] == 0:
        insert_default_weather_rules(conn)
    consent = json.dumps({"shared_model": True, "analytics": True, "accepted_at": today.isoformat()})
    cur = conn.execute(
        "INSERT INTO users (phone, name, language, consent_flags, pin_hash) VALUES (?, ?, ?, ?, ?)",
        (DEMO_PHONE, "Ramesh Sharma", "hi", consent, hash_pin(DEMO_PIN)),
    )
    _seed_demo_shop(conn, int(cur.lastrowid), today)
    conn.commit()


def _seed_demo_shop(conn: sqlite3.Connection, user_id: int, today: date) -> None:
    cur = conn.execute(
        "INSERT INTO shops (owner_id, name, type, lat, lng, address) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, "Sharma Medical Store", "pharmacy", *DEMO_LOCATION, "Sector 12, Jaipur, Rajasthan"),
    )
    shop_id = cur.lastrowid

    # 2. Suppliers with configurable return windows
    suppliers_data = [
        (shop_id, "Gupta Pharma Distributors", "+919829055111", 90),
        (shop_id, "Mehta Distributors", "+919829066222", 90),
        (shop_id, "Jaipur Vet & Agro", "+919829077333", 60),
    ]
    supplier_ids: dict[str, int] = {}
    for s in suppliers_data:
        c = conn.execute(
            "INSERT INTO suppliers (shop_id, name, phone, return_window_days) VALUES (?, ?, ?, ?)",
            s,
        )
        supplier_ids[s[1]] = c.lastrowid

    # 3. Products
    products_spec = [
        ("Azithral 500", "Antibiotics", "strip", "8901234500011", 132.0, 730, 5),
        ("Benadryl Syrup 100ml", "Cough & Cold", "bottle", "8901234500028", 155.0, 730, 3),
        ("Dolo 650", "Fever & Pain", "strip", "8901234500035", 33.0, 730, 10),
        ("Pan 40", "Stomach & Digestion", "strip", "8901234500042", 165.0, 730, 5),
        ("ORS Powder", "ORS & Electrolytes", "sachet", "8901234500059", 21.0, 540, 12),
        ("Ivermectin (Vet) 10ml", "Vet Medicines", "vial", "8901234500066", 95.0, 365, 2),
        ("Cetirizine 10", "Allergy", "strip", "8901234500073", 22.0, 730, 10),
        ("Zincovit", "Vitamins & Supplements", "strip", "8901234500080", 110.0, 730, 5),
        ("Volini Gel 30g", "Muscle & Joint Pain", "tube", "8901234500097", 130.0, 730, 3),
        ("Meftal Spas", "Stomach & Digestion", "strip", "8901234500103", 52.0, 730, 5),
        ("Paracetamol 650", "Fever & Pain", "strip", "8901234500110", 30.0, 730, 10),
        ("Cough syrup 100ml", "Cough & Cold", "bottle", "8901234500127", 115.0, 540, 3),
        ("Mosquito repellent", "Mosquito Repellents", "tube", "8901234500134", 88.0, 730, 6),
    ]
    product_ids: dict[str, int] = {}
    for p in products_spec:
        c = conn.execute(
            """INSERT INTO products
               (shop_id, name, category, unit, barcode, mrp, shelf_life_days, pack_size)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (shop_id, *p),
        )
        product_ids[p[0]] = c.lastrowid

    # 4. Batches — relative to today so every expiry & return state is shown
    # Return window for Gupta & Mehta = 90 days.
    # Expired 78 days ago -> 12 days left to return.
    # Expired 50 days ago -> 40 days left to return.
    # Expired 96 days ago -> missed return window (LOST ₹310).
    batches_spec = [
        ("Azithral 500", "Gupta Pharma Distributors", "AZ771", today - timedelta(days=78), 6, 118.0),
        ("Benadryl Syrup 100ml", "Gupta Pharma Distributors", "BN220", today - timedelta(days=50), 4, 140.0),
        ("Zincovit", "Mehta Distributors", "ZN118", today - timedelta(days=72), 5, 105.0),
        ("Volini Gel 30g", "Mehta Distributors", "VG44", today - timedelta(days=35), 3, 109.0),
        ("Meftal Spas", "Gupta Pharma Distributors", "MS09", today - timedelta(days=81), 5, 44.0),
        # One missed-window item (LOST ₹310)
        ("Cough syrup 100ml", "Gupta Pharma Distributors", "CS01", today - timedelta(days=96), 4, 77.5),
        # Expiring within 30 days (🟠)
        ("Pan 40", "Gupta Pharma Distributors", "PN501", today + timedelta(days=22), 8, 138.0),
        ("Ivermectin (Vet) 10ml", "Jaipur Vet & Agro", "IV310", today + timedelta(days=23), 3, 76.0),
        # Watch 31-90 days (🟡)
        ("Dolo 650", "Gupta Pharma Distributors", "AB123", today + timedelta(days=84), 10, 28.0),
        # Safe >90 days (🟢)
        ("ORS Powder", "Gupta Pharma Distributors", "OR882", today + timedelta(days=330), 24, 16.5),
        ("Cetirizine 10", "Mehta Distributors", "CT55", today + timedelta(days=400), 20, 16.0),
        ("Paracetamol 650", "Gupta Pharma Distributors", "PC65", today + timedelta(days=280), 12, 24.0),
        ("Cough syrup 100ml", "Gupta Pharma Distributors", "CS99", today + timedelta(days=310), 6, 88.0),
        ("Mosquito repellent", "Mehta Distributors", "MR14", today + timedelta(days=380), 12, 68.0),
    ]
    batch_ids: dict[str, int] = {}
    for pname, sname, bno, exp, qty, price in batches_spec:
        c = conn.execute(
            """INSERT INTO batches
               (product_id, supplier_id, batch_no, expiry_date, qty, purchase_price, received_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                product_ids[pname],
                supplier_ids[sname],
                bno,
                exp.isoformat(),
                qty,
                price,
                (today - timedelta(days=120)).isoformat(),
            ),
        )
        batch_ids[bno] = c.lastrowid

    # 5. Two months of daily sales
    sale_profiles = [
        ("OR882", 3.5, 21.0),
        ("PC65", 3.0, 30.0),
        ("CS99", 0.9, 115.0),
        ("MR14", 0.7, 88.0),
        ("PN501", 1.1, 165.0),
        ("AB123", 1.5, 33.0),
        ("CT55", 1.8, 22.0),
        ("IV310", 0.15, 95.0),
    ]
    # A fixed random seed: varied like real sales, but the same demo every time
    rng = random.Random(7)
    for day_offset in range(60, 0, -1):
        day = today - timedelta(days=day_offset)
        cur = conn.execute("INSERT INTO sales (shop_id, date, total) VALUES (?, ?, 0)", (shop_id, day.isoformat()))
        busy = {5: 1.25, 6: 0.6}.get(day.weekday(), 1.0)  # busier Saturdays, half-day Sundays
        total = 0.0
        for bno, avg_daily, price in sale_profiles:
            mean = avg_daily * busy
            # Poisson: count arrivals until one unit of time has passed
            qty, t = 0, rng.expovariate(1.0)
            while t < mean:
                qty += 1
                t += rng.expovariate(1.0)
            if qty:
                conn.execute(
                    "INSERT INTO sale_items (sale_id, batch_id, qty, price) VALUES (?, ?, ?, ?)",
                    (cur.lastrowid, batch_ids[bno], qty, price),
                )
                total += qty * price
        conn.execute("UPDATE sales SET total = ? WHERE id = ?", (round(total, 2), cur.lastrowid))

    # 6. Older, sold-out deliveries of Dolo from both distributors, at different prices
    for supplier, days_ago, qty, price in (
        ("Mehta Distributors", 75, 60, 24.5), ("Gupta Pharma Distributors", 40, 60, 28.0),
    ):
        day = (today - timedelta(days=days_ago)).isoformat()
        b = conn.execute(
            """INSERT INTO batches (product_id, supplier_id, batch_no, expiry_date, qty, purchase_price, received_at)
               VALUES (?, ?, ?, ?, 0, ?, ?)""",
            (product_ids["Dolo 650"], supplier_ids[supplier], f"DL{days_ago}",
             (today + timedelta(days=300)).isoformat(), price, day),
        )
        pu = conn.execute(
            "INSERT INTO purchases (shop_id, supplier_id, date, total) VALUES (?, ?, ?, ?)",
            (shop_id, supplier_ids[supplier], day, qty * price),
        )
        conn.execute(
            "INSERT INTO purchase_items (purchase_id, batch_id, qty, price) VALUES (?, ?, ?, ?)",
            (pu.lastrowid, b.lastrowid, qty, price),
        )
    for days_ago in (3, 8, 9, 15):
        conn.execute(
            "INSERT INTO unmet_requests (shop_id, item_text, date) VALUES (?, 'Crocin Advance', ?)",
            (shop_id, (today - timedelta(days=days_ago)).isoformat()),
        )

    # 7. Default offline 7-day Jaipur weather forecast (rain and a temperature drop mid-week)
    weather_days = [
        (0, 14.0, 27.0, 0.0, 48.0, 95),
        (1, 13.0, 25.0, 1.2, 58.0, 110),
        (2, 11.0, 21.0, 18.5, 86.0, 82),
        (3, 10.0, 19.0, 24.0, 91.0, 74),
        (4, 10.0, 18.0, 8.4, 84.0, 78),
        (5, 11.0, 20.0, 0.0, 62.0, 92),
        (6, 12.0, 22.0, 0.0, 54.0, 105),
    ]
    for offset, tmin, tmax, rain, hum, aqi in weather_days:
        d = (today + timedelta(days=offset)).isoformat()
        conn.execute(
            """INSERT OR IGNORE INTO weather_daily
               (location_key, date, temp_min, temp_max, rain_mm, humidity, aqi, is_forecast)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1)""",
            (DEMO_LOCATION_KEY, d, tmin, tmax, rain, hum, aqi),
        )

    # 8. Market Price Points (F12)
    price_rows = [
        ("Onion", "Vegetables", "kg", "Jaipur", 28.0, SAMPLE_SOURCE, (today - timedelta(days=6)).isoformat()),
        ("Onion", "Vegetables", "kg", "Jaipur", 31.0, SAMPLE_SOURCE, today.isoformat()),
        ("Onion", "Vegetables", "kg", "Jaipur", 34.0, SAMPLE_SOURCE, today.isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 22.0, SAMPLE_SOURCE, today.isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 26.0, SAMPLE_SOURCE, today.isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 30.0, SAMPLE_SOURCE, today.isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 18.0, SAMPLE_SOURCE, today.isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 20.0, SAMPLE_SOURCE, today.isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 24.0, SAMPLE_SOURCE, today.isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 20.0, SAMPLE_SOURCE, today.isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 26.0, SAMPLE_SOURCE, today.isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 35.0, SAMPLE_SOURCE, today.isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 40.0, SAMPLE_SOURCE, today.isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 52.0, SAMPLE_SOURCE, today.isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 60.0, SAMPLE_SOURCE, today.isoformat()),
        ("Sharbati Wheat", "Grains", "kg", "Jaipur", 29.0, SAMPLE_SOURCE, today.isoformat()),
        ("Sharbati Wheat", "Grains", "kg", "Jaipur", 32.0, SAMPLE_SOURCE, today.isoformat()),
        ("Sharbati Wheat", "Grains", "kg", "Jaipur", 35.0, SAMPLE_SOURCE, today.isoformat()),
        ("Toor Dal", "Pulses", "kg", "Jaipur", 132.0, SAMPLE_SOURCE, today.isoformat()),
        ("Toor Dal", "Pulses", "kg", "Jaipur", 142.0, SAMPLE_SOURCE, today.isoformat()),
        ("Toor Dal", "Pulses", "kg", "Jaipur", 154.0, SAMPLE_SOURCE, today.isoformat()),
        ("Mustard Oil", "Oil", "litre", "Jaipur", 142.0, SAMPLE_SOURCE, today.isoformat()),
        ("Mustard Oil", "Oil", "litre", "Jaipur", 152.0, SAMPLE_SOURCE, today.isoformat()),
        ("Mustard Oil", "Oil", "litre", "Jaipur", 164.0, SAMPLE_SOURCE, today.isoformat()),
        # Previous week's averages, so the week-over-week trend has something to compare to
        ("Onion", "Vegetables", "kg", "Jaipur", 33.0, SAMPLE_SOURCE, (today - timedelta(days=10)).isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 23.0, SAMPLE_SOURCE, (today - timedelta(days=9)).isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 20.7, SAMPLE_SOURCE, (today - timedelta(days=9)).isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 28.5, SAMPLE_SOURCE, (today - timedelta(days=11)).isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 50.0, SAMPLE_SOURCE, (today - timedelta(days=8)).isoformat()),
    ]
    conn.executemany(
        "INSERT INTO price_points (item_name, category, unit, location, price, source, date) VALUES (?, ?, ?, ?, ?, ?, ?)",
        price_rows,
    )

    # 9. One completed past return claim to reflect ₹4,860 saved this month in Home stats
    claim_cur = conn.execute(
        "INSERT INTO return_claims (shop_id, supplier_id, status, created_at) VALUES (?, ?, 'returned', ?)",
        (shop_id, supplier_ids["Gupta Pharma Distributors"], (today - timedelta(days=5)).isoformat()),
    )
    conn.execute(
        "INSERT INTO return_items (claim_id, batch_id, qty, value) VALUES (?, ?, ?, ?)",
        (claim_cur.lastrowid, batch_ids["AZ771"], 0, 4860.0),
    )

    conn.execute("DELETE FROM demo_seed")
    conn.execute("INSERT INTO demo_seed (date) VALUES (?)", (today.isoformat(),))
