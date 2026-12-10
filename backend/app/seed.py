from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta


def seed_database(conn: sqlite3.Connection, reference_date: date | None = None) -> None:
    """Populate realistic sample data matching 03_Prototype.html & 02_Core_Functionality.md if empty."""
    existing = conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0]
    if existing > 0:
        return

    today = reference_date or date.today()

    # 1. User & Shop (Ramesh ji, Sharma Medical Store, Jaipur)
    consent = json.dumps({"shared_model": True, "analytics": True, "accepted_at": today.isoformat()})
    cur = conn.execute(
        "INSERT INTO users (phone, name, language, consent_flags) VALUES (?, ?, ?, ?)",
        ("+919829012345", "Ramesh Sharma", "hi", consent),
    )
    user_id = cur.lastrowid

    cur = conn.execute(
        "INSERT INTO shops (owner_id, name, type, lat, lng, address) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, "Sharma Medical Store", "pharmacy", 26.9124, 75.7873, "Sector 12, Jaipur, Rajasthan"),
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
        ("Azithral 500", "Tablets", "strip", "8901234500011", 132.0, 730, 5),
        ("Benadryl Syrup 100ml", "Syrups", "bottle", "8901234500028", 155.0, 730, 3),
        ("Dolo 650", "Tablets", "strip", "8901234500035", 33.0, 730, 10),
        ("Pan 40", "Tablets", "strip", "8901234500042", 165.0, 730, 5),
        ("ORS Powder", "Electrolytes", "sachet", "8901234500059", 21.0, 540, 12),
        ("Ivermectin (Vet) 10ml", "Vet", "vial", "8901234500066", 95.0, 365, 2),
        ("Cetirizine 10", "Tablets", "strip", "8901234500073", 22.0, 730, 10),
        ("Zincovit", "Tablets", "strip", "8901234500080", 110.0, 730, 5),
        ("Volini Gel 30g", "Topicals", "tube", "8901234500097", 130.0, 730, 3),
        ("Meftal Spas", "Tablets", "strip", "8901234500103", 52.0, 730, 5),
        ("Paracetamol 650", "Tablets", "strip", "8901234500110", 30.0, 730, 10),
        ("Cough syrup 100ml", "Syrups", "bottle", "8901234500127", 115.0, 540, 3),
        ("Mosquito repellent", "Repellents", "tube", "8901234500134", 88.0, 730, 6),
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

    # 4. Batches — relative to today so expiry & return states match prototype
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

    # 5. Historical sales (last 90 days) so Demand Forecasting v1/v2 has rich history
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
    for day_offset in range(60, 0, -2):
        sale_day = (today - timedelta(days=day_offset)).isoformat()
        sale_cur = conn.execute("INSERT INTO sales (shop_id, date, total) VALUES (?, ?, ?)", (shop_id, sale_day, 0.0))
        sale_id = sale_cur.lastrowid
        sale_total = 0.0
        for bno, avg_daily, price in sale_profiles:
            qty = max(0, round(avg_daily * 2))
            if bno == "IV310" and day_offset % 14 != 0:
                qty = 0
            if qty > 0:
                conn.execute(
                    "INSERT INTO sale_items (sale_id, batch_id, qty, price) VALUES (?, ?, ?, ?)",
                    (sale_id, batch_ids[bno], qty, price),
                )
                sale_total += qty * price
        conn.execute("UPDATE sales SET total = ? WHERE id = ?", (round(sale_total, 2), sale_id))

    # 6. Weather Rules (F8)
    weather_rules = [
        (
            "pharmacy",
            "rain_or_humidity",
            80.0,
            json.dumps(["Electrolytes", "Tablets", "Repellents"]),
            "Heavy rain / high humidity expected: stock more ORS, paracetamol and mosquito repellents.",
        ),
        (
            "pharmacy",
            "temp_drop",
            5.0,
            json.dumps(["Syrups", "Tablets"]),
            "Temperature drop >= 5C expected: cough syrups, cold tablets and inhalers usually rise.",
        ),
        (
            "pharmacy",
            "heatwave",
            40.0,
            json.dumps(["Electrolytes"]),
            "Heatwave (> 40C) expected: stock extra ORS, electrolytes and glucose.",
        ),
        (
            "pharmacy",
            "poor_aqi",
            200.0,
            json.dumps(["Tablets", "Syrups"]),
            "Poor AQI alert: antihistamines, inhalers and masks see higher demand.",
        ),
        (
            "vet",
            "rain_or_humidity",
            80.0,
            json.dumps(["Vet"]),
            "Monsoon humidity alert: stock monsoon livestock supplements and anti-infectives.",
        ),
        (
            "kirana",
            "rain_or_humidity",
            80.0,
            json.dumps(["Grains", "Pulses"]),
            "High humidity expected: keep grains & pulses sealed dry; fewer leafy vegetables.",
        ),
    ]
    conn.executemany(
        "INSERT INTO weather_rules (shop_type, condition, threshold, product_categories, message) VALUES (?, ?, ?, ?, ?)",
        weather_rules,
    )

    # 7. Default offline 7-day Jaipur weather forecast (matches prototype Fri rain + temp drop)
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
            ("26.91,75.79", d, tmin, tmax, rain, hum, aqi),
        )

    # 8. Market Price Points (F12)
    price_rows = [
        ("Onion", "Vegetables", "kg", "Jaipur", 28.0, "Agmarknet", (today - timedelta(days=6)).isoformat()),
        ("Onion", "Vegetables", "kg", "Jaipur", 31.0, "e-NAM", today.isoformat()),
        ("Onion", "Vegetables", "kg", "Jaipur", 34.0, "Consumer Affairs", today.isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 22.0, "Agmarknet", today.isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 26.0, "e-NAM", today.isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 30.0, "Owner Bill", today.isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 18.0, "Agmarknet", today.isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 20.0, "e-NAM", today.isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 24.0, "Consumer Affairs", today.isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 20.0, "Agmarknet", today.isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 26.0, "e-NAM", today.isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 35.0, "Owner Bill", today.isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 40.0, "Agmarknet", today.isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 52.0, "e-NAM", today.isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 60.0, "Consumer Affairs", today.isoformat()),
        ("Sharbati Wheat", "Grains", "kg", "Jaipur", 29.0, "Agmarknet", today.isoformat()),
        ("Sharbati Wheat", "Grains", "kg", "Jaipur", 32.0, "e-NAM", today.isoformat()),
        ("Sharbati Wheat", "Grains", "kg", "Jaipur", 35.0, "Owner Bill", today.isoformat()),
        ("Toor Dal", "Pulses", "kg", "Jaipur", 132.0, "Consumer Affairs", today.isoformat()),
        ("Toor Dal", "Pulses", "kg", "Jaipur", 142.0, "e-NAM", today.isoformat()),
        ("Toor Dal", "Pulses", "kg", "Jaipur", 154.0, "Owner Bill", today.isoformat()),
        ("Mustard Oil", "Oil", "litre", "Jaipur", 142.0, "Consumer Affairs", today.isoformat()),
        ("Mustard Oil", "Oil", "litre", "Jaipur", 152.0, "Owner Bill", today.isoformat()),
        ("Mustard Oil", "Oil", "litre", "Jaipur", 164.0, "Agmarknet", today.isoformat()),
        # Previous week's averages, so the week-over-week trend has something to compare to
        ("Onion", "Vegetables", "kg", "Jaipur", 33.0, "Agmarknet", (today - timedelta(days=10)).isoformat()),
        ("Tomato", "Vegetables", "kg", "Jaipur", 23.0, "Agmarknet", (today - timedelta(days=9)).isoformat()),
        ("Potato", "Vegetables", "kg", "Jaipur", 20.7, "Agmarknet", (today - timedelta(days=9)).isoformat()),
        ("Cauliflower", "Vegetables", "kg", "Jaipur", 28.5, "Agmarknet", (today - timedelta(days=11)).isoformat()),
        ("Green chilli", "Vegetables", "kg", "Jaipur", 50.0, "Agmarknet", (today - timedelta(days=8)).isoformat()),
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

    conn.commit()
