from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "stocksense.db"


def get_db_path() -> Path:
    env_path = os.environ.get("STOCKSENSE_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Several phones can write at once: wait for a lock instead of failing
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'hi',
    consent_flags TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS shops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('pharmacy', 'vet', 'kirana', 'vendor')),
    lat REAL NOT NULL DEFAULT 26.9124,
    lng REAL NOT NULL DEFAULT 75.7873,
    address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    return_window_days INTEGER NOT NULL DEFAULT 90
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    unit TEXT NOT NULL DEFAULT 'strip',
    barcode TEXT NOT NULL DEFAULT '',
    mrp REAL NOT NULL DEFAULT 0,
    shelf_life_days INTEGER NOT NULL DEFAULT 365,
    pack_size INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
    batch_no TEXT NOT NULL DEFAULT '',
    expiry_date TEXT NOT NULL,
    qty REAL NOT NULL DEFAULT 0,
    purchase_price REAL NOT NULL DEFAULT 0,
    received_at TEXT NOT NULL DEFAULT (date('now')),
    returned_qty REAL NOT NULL DEFAULT 0,
    lost_recorded INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS purchases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
    date TEXT NOT NULL DEFAULT (date('now')),
    bill_image_url TEXT NOT NULL DEFAULT '',
    total REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS purchase_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    qty REAL NOT NULL,
    price REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    date TEXT NOT NULL DEFAULT (date('now')),
    total REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sale_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    qty REAL NOT NULL,
    price REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_outs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    start_date TEXT NOT NULL,
    end_date TEXT
);

CREATE TABLE IF NOT EXISTS unmet_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    item_text TEXT NOT NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    date TEXT NOT NULL DEFAULT (date('now'))
);

CREATE TABLE IF NOT EXISTS return_claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'shared', 'returned')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS return_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL REFERENCES return_claims(id) ON DELETE CASCADE,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    qty REAL NOT NULL,
    value REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    ref_id INTEGER,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'dismissed', 'resolved')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS weather_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_type TEXT NOT NULL CHECK(shop_type IN ('pharmacy', 'vet', 'kirana', 'vendor')),
    condition TEXT NOT NULL,
    threshold REAL NOT NULL,
    product_categories TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weather_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_key TEXT NOT NULL,
    date TEXT NOT NULL,
    temp_min REAL NOT NULL,
    temp_max REAL NOT NULL,
    rain_mm REAL NOT NULL DEFAULT 0,
    humidity REAL NOT NULL DEFAULT 50,
    aqi INTEGER NOT NULL DEFAULT 80,
    is_forecast INTEGER NOT NULL DEFAULT 1,
    UNIQUE(location_key, date)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER REFERENCES shops(id) ON DELETE CASCADE,
    region TEXT,
    type TEXT NOT NULL CHECK(type IN ('festival', 'outbreak', 'closure', 'promo')),
    name TEXT NOT NULL DEFAULT '',
    start TEXT NOT NULL,
    end TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS forecasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    made_on TEXT NOT NULL,
    horizon_days INTEGER NOT NULL DEFAULT 7,
    p10 REAL NOT NULL,
    p50 REAL NOT NULL,
    p90 REAL NOT NULL,
    model_version TEXT NOT NULL DEFAULT 'v2_seasonal'
);

CREATE TABLE IF NOT EXISTS buy_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    qty REAL NOT NULL,
    p10 REAL NOT NULL DEFAULT 0,
    p90 REAL NOT NULL DEFAULT 0,
    have_qty REAL NOT NULL DEFAULT 0,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'accepted', 'edited', 'ignored')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS price_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Vegetables',
    unit TEXT NOT NULL DEFAULT 'kg',
    location TEXT NOT NULL DEFAULT 'Jaipur',
    price REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'Agmarknet',
    date TEXT NOT NULL DEFAULT (date('now'))
);

-- Stock thrown away: spoiled vegetables, damaged packs, expired items not returned.
CREATE TABLE IF NOT EXISTS wastage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    batch_id INTEGER REFERENCES batches(id) ON DELETE SET NULL,
    qty REAL NOT NULL,
    value REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT 'spoiled' CHECK(reason IN ('spoiled', 'expired', 'damaged', 'other')),
    date TEXT NOT NULL DEFAULT (date('now'))
);

