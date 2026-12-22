from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any, Optional

import time

from fastapi import APIRouter, Depends, HTTPException, Query

from app.clock import today_ist
from app.auth import Auth, create_session, get_auth, hash_pin, normalize_phone, require_shop, verify_pin
from app.db import db_session
from app.schemas import (
    BillConfirmRequest,
    BillParseRequest,
    BuySuggestionAction,
    LocationUpdate,
    LoginRequest,
    PlanActionCreate,
    PricePointCreate,
    PriceUpdate,
    ProductBatchCreate,
    RegisterRequest,
    ReturnClaimCreate,
    SaleCreateRequest,
    ShopSetupRequest,
    SupplierCreate,
    SupplierUpdate,
    SyncBatchRequest,
    UnmetRequestCreate,
    VoiceParseRequest,
    WastageCreate,
)
from app.seed import DEMO_PHONE, is_demo_shop, refresh_demo_if_stale
from app.services.advisor import build_plan, record_plan_action
from app.services.categories import CATEGORIES_BY_SHOP_TYPE, GENERAL
from app.services.expiry import create_return_claim, get_expiry_summary, parse_expiry_date
from app.services.forecasting import generate_buy_suggestions, open_shop
from app.services.insights import analyze_shop
from app.services.inventory import (
    add_product_batch,
    get_dead_stock,
    get_stock_list,
    record_sale,
    record_unmet_request,
    record_wastage,
)
from app.services.prices import add_price_point, get_market_prices, get_own_purchase_prices
from app.services.voice_ocr import parse_bill_text, parse_voice_transcript
from app.services.weather import ensure_recent_weather, get_weather_and_tips, refresh_weather_from_open_meteo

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


# --- F1: Phone + PIN login, shop setup & DPDP privacy ---

# Simple brute-force protection: 5 wrong PINs locks that phone for 10 minutes.
_FAILED_LOGINS: dict[str, list[float]] = {}
_MAX_FAILS, _LOCK_SECONDS = 5, 600


def _check_lock(phone: str) -> None:
    now = time.time()
    recent = [t for t in _FAILED_LOGINS.get(phone, []) if now - t < _LOCK_SECONDS]
    _FAILED_LOGINS[phone] = recent
    if len(recent) >= _MAX_FAILS:
        raise HTTPException(status_code=429, detail="Too many wrong PINs. Try again in 10 minutes.")


def _consent_json(shared: bool, analytics: bool) -> str:
    return json.dumps({"shared_model": shared, "analytics": analytics, "accepted_at": today_ist().isoformat()})


@router.post("/auth/register")
def register(req: RegisterRequest) -> dict[str, Any]:
    """New shop owner: phone + PIN + shop details. Returns a login token."""
    phone = normalize_phone(req.phone)
    with db_session() as conn:
        user = conn.execute("SELECT id, pin_hash FROM users WHERE phone = ?", (phone,)).fetchone()
        if user and user["pin_hash"]:
            raise HTTPException(status_code=409, detail="This number is already registered. Please log in with your PIN.")
        consent = _consent_json(req.consent_shared_model, req.consent_analytics)
        if user:
            user_id = int(user["id"])
            conn.execute(
                "UPDATE users SET name = ?, language = ?, consent_flags = ?, pin_hash = ? WHERE id = ?",
                (req.owner_name.strip(), req.language, consent, hash_pin(req.pin), user_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO users (phone, name, language, consent_flags, pin_hash) VALUES (?, ?, ?, ?, ?)",
                (phone, req.owner_name.strip(), req.language, consent, hash_pin(req.pin)),
            )
            user_id = int(cur.lastrowid)
        shop = conn.execute("SELECT id FROM shops WHERE owner_id = ?", (user_id,)).fetchone()
        if shop:
            shop_id = int(shop["id"])
        else:
            cur = conn.execute(
                "INSERT INTO shops (owner_id, name, type, lat, lng, address) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, req.shop_name.strip(), req.shop_type, req.lat, req.lng, req.address),
            )
            shop_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO suppliers (shop_id, name, return_window_days) VALUES (?, ?, ?)",
                (shop_id, "Mandi" if req.shop_type == "vendor" else "Primary Distributor",
                 req.default_return_window_days if req.shop_type in ("pharmacy", "vet") else 0),
            )
        token = create_session(conn, user_id)
        return {"token": token, "user_id": user_id, "shop_id": shop_id, "shop": _get_shop_context(conn, shop_id)}


