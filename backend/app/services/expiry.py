from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from app.clock import today_ist

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def _last_day_of_month(year: int, month: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, last_day)


def parse_expiry_date(raw: str) -> date:
    """Parse ISO dates or month-only expiry strings ('03/2027', '03/27', 'March 2027') to a concrete date.

    Month-only expiries always resolve to the last day of that month (leap-year aware).
    """
    text = raw.strip()
    # 1. YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)

    # 2. DD/MM/YYYY or DD-MM-YYYY
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", text)
    if m:
        d_num, m_num, y_num = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y_num < 100:
            y_num += 2000
        return date(y_num, m_num, d_num)

    # 3. YYYY-MM
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    if m:
        return _last_day_of_month(int(m.group(1)), int(m.group(2)))

    # 4. MM/YYYY or MM/YY
    m = re.fullmatch(r"(\d{1,2})[/-](\d{2,4})", text)
    if m:
        month = int(m.group(1))
        year = int(m.group(2))
        if year < 100:
            year += 2000
        return _last_day_of_month(year, month)

    # 5. Month name + year (e.g. 'March 2027', 'Sep 2026', 'Mar 27')
    m = re.fullmatch(r"([A-Za-z]+)\s+(\d{2,4})", text)
    if m:
        mon_key = m.group(1).lower()
        if mon_key in MONTH_MAP:
            year = int(m.group(2))
            if year < 100:
                year += 2000
            return _last_day_of_month(year, MONTH_MAP[mon_key])

    raise ValueError(f"Unrecognized expiry date format: {raw!r}")


def classify_batch(
    expiry: date,
    return_window_days: int,
    today: date | None = None,
) -> dict[str, Any]:
    """Classify a batch per F3 Expiry and Return Assistant rules."""
    ref = today or today_ist()
    days_to_expiry = (expiry - ref).days
    return_deadline = expiry + timedelta(days=return_window_days)
    days_to_deadline = (return_deadline - ref).days

    if days_to_expiry < 0 and days_to_deadline >= 0:
        status = "RETURN_NOW"
        color = "red"
        label = f"Expired · return in {days_to_deadline} days"
    elif days_to_expiry < 0 and days_to_deadline < 0:
        status = "LOST"
        color = "red"
        label = f"Lost · window missed {abs(days_to_deadline)}d ago"
    elif 0 <= days_to_expiry <= 30:
        status = "EXPIRING_SOON"
        color = "orange"
        label = f"In {days_to_expiry} days"
    elif 31 <= days_to_expiry <= 90:
        status = "WATCH"
        color = "yellow"
        label = f"In {days_to_expiry} days"
    else:
        status = "SAFE"
        color = "green"
        label = "Safe"

    return {
        "status": status,
        "color": color,
        "label": label,
        "days_to_expiry": days_to_expiry,
        "return_deadline": return_deadline.isoformat(),
        "days_to_deadline": days_to_deadline,
    }


