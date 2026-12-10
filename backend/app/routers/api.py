from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.db import db_session
from app.schemas import (
    BillConfirmRequest,
    BillParseRequest,
    BuySuggestionAction,
    PricePointCreate,
    ProductBatchCreate,
    ReturnClaimCreate,
    SaleCreateRequest,
    SendOtpRequest,
    ShopSetupRequest,
    SupplierCreate,
    SupplierUpdate,
    SyncBatchRequest,
    UnmetRequestCreate,
    VerifyOtpRequest,
    VoiceParseRequest,
)
from app.services.categories import CATEGORIES_BY_SHOP_TYPE, GENERAL
from app.services.expiry import create_return_claim, get_expiry_summary, parse_expiry_date
from app.services.forecasting import generate_buy_suggestions
from app.services.inventory import (
    add_product_batch,
    get_dead_stock,
    get_stock_list,
    record_sale,
    record_unmet_request,
)
from app.services.prices import add_price_point, get_market_prices
from app.services.voice_ocr import parse_bill_text, parse_voice_transcript
from app.services.weather import get_weather_and_tips, refresh_weather_from_open_meteo

router = APIRouter(prefix="/api")


def _get_shop_context(conn: sqlite3.Connection, shop_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, u.name AS owner_name, u.phone AS owner_phone, u.language, u.consent_flags
        FROM shops s
        JOIN users u ON u.id = s.owner_id
        WHERE s.id = ?
        """,
        (shop_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Shop not found")
    data = dict(row)
    data["consent_flags"] = json.loads(data.get("consent_flags") or "{}")
    return data


# --- F1: Phone OTP Login, Shop Setup & DPDP Privacy ---

@router.post("/auth/send-otp")
def send_otp(req: SendOtpRequest) -> dict[str, Any]:
    with db_session() as conn:
        user = conn.execute("SELECT id, name, language FROM users WHERE phone = ?", (req.phone,)).fetchone()
        if not user:
            cur = conn.execute(
                "INSERT INTO users (phone, language) VALUES (?, ?)",
                (req.phone, req.language),
            )
            user_id = cur.lastrowid
        else:
            user_id = user["id"]
            conn.execute("UPDATE users SET language = ? WHERE id = ?", (req.language, user_id))
        return {
            "status": "otp_sent",
            "user_id": user_id,
            "phone": req.phone,
            "demo_otp": "1234",
            "message": "OTP sent (demo OTP: 1234)",
        }


@router.post("/auth/verify-otp")
def verify_otp(req: VerifyOtpRequest) -> dict[str, Any]:
    if req.otp.strip() != "1234":
        raise HTTPException(status_code=400, detail="Invalid OTP. Use 1234 for pilot/demo mode.")
    with db_session() as conn:
        user = conn.execute("SELECT * FROM users WHERE phone = ?", (req.phone,)).fetchone()
        if not user:
            cur = conn.execute("INSERT INTO users (phone, language) VALUES (?, ?)", (req.phone, req.language))
            user_id = cur.lastrowid
        else:
            user_id = user["id"]
        # Only ever return the caller's own shop. A new user must go through shop setup;
        # never fall back to another owner's shop (that would expose their data).
        shop = conn.execute("SELECT * FROM shops WHERE owner_id = ? ORDER BY id ASC LIMIT 1", (user_id,)).fetchone()
        return {
            "authenticated": True,
            "user_id": user_id,
            "shop_id": shop["id"] if shop else None,
            "needs_setup": shop is None,
        }


@router.post("/shop/setup")
def setup_shop(req: ShopSetupRequest) -> dict[str, Any]:
    with db_session() as conn:
        consent = json.dumps(
            {
                "shared_model": req.consent_shared_model,
                "analytics": req.consent_analytics,
                "accepted_at": date.today().isoformat(),
            }
        )
        conn.execute(
            "UPDATE users SET name = ?, language = ?, consent_flags = ? WHERE id = ?",
            (req.owner_name.strip(), req.language, consent, req.user_id),
        )
        existing_shop = conn.execute("SELECT id FROM shops WHERE owner_id = ?", (req.user_id,)).fetchone()
        if existing_shop:
            shop_id = int(existing_shop["id"])
            conn.execute(
                "UPDATE shops SET name = ?, type = ?, lat = ?, lng = ?, address = ? WHERE id = ?",
                (req.shop_name.strip(), req.shop_type, req.lat, req.lng, req.address, shop_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO shops (owner_id, name, type, lat, lng, address) VALUES (?, ?, ?, ?, ?, ?)",
                (req.user_id, req.shop_name.strip(), req.shop_type, req.lat, req.lng, req.address),
            )
            shop_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO suppliers (shop_id, name, return_window_days) VALUES (?, ?, ?)",
                (shop_id, "Primary Distributor", req.default_return_window_days),
            )
        return _get_shop_context(conn, shop_id)


@router.get("/shop/{shop_id}")
def get_shop(shop_id: int) -> dict[str, Any]:
    with db_session() as conn:
        return _get_shop_context(conn, shop_id)


@router.get("/shop/{shop_id}/export")
def export_shop_data(shop_id: int) -> dict[str, Any]:
    """DPDP Act 2023 compliance: full JSON data export for the shop owner."""
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        products = [dict(r) for r in conn.execute("SELECT * FROM products WHERE shop_id = ?", (shop_id,)).fetchall()]
        batches = [
            dict(r)
            for r in conn.execute(
                "SELECT b.* FROM batches b JOIN products p ON p.id = b.product_id WHERE p.shop_id = ?",
                (shop_id,),
            ).fetchall()
        ]
        sales = [dict(r) for r in conn.execute("SELECT * FROM sales WHERE shop_id = ?", (shop_id,)).fetchall()]
        suppliers = [dict(r) for r in conn.execute("SELECT * FROM suppliers WHERE shop_id = ?", (shop_id,)).fetchall()]
        return {
            "exported_at": date.today().isoformat(),
            "shop": shop,
            "suppliers": suppliers,
            "products": products,
            "batches": batches,
            "sales": sales,
        }


@router.delete("/shop/{shop_id}/data")
def delete_shop_data(shop_id: int) -> dict[str, Any]:
    """DPDP Act 2023 compliance: erase the shop and its owner's personal record.

    Deleting the user row cascades (ON DELETE CASCADE) to the shop and every table that
    references it: suppliers, products, batches, sales, purchases, returns, alerts,
    stock-outs, unmet requests, forecasts and buy suggestions.
    """
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        conn.execute("DELETE FROM users WHERE id = ?", (shop["owner_id"],))
        return {"deleted": True, "shop_id": shop_id}


# --- F11: Home Daily Summary ---

@router.get("/dashboard/{shop_id}")
def get_dashboard(shop_id: int) -> dict[str, Any]:
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        expiry = get_expiry_summary(conn, shop_id)
        weather = get_weather_and_tips(conn, shop_id)
        forecast = generate_buy_suggestions(conn, shop_id)
        prices = get_market_prices(conn, category="Vegetables")

        total_units_row = conn.execute(
            """
            SELECT COALESCE(SUM(b.qty), 0) AS total_units, COUNT(DISTINCT p.id) AS sku_count
            FROM products p
            LEFT JOIN batches b ON b.product_id = p.id AND b.qty > 0
            WHERE p.shop_id = ?
            """,
            (shop_id,),
        ).fetchone()

        buy_count = sum(1 for s in forecast["suggestions"] if s["suggested_qty"] > 0)
        min_return_days = min((x["days_to_deadline"] for x in expiry["return_items"]), default=None)

        return {
            "shop": shop,
            "today": date.today().isoformat(),
            "actions": {
                "return_count": len(expiry["return_items"]),
                "return_value": expiry["returnable_value"],
                "min_return_days_left": min_return_days,
                "expiring_soon_count": len(expiry["expiring_soon"]),
                "buy_items_count": buy_count,
                "weather_alert": weather["triggered_tips"][0]["message"] if weather["triggered_tips"] else None,
            },
            "stats": {
                "saved_this_month": expiry["saved_value"],
                "total_units": int(total_units_row["total_units"]) if total_units_row else 0,
                "sku_count": int(total_units_row["sku_count"]) if total_units_row else 0,
            },
            "top_prices": prices[:3],
            "daily_summary_hindi": (
                f"Aaj ke kaam: {len(expiry['return_items'])} items return karein (₹{expiry['returnable_value']:.0f}), "
                f"{len(expiry['expiring_soon'])} items 30 din mein expire, {buy_count} buy suggestions ready."
            ),
        }


# --- F2, F5, F7, F10: Inventory, Barcode, Sales (FEFO), Dead Stock ---

@router.get("/inventory/{shop_id}")
def list_inventory(
    shop_id: int,
    search: str = Query("", max_length=100),
    status: str = Query("all"),
    category: str = Query("all"),
) -> dict[str, Any]:
    with db_session() as conn:
        items = get_stock_list(conn, shop_id, search=search, status_filter=status, category=category)
        cats = [
            r["category"]
            for r in conn.execute(
                "SELECT DISTINCT category FROM products WHERE shop_id = ? ORDER BY category ASC",
                (shop_id,),
            ).fetchall()
        ]
        return {"items": items, "categories": cats}


@router.get("/categories/{shop_id}")
def list_categories(shop_id: int) -> dict[str, Any]:
    """Use-based categories for this shop's type (what an item treats/is used for)."""
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        return {"shop_type": shop["type"], "categories": CATEGORIES_BY_SHOP_TYPE.get(shop["type"], [GENERAL])}


@router.get("/products/{shop_id}/lookup")
def barcode_lookup(shop_id: int, barcode: str = Query(..., min_length=1)) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT p.*, COALESCE(SUM(b.qty), 0) AS total_qty
            FROM products p
            LEFT JOIN batches b ON b.product_id = p.id AND b.qty > 0
            WHERE p.shop_id = ? AND p.barcode = ?
            GROUP BY p.id
            """,
            (shop_id, barcode.strip()),
        ).fetchone()
        if not row:
            return {"found": False, "barcode": barcode.strip()}
        return {"found": True, "product": dict(row)}


@router.post("/inventory/batch")
def create_batch(req: ProductBatchCreate) -> dict[str, Any]:
    with db_session() as conn:
        try:
            return add_product_batch(conn, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sales")
def create_sale(req: SaleCreateRequest) -> dict[str, Any]:
    with db_session() as conn:
        try:
            return record_sale(conn, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/unmet-requests")
def create_unmet_request(req: UnmetRequestCreate) -> dict[str, Any]:
    with db_session() as conn:
        return record_unmet_request(conn, req)


@router.get("/inventory/{shop_id}/dead-stock")
def dead_stock_report(shop_id: int, inactive_days: int = Query(60, ge=15, le=365)) -> dict[str, Any]:
    with db_session() as conn:
        items = get_dead_stock(conn, shop_id, inactive_days=inactive_days)
        return {"inactive_days": inactive_days, "items": items}


# --- Suppliers & F3: Expiry & Return Assistant ---

@router.get("/suppliers/{shop_id}")
def list_suppliers(shop_id: int) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM suppliers WHERE shop_id = ? ORDER BY name ASC", (shop_id,)).fetchall()
        return [dict(r) for r in rows]


@router.post("/suppliers")
def create_supplier(req: SupplierCreate) -> dict[str, Any]:
    with db_session() as conn:
        cur = conn.execute(
            "INSERT INTO suppliers (shop_id, name, phone, return_window_days) VALUES (?, ?, ?, ?)",
            (req.shop_id, req.name.strip(), req.phone.strip(), req.return_window_days),
        )
        return {"id": cur.lastrowid, "name": req.name.strip(), "return_window_days": req.return_window_days}


@router.patch("/suppliers/{supplier_id}")
def update_supplier(supplier_id: int, req: SupplierUpdate) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE id = ?", (supplier_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Supplier not found")
        name = req.name if req.name is not None else row["name"]
        phone = req.phone if req.phone is not None else row["phone"]
        window = req.return_window_days if req.return_window_days is not None else row["return_window_days"]
        conn.execute(
            "UPDATE suppliers SET name = ?, phone = ?, return_window_days = ? WHERE id = ?",
            (name, phone, window, supplier_id),
        )
        return {"id": supplier_id, "name": name, "phone": phone, "return_window_days": window}


@router.get("/expiry/{shop_id}")
def expiry_summary(shop_id: int) -> dict[str, Any]:
    with db_session() as conn:
        return get_expiry_summary(conn, shop_id)


@router.post("/returns")
def submit_return_claim(req: ReturnClaimCreate) -> dict[str, Any]:
    with db_session() as conn:
        try:
            return create_return_claim(conn, req.shop_id, req.supplier_id, req.batch_ids, req.mark_returned)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- F4 & F6: Voice-to-Data & Bill Scanning OCR ---

@router.post("/voice/parse")
def voice_parse(req: VoiceParseRequest) -> dict[str, Any]:
    with db_session() as conn:
        return parse_voice_transcript(conn, req.shop_id, req.transcript)


@router.post("/bill/parse")
def bill_parse(req: BillParseRequest) -> dict[str, Any]:
    with db_session() as conn:
        return parse_bill_text(conn, req.shop_id, req.raw_text)


@router.post("/bill/confirm")
def bill_confirm(req: BillConfirmRequest) -> dict[str, Any]:
    # Validate every row before writing anything, so a bad row can't leave a half-imported bill.
    bad_rows = []
    for idx, item in enumerate(req.items, 1):
        try:
            parse_expiry_date(item.expiry_date)
        except ValueError:
            bad_rows.append(f"row {idx} ({item.product_name}): expiry '{item.expiry_date}'")
    if bad_rows:
        raise HTTPException(status_code=400, detail="Fix expiry dates before saving: " + "; ".join(bad_rows))
    with db_session() as conn:
        added: list[dict[str, Any]] = []
        for item in req.items:
            res = add_product_batch(
                conn,
                ProductBatchCreate(
                    shop_id=req.shop_id,
                    product_name=item.product_name,
                    category=item.category,
                    unit=item.unit,
                    mrp=item.mrp,
                    supplier_name=req.supplier_name,
                    batch_no=item.batch_no,
                    expiry_date=item.expiry_date,
                    qty=item.qty,
                    purchase_price=item.purchase_price,
                ),
            )
            added.append(res)
        return {"added_count": len(added), "items": added}


# --- F8: Weather & Season Tips ---

@router.get("/weather/{shop_id}")
async def weather_tips(shop_id: int, live: bool = Query(False)) -> dict[str, Any]:
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        sync_info = {"source": "offline-cache", "days_updated": 0}
        if live:
            sync_info = await refresh_weather_from_open_meteo(conn, float(shop["lat"]), float(shop["lng"]))
        tips = get_weather_and_tips(conn, shop_id)
        tips["sync"] = sync_info
        return tips


# --- F9: Demand Forecasting & Buy Suggestions ---

@router.get("/forecast/{shop_id}")
def forecast_suggestions(shop_id: int, horizon_days: int = Query(7, ge=1, le=30)) -> dict[str, Any]:
    with db_session() as conn:
        return generate_buy_suggestions(conn, shop_id, horizon_days=horizon_days)


@router.post("/forecast/suggestion/{suggestion_id}/action")
def act_on_suggestion(suggestion_id: int, req: BuySuggestionAction) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM buy_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Suggestion not found")
        new_qty = req.edited_qty if (req.status == "edited" and req.edited_qty is not None) else row["qty"]
        conn.execute(
            "UPDATE buy_suggestions SET status = ?, qty = ? WHERE id = ?",
            (req.status, new_qty, suggestion_id),
        )
        return {"suggestion_id": suggestion_id, "status": req.status, "qty": new_qty}


# --- F12: Market Price Tracker ---

@router.get("/prices")
def list_prices(
    category: str = Query("all"),
    location: str = Query("Jaipur"),
) -> dict[str, Any]:
    with db_session() as conn:
        items = get_market_prices(conn, category=category, location=location)
        return {"location": location, "items": items}


@router.post("/prices")
def submit_price_point(req: PricePointCreate) -> dict[str, Any]:
    with db_session() as conn:
        return add_price_point(conn, req)


# --- F13: Offline Sync Batch ---

@router.post("/sync")
def sync_offline_actions(req: SyncBatchRequest) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    with db_session() as conn:
        for action in req.actions:
            # Each queued action runs in its own savepoint: if it fails (e.g. a sale with
            # too little stock), its partial writes are rolled back instead of being
            # committed along with the actions that succeeded.
            conn.execute("SAVEPOINT sync_action")
            try:
                if action.action_type == "add_batch":
                    res = add_product_batch(conn, ProductBatchCreate(shop_id=req.shop_id, **action.payload))
                elif action.action_type == "record_sale":
                    res = record_sale(conn, SaleCreateRequest(shop_id=req.shop_id, **action.payload))
                elif action.action_type == "unmet_request":
                    res = record_unmet_request(conn, UnmetRequestCreate(shop_id=req.shop_id, **action.payload))
                elif action.action_type == "buy_action":
                    sug_id = int(action.payload["suggestion_id"])
                    status = action.payload["status"]
                    conn.execute(
                        "UPDATE buy_suggestions SET status = ? WHERE id = ? AND shop_id = ?",
                        (status, sug_id, req.shop_id),
                    )
                    res = {"suggestion_id": sug_id, "status": status}
                else:
                    raise ValueError(f"Unsupported action_type: {action.action_type}")
                conn.execute("RELEASE SAVEPOINT sync_action")
                results.append({"client_id": action.client_id, "ok": True, "result": res})
            except Exception as exc:
                conn.execute("ROLLBACK TO SAVEPOINT sync_action")
                conn.execute("RELEASE SAVEPOINT sync_action")
                results.append({"client_id": action.client_id, "ok": False, "error": str(exc)})
    return {"synced_count": sum(1 for r in results if r["ok"]), "results": results}