-- Saved model results, so opening a screen doesn't recompute everything. `key` changes
-- whenever the shop's records change, which makes an old result unusable.
CREATE TABLE IF NOT EXISTS model_cache (
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (shop_id, kind)
);

-- The day the demo shop's sample data was made.
CREATE TABLE IF NOT EXISTS demo_seed (date TEXT NOT NULL);

-- When weather was last fetched for a place (success or not), to avoid asking too often.
CREATE TABLE IF NOT EXISTS weather_fetches (
    location_key TEXT PRIMARY KEY,
    attempted_at TEXT NOT NULL
);

-- What the owner did with each step of the profit plan.
CREATE TABLE IF NOT EXISTS plan_actions (
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    item TEXT NOT NULL,              -- the exact item, so a new problem is never hidden
    status TEXT NOT NULL CHECK(status IN ('done', 'dismissed')),
    acted_on TEXT NOT NULL,
    PRIMARY KEY (shop_id, kind, item)
);

-- Login sessions: one random token per signed-in device.
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_sale_items_batch ON sale_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(sale_id);
CREATE INDEX IF NOT EXISTS idx_purchase_items_batch ON purchase_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_wastage_shop_date ON wastage(shop_id, date);
CREATE INDEX IF NOT EXISTS idx_products_shop ON products(shop_id);
CREATE INDEX IF NOT EXISTS idx_products_barcode ON products(barcode);
CREATE INDEX IF NOT EXISTS idx_batches_product ON batches(product_id);
CREATE INDEX IF NOT EXISTS idx_batches_expiry ON batches(expiry_date);
CREATE INDEX IF NOT EXISTS idx_sales_shop_date ON sales(shop_id, date);
CREATE INDEX IF NOT EXISTS idx_weather_loc_date ON weather_daily(location_key, date);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> bool:
    """Add a column if it is missing. Returns True if it was added."""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
        return True
    return False


def init_db(conn: sqlite3.Connection) -> None:
    # WAL is faster, but SQLite doesn't support it on network file systems, which hosts like
    # PythonAnywhere use: it can corrupt the database there. Only turn it on (STOCKSENSE_WAL=1)
    # where the database is on a real local disk.
    mode = "WAL" if os.environ.get("STOCKSENSE_WAL") == "1" else "DELETE"
    conn.execute(f"PRAGMA journal_mode = {mode}")
    layout = {r[1] for r in conn.execute("PRAGMA table_info(plan_actions)")}
    if layout and "kind" not in layout:
        conn.execute("DROP TABLE plan_actions")  # an unreleased development layout
    conn.executescript(SCHEMA_SQL)
    # Columns added after the first release (CREATE TABLE IF NOT EXISTS won't add them).
    _ensure_column(conn, "users", "pin_hash", "pin_hash TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "buy_suggestions", "acted_on", "acted_on TEXT")
    _ensure_column(conn, "products", "price_set_on", "price_set_on TEXT")
    # Leftovers of decimal arithmetic (0.0000000000000001 kg) made sold-out items look in stock
    conn.execute("UPDATE batches SET qty = ROUND(qty, 3) WHERE qty <> ROUND(qty, 3)")
    if _ensure_column(conn, "products", "price_confirmed", "price_confirmed INTEGER NOT NULL DEFAULT 1"):
        # First upgrade from the original release: correct values it filled in by itself.
        # Shops that never shared a location were placed in central Jaipur.
        conn.execute("UPDATE shops SET lat = 0, lng = 0 WHERE ABS(lat - 26.9124) < 1e-6 AND ABS(lng - 75.7873) < 1e-6")
        # Every supplier got a 90-day return window, even mandi traders and grocers.
        conn.execute(
            """UPDATE suppliers SET return_window_days = 0 WHERE return_window_days = 90
               AND shop_id IN (SELECT id FROM shops WHERE type IN ('vendor', 'kirana'))"""
        )
        # Until now the app filled in "cost + 18%" when no selling price was given. Mark
        # those as guesses so profit figures aren't presented as facts.
        conn.execute(
            """UPDATE products SET price_confirmed = 0 WHERE EXISTS (
                   SELECT 1 FROM batches b WHERE b.product_id = products.id
                   AND ABS(products.mrp - ROUND(b.purchase_price * 1.18, 2)) < 0.011)"""
        )
    conn.commit()