@router.post("/auth/login")
def login(req: LoginRequest) -> dict[str, Any]:
    phone = normalize_phone(req.phone)
    _check_lock(phone)
    with db_session() as conn:
        user = conn.execute("SELECT id, pin_hash FROM users WHERE phone = ?", (phone,)).fetchone()
        if not user or not user["pin_hash"] or not verify_pin(req.pin, user["pin_hash"]):
            _FAILED_LOGINS.setdefault(phone, []).append(time.time())
            raise HTTPException(status_code=401, detail="Wrong phone number or PIN")
        _FAILED_LOGINS.pop(phone, None)
        if phone == DEMO_PHONE:
            refresh_demo_if_stale(conn)
        token = create_session(conn, int(user["id"]))
        shop = conn.execute("SELECT id FROM shops WHERE owner_id = ? ORDER BY id LIMIT 1", (user["id"],)).fetchone()
        return {"token": token, "user_id": int(user["id"]), "shop_id": shop["id"] if shop else None}


@router.post("/auth/logout")
def logout(auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    with db_session() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (auth.user_id,))
    return {"logged_out": True}


@router.get("/auth/me")
def me(auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    with db_session() as conn:
        shop = _get_shop_context(conn, auth.shop_id) if auth.shop_id else None
    return {"user_id": auth.user_id, "shop_id": auth.shop_id, "shop": shop}


@router.post("/shop/setup")
def setup_shop(req: ShopSetupRequest, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """Update the logged-in owner's shop details."""
    with db_session() as conn:
        conn.execute(
            "UPDATE users SET name = ?, language = ?, consent_flags = ? WHERE id = ?",
            (req.owner_name.strip(), req.language, _consent_json(req.consent_shared_model, req.consent_analytics), auth.user_id),
        )
        existing_shop = conn.execute("SELECT id FROM shops WHERE owner_id = ?", (auth.user_id,)).fetchone()
        if existing_shop:
            shop_id = int(existing_shop["id"])
            conn.execute(
                "UPDATE shops SET name = ?, type = ?, lat = ?, lng = ?, address = ? WHERE id = ?",
                (req.shop_name.strip(), req.shop_type, req.lat, req.lng, req.address, shop_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO shops (owner_id, name, type, lat, lng, address) VALUES (?, ?, ?, ?, ?, ?)",
                (auth.user_id, req.shop_name.strip(), req.shop_type, req.lat, req.lng, req.address),
            )
            shop_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO suppliers (shop_id, name, return_window_days) VALUES (?, ?, ?)",
                (shop_id, "Primary Distributor", req.default_return_window_days),
            )
        return _get_shop_context(conn, shop_id)


@router.get("/shop/{shop_id}")
def get_shop(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        return _get_shop_context(conn, shop_id)


@router.post("/shop/{shop_id}/location")
def set_shop_location(shop_id: int, req: LocationUpdate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """Where the shop is, used only for its weather forecast."""
    require_shop(auth, shop_id)
    with db_session() as conn:
        # About 1 km precision is plenty for weather
        conn.execute("UPDATE shops SET lat = ?, lng = ? WHERE id = ?", (round(req.lat, 2), round(req.lng, 2), shop_id))
    return {"saved": True}


@router.get("/shop/{shop_id}/export")
def export_shop_data(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """DPDP Act 2023 compliance: full JSON data export for the shop owner."""
    require_shop(auth, shop_id)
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
        wastage = [dict(r) for r in conn.execute("SELECT * FROM wastage WHERE shop_id = ?", (shop_id,)).fetchall()]
        return {
            "exported_at": today_ist().isoformat(),
            "shop": shop,
            "suppliers": suppliers,
            "products": products,
            "batches": batches,
            "sales": sales,
            "wastage": wastage,
        }


@router.delete("/shop/{shop_id}/data")
def delete_shop_data(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """DPDP Act 2023 compliance: erase the shop and its owner's personal record.

    Deleting the user row cascades (ON DELETE CASCADE) to the shop and every table that
    references it: suppliers, products, batches, sales, purchases, returns, alerts,
    stock-outs, unmet requests, forecasts and buy suggestions.
    """
    require_shop(auth, shop_id)
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        conn.execute("DELETE FROM users WHERE id = ?", (shop["owner_id"],))
        return {"deleted": True, "shop_id": shop_id}


def _prices_for(conn: sqlite3.Connection, shop_id: int, category: str) -> dict[str, Any]:
    if is_demo_shop(conn, shop_id):
        return {"sample": True, "items": get_market_prices(conn, category=category)}
    return {"sample": False, "items": get_own_purchase_prices(conn, shop_id, category)}


# --- F11: Home Daily Summary ---

@router.get("/dashboard/{shop_id}")
def get_dashboard(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        ensure_recent_weather(conn, shop_id)
        model = open_shop(conn, shop_id)
        # The slow part comes before anything is written, so other shops can keep saving
        plan = build_plan(conn, shop_id, shop=model)
        expiry = get_expiry_summary(conn, shop_id)
        weather = get_weather_and_tips(conn, shop_id)
        prices = _prices_for(conn, shop_id, "all")["items"]
        health = analyze_shop(conn, shop_id, days=30, shop=model)
        forecast = generate_buy_suggestions(conn, shop_id, shop=model)
        next_step = plan["steps"][0] if plan["steps"] else None

        total_units_row = conn.execute(
            """
            SELECT COALESCE(SUM(b.qty), 0) AS total_units, COUNT(DISTINCT p.id) AS sku_count
            FROM products p
            LEFT JOIN batches b ON b.product_id = p.id AND b.qty > 0
            WHERE p.shop_id = ?
            """,
            (shop_id,),
        ).fetchone()

        buy_count = sum(1 for s in forecast["suggestions"] if s["suggested_qty"] > 0 and s["status"] == "pending")
        min_return_days = min((x["days_to_deadline"] for x in expiry["return_items"]), default=None)

        return {
            "shop": shop,
            "today": today_ist().isoformat(),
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
            "health": {
                "money_lost": health["summary"]["money_lost"],
                "profit_missed": health["summary"]["profit_missed"],
                "money_at_risk": health["summary"]["money_at_risk"],
                "top_issue": health["issues"][0]["title"] if health["issues"] else None,
                "top_action": next_step["title"] if next_step else None,
                "top_action_hi": next_step["title_hi"] if next_step else None,
                "steps_count": len(plan["steps"]),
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
    auth: Auth = Depends(get_auth),
) -> dict[str, Any]:
    require_shop(auth, shop_id)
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
def list_categories(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """Use-based categories for this shop's type (what an item treats/is used for)."""
    require_shop(auth, shop_id)
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        return {"shop_type": shop["type"], "categories": CATEGORIES_BY_SHOP_TYPE.get(shop["type"], [GENERAL])}


@router.get("/products/{shop_id}/lookup")
def barcode_lookup(shop_id: int, barcode: str = Query(..., min_length=1), auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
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
def create_batch(req: ProductBatchCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        try:
            return add_product_batch(conn, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sales")
def create_sale(req: SaleCreateRequest, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        try:
            return record_sale(conn, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/unmet-requests")
def create_unmet_request(req: UnmetRequestCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        return record_unmet_request(conn, req)


@router.get("/inventory/{shop_id}/dead-stock")
def dead_stock_report(shop_id: int, inactive_days: int = Query(60, ge=15, le=365), auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        items = get_dead_stock(conn, shop_id, inactive_days=inactive_days)
        return {"inactive_days": inactive_days, "items": items}


# --- Suppliers & F3: Expiry & Return Assistant ---

@router.get("/suppliers/{shop_id}")
def list_suppliers(shop_id: int, auth: Auth = Depends(get_auth)) -> list[dict[str, Any]]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM suppliers WHERE shop_id = ? ORDER BY name ASC", (shop_id,)).fetchall()
        return [dict(r) for r in rows]


@router.post("/suppliers")
def create_supplier(req: SupplierCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        cur = conn.execute(
            "INSERT INTO suppliers (shop_id, name, phone, return_window_days) VALUES (?, ?, ?, ?)",
            (req.shop_id, req.name.strip(), req.phone.strip(), req.return_window_days),
        )
        return {"id": cur.lastrowid, "name": req.name.strip(), "return_window_days": req.return_window_days}


@router.patch("/suppliers/{supplier_id}")
def update_supplier(supplier_id: int, req: SupplierUpdate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    my_shop = require_shop(auth)
    with db_session() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE id = ? AND shop_id = ?", (supplier_id, my_shop)).fetchone()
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
def expiry_summary(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        return get_expiry_summary(conn, shop_id)


@router.post("/returns")
def submit_return_claim(req: ReturnClaimCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        try:
            return create_return_claim(conn, req.shop_id, req.supplier_id, req.batch_ids, req.mark_returned)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- F4 & F6: Voice-to-Data & Bill Scanning OCR ---

@router.post("/voice/parse")
def voice_parse(req: VoiceParseRequest, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        return parse_voice_transcript(conn, req.shop_id, req.transcript)


@router.post("/bill/parse")
def bill_parse(req: BillParseRequest, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        return parse_bill_text(conn, req.shop_id, req.raw_text)


@router.post("/bill/confirm")
def bill_confirm(req: BillConfirmRequest, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    # Validate every row before writing anything, so a bad row can't leave a half-imported bill.
    bad_rows = []
    for idx, item in enumerate(req.items, 1):
        if not item.expiry_date.strip():
            continue  # allowed for vendors/kirana; add_product_batch decides
        try:
            parse_expiry_date(item.expiry_date)
        except ValueError:
            bad_rows.append(f"row {idx} ({item.product_name}): expiry '{item.expiry_date}'")
    if bad_rows:
        raise HTTPException(status_code=400, detail="Fix expiry dates before saving: " + "; ".join(bad_rows))
    with db_session() as conn:
        added: list[dict[str, Any]] = []
        for idx, item in enumerate(req.items, 1):
            try:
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
            except ValueError as exc:
                # db_session rolls back the whole bill, so nothing is half-imported
                raise HTTPException(status_code=400, detail=f"row {idx} ({item.product_name}): {exc}") from exc
            added.append(res)
        return {"added_count": len(added), "items": added}


# --- F8: Weather & Season Tips ---

@router.get("/weather/{shop_id}")
async def weather_tips(shop_id: int, live: bool = Query(False), auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        shop = _get_shop_context(conn, shop_id)
        sync_info = {"source": "offline-cache", "days_updated": 0}
        located = float(shop["lat"]) != 0 or float(shop["lng"]) != 0
        if live and located and not is_demo_shop(conn, shop_id):
            sync_info = await refresh_weather_from_open_meteo(conn, float(shop["lat"]), float(shop["lng"]))
        else:
            ensure_recent_weather(conn, shop_id)
        tips = get_weather_and_tips(conn, shop_id)
        tips["location_known"] = located
        tips["sync"] = sync_info
        # Quantities come from the demand model, so this screen and Buy suggestions agree
        tips["suggested_items"] = [
            {
                "product_id": s["product_id"], "product_name": s["product_name"], "unit": s["unit"],
                "have_qty": s["have_qty"], "add_qty": s["suggested_qty"],
                "suggested_total": round(s["have_qty"] + s["suggested_qty"], 2),
            }
            for s in generate_buy_suggestions(conn, shop_id)["suggestions"]
            if s["category"] in tips["categories"] and s["suggested_qty"] > 0
        ]
        return tips


# --- Wastage & business health (loss analysis) ---

@router.post("/wastage")
def create_wastage(req: WastageCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
    with db_session() as conn:
        try:
            return record_wastage(conn, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/wastage/{shop_id}")
def list_wastage(shop_id: int, days: int = Query(30, ge=1, le=365), auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT w.date, p.name AS product_name, p.unit, SUM(w.qty) AS qty, SUM(w.value) AS value, w.reason
            FROM wastage w JOIN products p ON p.id = w.product_id
            WHERE w.shop_id = ? AND w.date >= date(?, ?)
            GROUP BY w.date, w.product_id, w.reason
            ORDER BY w.date DESC, value DESC
            """,
            (shop_id, today_ist().isoformat(), f"-{days} days"),
        ).fetchall()
        items = [dict(r) for r in rows]
        return {"days": days, "total_value": round(sum(i["value"] for i in items), 2), "items": items}


@router.get("/insights/{shop_id}")
def business_health(shop_id: int, days: int = Query(30, ge=7, le=365), auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """Where the shop is losing money, with a rupee value and fixes for each problem."""
    require_shop(auth, shop_id)
    with db_session() as conn:
        return analyze_shop(conn, shop_id, days=days)


@router.get("/plan/{shop_id}")
def profit_plan(shop_id: int, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """The owner's next steps, most valuable first, and whether losses are going down."""
    require_shop(auth, shop_id)
    with db_session() as conn:
        ensure_recent_weather(conn, shop_id)
        return build_plan(conn, shop_id)


@router.post("/plan/{shop_id}/action")
def act_on_plan(shop_id: int, req: PlanActionCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        record_plan_action(conn, shop_id, req.kind, req.items, req.status)
    return {"kind": req.kind, "status": req.status}


@router.post("/products/{product_id}/price")
def set_selling_price(product_id: int, req: PriceUpdate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """The owner's real selling price, replacing the app's cost + 18% guess."""
    my_shop = require_shop(auth)
    with db_session() as conn:
        cur = conn.execute(
            "UPDATE products SET mrp = ?, price_confirmed = 1, price_set_on = ? WHERE id = ? AND shop_id = ?",
            (req.price, today_ist().isoformat(), product_id, my_shop),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Item not found")
    return {"product_id": product_id, "price": req.price}


# --- F9: Demand Forecasting & Buy Suggestions ---

@router.get("/forecast/{shop_id}")
def forecast_suggestions(
    shop_id: int,
    # Leave out to use how often this shop really buys (daily for a vendor, weekly for a pharmacy)
    horizon_days: Optional[int] = Query(None, ge=1, le=30),
    auth: Auth = Depends(get_auth),
) -> dict[str, Any]:
    require_shop(auth, shop_id)
    with db_session() as conn:
        ensure_recent_weather(conn, shop_id)
        return generate_buy_suggestions(conn, shop_id, horizon_days=horizon_days)


@router.post("/forecast/suggestion/{suggestion_id}/action")
def act_on_suggestion(suggestion_id: int, req: BuySuggestionAction, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    my_shop = require_shop(auth)
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM buy_suggestions WHERE id = ? AND shop_id = ?", (suggestion_id, my_shop)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Suggestion not found")
        new_qty = req.edited_qty if (req.status == "edited" and req.edited_qty is not None) else row["qty"]
        conn.execute(
            "UPDATE buy_suggestions SET status = ?, qty = ?, acted_on = ? WHERE id = ?",
            (req.status, new_qty, today_ist().isoformat(), suggestion_id),
        )
        return {"suggestion_id": suggestion_id, "status": req.status, "qty": new_qty}


# --- F12: Market Price Tracker ---

@router.get("/prices")
def list_prices(category: str = Query("all"), auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    """What this shop paid recently. The demo shop shows clearly marked sample prices."""
    shop_id = require_shop(auth)
    with db_session() as conn:
        return _prices_for(conn, shop_id, category)


@router.post("/prices")
def submit_price_point(req: PricePointCreate, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    require_shop(auth)
    with db_session() as conn:
        return add_price_point(conn, req)


# --- F13: Offline Sync Batch ---

@router.post("/sync")
def sync_offline_actions(req: SyncBatchRequest, auth: Auth = Depends(get_auth)) -> dict[str, Any]:
    req.shop_id = require_shop(auth)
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
                elif action.action_type == "wastage":
                    res = record_wastage(conn, WastageCreate(shop_id=req.shop_id, **action.payload))
                elif action.action_type == "buy_action":
                    sug_id = int(action.payload["suggestion_id"])
                    status = action.payload["status"]
                    conn.execute(
                        "UPDATE buy_suggestions SET status = ?, acted_on = ? WHERE id = ? AND shop_id = ?",
                        (status, today_ist().isoformat(), sug_id, req.shop_id),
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
