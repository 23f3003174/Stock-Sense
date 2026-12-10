from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from app.schemas import ProductBatchCreate, SaleCreateRequest, UnmetRequestCreate, WastageCreate
from app.services.categories import default_shelf_life_days, resolve_category
from app.services.expiry import classify_batch, parse_expiry_date


def get_stock_list(
    conn: sqlite3.Connection,
    shop_id: int,
    search: str = "",
    status_filter: str = "all",
    category: str = "all",
    today: date | None = None,
) -> list[dict[str, Any]]:
    ref = today or date.today()
    rows = conn.execute(
        """
        SELECT
            b.id AS batch_id,
            b.product_id,
            p.name AS product_name,
            p.category,
            p.unit,
            p.barcode,
            p.mrp,
            p.pack_size,
            b.supplier_id,
            COALESCE(s.name, 'Unknown Supplier') AS supplier_name,
            COALESCE(s.return_window_days, 90) AS return_window_days,
            b.batch_no,
            b.expiry_date,
            b.qty,
            b.purchase_price,
            b.received_at
        FROM batches b
        JOIN products p ON p.id = b.product_id
        LEFT JOIN suppliers s ON s.id = b.supplier_id
        WHERE p.shop_id = ? AND b.qty > 0
        ORDER BY b.expiry_date ASC, p.name ASC
        """,
        (shop_id,),
    ).fetchall()

    search_q = search.strip().lower()
    cat_q = category.strip().lower()
    status_q = status_filter.strip().lower()

    results: list[dict[str, Any]] = []
    for row in rows:
        if search_q and search_q not in row["product_name"].lower() and search_q not in row["batch_no"].lower() and search_q not in row["barcode"].lower():
            continue
        if cat_q != "all" and row["category"].lower() != cat_q:
            continue

        exp = parse_expiry_date(row["expiry_date"])
        info = classify_batch(exp, int(row["return_window_days"]), ref)

        if status_q == "expired" and info["status"] not in ("RETURN_NOW", "LOST"):
            continue
        if status_q == "soon" and info["status"] != "EXPIRING_SOON":
            continue
        if status_q == "watch" and info["status"] != "WATCH":
            continue
        if status_q == "safe" and info["status"] != "SAFE":
            continue

        results.append(
            {
                "batch_id": row["batch_id"],
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "category": row["category"],
                "unit": row["unit"],
                "barcode": row["barcode"],
                "mrp": row["mrp"],
                "supplier_id": row["supplier_id"],
                "supplier_name": row["supplier_name"],
                "batch_no": row["batch_no"],
                "expiry_date": exp.isoformat(),
                "qty": row["qty"],
                "purchase_price": row["purchase_price"],
                **info,
            }
        )
    return results


def _get_or_create_supplier(conn: sqlite3.Connection, shop_id: int, supplier_name: str) -> int:
    name_clean = supplier_name.strip() or "General Supplier"
    row = conn.execute(
        "SELECT id FROM suppliers WHERE shop_id = ? AND LOWER(name) = LOWER(?)",
        (shop_id, name_clean),
    ).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO suppliers (shop_id, name, return_window_days) VALUES (?, ?, 90)",
        (shop_id, name_clean),
    )
    return int(cur.lastrowid)