def get_expiry_summary(
    conn: sqlite3.Connection,
    shop_id: int,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or today_ist()
    rows = conn.execute(
        """
        SELECT
            b.id AS batch_id,
            b.product_id,
            p.name AS product_name,
            p.category,
            p.unit,
            b.supplier_id,
            COALESCE(s.name, 'Unknown Supplier') AS supplier_name,
            COALESCE(s.phone, '') AS supplier_phone,
            COALESCE(s.return_window_days, 90) AS return_window_days,
            b.batch_no,
            b.expiry_date,
            b.qty,
            b.purchase_price
        FROM batches b
        JOIN products p ON p.id = b.product_id
        LEFT JOIN suppliers s ON s.id = b.supplier_id
        WHERE p.shop_id = ? AND b.qty > 0
        ORDER BY b.expiry_date ASC
        """,
        (shop_id,),
    ).fetchall()

    return_items: list[dict[str, Any]] = []
    lost_items: list[dict[str, Any]] = []
    expiring_soon: list[dict[str, Any]] = []
    watch_items: list[dict[str, Any]] = []

    by_supplier: dict[int, dict[str, Any]] = {}
    returnable_value = 0.0
    lost_value = 0.0

    for row in rows:
        exp_date = parse_expiry_date(row["expiry_date"])
        info = classify_batch(exp_date, int(row["return_window_days"]), ref)
        item_value = round(float(row["qty"]) * float(row["purchase_price"]), 2)
        entry = {
            "batch_id": row["batch_id"],
            "product_id": row["product_id"],
            "product_name": row["product_name"],
            "category": row["category"],
            "unit": row["unit"],
            "supplier_id": row["supplier_id"],
            "supplier_name": row["supplier_name"],
            "supplier_phone": row["supplier_phone"],
            "batch_no": row["batch_no"],
            "expiry_date": exp_date.isoformat(),
            "qty": row["qty"],
            "purchase_price": row["purchase_price"],
            "value": item_value,
            **info,
        }

        if info["status"] == "RETURN_NOW":
            return_items.append(entry)
            returnable_value += item_value
            sup_id = int(row["supplier_id"] or 0)
            if sup_id not in by_supplier:
                by_supplier[sup_id] = {
                    "supplier_id": sup_id,
                    "supplier_name": row["supplier_name"],
                    "supplier_phone": row["supplier_phone"],
                    "total_value": 0.0,
                    "items": [],
                }
            by_supplier[sup_id]["items"].append(entry)
            by_supplier[sup_id]["total_value"] = round(by_supplier[sup_id]["total_value"] + item_value, 2)
        elif info["status"] == "LOST":
            lost_items.append(entry)
            lost_value += item_value
        elif info["status"] == "EXPIRING_SOON":
            expiring_soon.append(entry)
        elif info["status"] == "WATCH":
            watch_items.append(entry)

    # Build WhatsApp-shareable text per supplier
    for sup_group in by_supplier.values():
        lines = [
            f"*Return List — {sup_group['supplier_name']}*",
            f"Total Recoverable Value: ₹{sup_group['total_value']:.0f}",
            "",
        ]
        for idx, it in enumerate(sup_group["items"], 1):
            lines.append(
                f"{idx}. {it['product_name']} | Batch {it['batch_no']} | {it['qty']:g} {it['unit']} | "
                f"Exp {it['expiry_date']} | ₹{it['value']:.0f} ({it['days_to_deadline']}d left)"
            )
        sup_group["whatsapp_text"] = "\n".join(lines)

    saved_row = conn.execute(
        """
        SELECT COALESCE(SUM(ri.value), 0) AS saved
        FROM return_items ri
        JOIN return_claims rc ON rc.id = ri.claim_id
        WHERE rc.shop_id = ? AND rc.status = 'returned' AND rc.created_at >= ?
        """,
        (shop_id, ref.replace(day=1).isoformat()),
    ).fetchone()
    saved_value = round(float(saved_row["saved"]), 2) if saved_row else 0.0

    return {
        "returnable_value": round(returnable_value, 2),
        "lost_value": round(lost_value, 2),
        "saved_value": saved_value,
        "return_items": return_items,
        "return_by_supplier": list(by_supplier.values()),
        "lost_items": lost_items,
        "expiring_soon": expiring_soon,
        "watch_items": watch_items,
    }


def create_return_claim(
    conn: sqlite3.Connection,
    shop_id: int,
    supplier_id: int,
    batch_ids: list[int],
    mark_returned: bool = False,
) -> dict[str, Any]:
    status = "returned" if mark_returned else "shared"
    # Only batches of this shop, from this supplier, with stock left can be claimed.
    rows = []
    for bid in dict.fromkeys(batch_ids):
        row = conn.execute(
            """
            SELECT b.id, b.qty, b.purchase_price
            FROM batches b
            JOIN products p ON p.id = b.product_id
            WHERE b.id = ? AND p.shop_id = ? AND b.supplier_id = ? AND b.qty > 0
            """,
            (bid, shop_id, supplier_id),
        ).fetchone()
        if row:
            rows.append(row)
    if not rows:
        raise ValueError("No returnable batches from this supplier in the request")

    cur = conn.execute(
        "INSERT INTO return_claims (shop_id, supplier_id, status) VALUES (?, ?, ?)",
        (shop_id, supplier_id, status),
    )
    claim_id = cur.lastrowid
    total_value = 0.0
    claimed_count = 0

    for row in rows:
        bid = row["id"]
        val = round(float(row["qty"]) * float(row["purchase_price"]), 2)
        conn.execute(
            "INSERT INTO return_items (claim_id, batch_id, qty, value) VALUES (?, ?, ?, ?)",
            (claim_id, bid, row["qty"], val),
        )
        if mark_returned:
            conn.execute(
                "UPDATE batches SET returned_qty = returned_qty + qty, qty = 0 WHERE id = ?",
                (bid,),
            )
        total_value += val
        claimed_count += 1

    return {
        "claim_id": claim_id,
        "status": status,
        "items_count": claimed_count,
        "total_value": round(total_value, 2),
    }