def _get_or_create_product(
    conn: sqlite3.Connection,
    shop_id: int,
    name: str,
    category: str,
    unit: str,
    barcode: str,
    mrp: float,
    shelf_life_days: int,
    pack_size: int,
) -> int:
    if barcode.strip():
        by_bc = conn.execute(
            "SELECT id FROM products WHERE shop_id = ? AND barcode = ?",
            (shop_id, barcode.strip()),
        ).fetchone()
        if by_bc:
            return int(by_bc["id"])

    by_name = conn.execute(
        "SELECT id FROM products WHERE shop_id = ? AND LOWER(name) = LOWER(?)",
        (shop_id, name.strip()),
    ).fetchone()
    if by_name:
        return int(by_name["id"])

    cur = conn.execute(
        """INSERT INTO products
           (shop_id, name, category, unit, barcode, mrp, shelf_life_days, pack_size)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (shop_id, name.strip(), category, unit, barcode.strip(), mrp, shelf_life_days, pack_size),
    )
    return int(cur.lastrowid)


def add_product_batch(
    conn: sqlite3.Connection,
    req: ProductBatchCreate,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or date.today()
    category = resolve_category(req.product_name, req.category)
    shelf_life_days = req.shelf_life_days
    if req.expiry_date.strip():
        exp_date = parse_expiry_date(req.expiry_date)
    else:
        # Vegetables, fruits and loose kirana goods have no printed expiry: use the usual
        # shelf life for the category. Medicines must always have the real printed date.
        shop = conn.execute("SELECT type FROM shops WHERE id = ?", (req.shop_id,)).fetchone()
        if not shop or shop["type"] not in ("vendor", "kirana"):
            raise ValueError("Expiry date is required for medicines")
        shelf_life_days = default_shelf_life_days(category)
        exp_date = ref + timedelta(days=shelf_life_days)
    supplier_id = _get_or_create_supplier(conn, req.shop_id, req.supplier_name)
    product_id = _get_or_create_product(
        conn,
        req.shop_id,
        req.product_name,
        category,
        req.unit,
        req.barcode,
        req.mrp or round(req.purchase_price * 1.18, 2),
        shelf_life_days,
        req.pack_size,
    )

    cur = conn.execute(
        """INSERT INTO batches
           (product_id, supplier_id, batch_no, expiry_date, qty, purchase_price, received_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            product_id,
            supplier_id,
            req.batch_no.strip() or f"B{ref.strftime('%m%d')}",
            exp_date.isoformat(),
            req.qty,
            req.purchase_price,
            ref.isoformat(),
        ),
    )
    batch_id = int(cur.lastrowid)

    # Record purchase entry (+ price point for market tracker if applicable)
    total = round(req.qty * req.purchase_price, 2)
    p_cur = conn.execute(
        "INSERT INTO purchases (shop_id, supplier_id, date, total) VALUES (?, ?, ?, ?)",
        (req.shop_id, supplier_id, ref.isoformat(), total),
    )
    conn.execute(
        "INSERT INTO purchase_items (purchase_id, batch_id, qty, price) VALUES (?, ?, ?, ?)",
        (p_cur.lastrowid, batch_id, req.qty, req.purchase_price),
    )

    # Close any open stock-out for this product since stock was replenished
    conn.execute(
        "UPDATE stock_outs SET end_date = ? WHERE shop_id = ? AND product_id = ? AND end_date IS NULL",
        (ref.isoformat(), req.shop_id, product_id),
    )
    return {
        "batch_id": batch_id,
        "product_id": product_id,
        "supplier_id": supplier_id,
        "expiry_date": exp_date.isoformat(),
        "qty": req.qty,
    }


def record_sale(
    conn: sqlite3.Connection,
    req: SaleCreateRequest,
    today: date | None = None,
) -> dict[str, Any]:
    """Record a sale using FEFO (First-Expired-First-Out) batch deduction and automatic stock-out logging."""
    ref = date.fromisoformat(req.date) if req.date else (today or date.today())
    sale_cur = conn.execute(
        "INSERT INTO sales (shop_id, date, total) VALUES (?, ?, 0)",
        (req.shop_id, ref.isoformat()),
    )
    sale_id = int(sale_cur.lastrowid)
    sale_total = 0.0
    deductions: list[dict[str, Any]] = []
    stock_outs_triggered: list[int] = []

    for line in req.items:
        prod = conn.execute(
            "SELECT id, name, mrp FROM products WHERE id = ? AND shop_id = ?",
            (line.product_id, req.shop_id),
        ).fetchone()
        if not prod:
            raise ValueError(f"Product {line.product_id} not found for shop {req.shop_id}")

        unit_price = float(line.unit_price) if line.unit_price is not None else float(prod["mrp"])
        # FEFO: prefer non-expired batches ordered earliest expiry first, then fallback if needed
        batches = conn.execute(
            """
            SELECT id, batch_no, expiry_date, qty
            FROM batches
            WHERE product_id = ? AND qty > 0
            ORDER BY (CASE WHEN expiry_date >= ? THEN 0 ELSE 1 END) ASC, expiry_date ASC, id ASC
            """,
            (line.product_id, ref.isoformat()),
        ).fetchall()

        remaining = float(line.qty)
        for b in batches:
            if remaining <= 0:
                break
            avail = float(b["qty"])
            take = min(avail, remaining)
            conn.execute("UPDATE batches SET qty = qty - ? WHERE id = ?", (take, b["id"]))
            conn.execute(
                "INSERT INTO sale_items (sale_id, batch_id, qty, price) VALUES (?, ?, ?, ?)",
                (sale_id, b["id"], take, unit_price),
            )
            sale_total += take * unit_price
            remaining -= take
            deductions.append(
                {
                    "product_id": line.product_id,
                    "product_name": prod["name"],
                    "batch_id": b["id"],
                    "batch_no": b["batch_no"],
                    "expiry_date": b["expiry_date"],
                    "deducted_qty": take,
                }
            )

        if remaining > 0:
            raise ValueError(f"Insufficient stock for {prod['name']}: short by {remaining:g}")

        # Check if product now has zero remaining stock -> log StockOut
        rem_row = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) AS rem FROM batches WHERE product_id = ? AND qty > 0",
            (line.product_id,),
        ).fetchone()
        if float(rem_row["rem"]) <= 0:
            open_so = conn.execute(
                "SELECT id FROM stock_outs WHERE shop_id = ? AND product_id = ? AND end_date IS NULL",
                (req.shop_id, line.product_id),
            ).fetchone()
            if not open_so:
                conn.execute(
                    "INSERT INTO stock_outs (shop_id, product_id, start_date) VALUES (?, ?, ?)",
                    (req.shop_id, line.product_id, ref.isoformat()),
                )
            stock_outs_triggered.append(line.product_id)

    conn.execute("UPDATE sales SET total = ? WHERE id = ?", (round(sale_total, 2), sale_id))
    return {
        "sale_id": sale_id,
        "date": ref.isoformat(),
        "total": round(sale_total, 2),
        "deductions": deductions,
        "stock_outs_triggered": stock_outs_triggered,
    }


def record_unmet_request(
    conn: sqlite3.Connection,
    req: UnmetRequestCreate,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or date.today()
    cur = conn.execute(
        "INSERT INTO unmet_requests (shop_id, item_text, product_id, date) VALUES (?, ?, ?, ?)",
        (req.shop_id, req.item_text.strip(), req.product_id, ref.isoformat()),
    )
    return {"id": cur.lastrowid, "item_text": req.item_text.strip(), "date": ref.isoformat()}


def get_dead_stock(
    conn: sqlite3.Connection,
    shop_id: int,
    inactive_days: int = 60,
    today: date | None = None,
) -> list[dict[str, Any]]:
    ref = today or date.today()
    cutoff = (ref - timedelta(days=inactive_days)).isoformat()
    rows = conn.execute(
        """
        SELECT
            p.id AS product_id,
            p.name AS product_name,
            p.category,
            p.unit,
            COALESCE(SUM(b.qty), 0) AS qty_on_hand,
            COALESCE(SUM(b.qty * b.purchase_price), 0) AS locked_value,
            -- Last sale across ALL batches of the product, including batches already sold out.
            -- (Joining sales only through in-stock batches wrongly flagged fast sellers as dead.)
            (
                SELECT MAX(s.date)
                FROM sale_items si
                JOIN sales s ON s.id = si.sale_id
                JOIN batches b2 ON b2.id = si.batch_id
                WHERE b2.product_id = p.id
            ) AS last_sold_date
        FROM products p
        JOIN batches b ON b.product_id = p.id AND b.qty > 0
        WHERE p.shop_id = ?
        GROUP BY p.id
        HAVING last_sold_date IS NULL OR last_sold_date < ?
        ORDER BY locked_value DESC
        """,
        (shop_id, cutoff),
    ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "product_id": r["product_id"],
                "product_name": r["product_name"],
                "category": r["category"],
                "unit": r["unit"],
                "qty_on_hand": r["qty_on_hand"],
                "locked_value": round(float(r["locked_value"]), 2),
                "last_sold_date": r["last_sold_date"],
                "suggestion": "Offer 10-15% discount, check return window, and skip next reorder.",
            }
        )
    return items


def record_wastage(
    conn: sqlite3.Connection,
    req: WastageCreate,
    today: date | None = None,
) -> dict[str, Any]:
    """Record stock thrown away (spoiled, damaged, expired) and remove it from stock.

    Takes from the earliest-expiring batches first, since those are what usually spoil.
    The loss is valued at purchase price, so the loss report shows real money lost.
    """
    ref = date.fromisoformat(req.date) if req.date else (today or date.today())
    prod = conn.execute(
        "SELECT id, name, unit FROM products WHERE id = ? AND shop_id = ?",
        (req.product_id, req.shop_id),
    ).fetchone()
    if not prod:
        raise ValueError(f"Product {req.product_id} not found for shop {req.shop_id}")

    batches = conn.execute(
        "SELECT id, qty, purchase_price FROM batches WHERE product_id = ? AND qty > 0 ORDER BY expiry_date ASC, id ASC",
        (req.product_id,),
    ).fetchall()
    available = sum(float(b["qty"]) for b in batches)
    if available < req.qty:
        raise ValueError(f"Only {available:g} {prod['unit']} of {prod['name']} in stock")

    remaining = float(req.qty)
    total_value = 0.0
    for b in batches:
        if remaining <= 0:
            break
        take = min(float(b["qty"]), remaining)
        value = round(take * float(b["purchase_price"]), 2)
        conn.execute("UPDATE batches SET qty = qty - ? WHERE id = ?", (take, b["id"]))
        conn.execute(
            "INSERT INTO wastage (shop_id, product_id, batch_id, qty, value, reason, date) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (req.shop_id, req.product_id, b["id"], take, value, req.reason, ref.isoformat()),
        )
        total_value += value
        remaining -= take

    return {
        "product_id": req.product_id,
        "product_name": prod["name"],
        "qty": req.qty,
        "value": round(total_value, 2),
        "reason": req.reason,
        "date": ref.isoformat(),
    }
