from __future__ import annotations

import difflib
import math
import re
import sqlite3
from datetime import date
from typing import Any

from app.clock import today_ist
from app.services.categories import classify_product
from app.services.expiry import parse_expiry_date

HINDI_NUMBERS = {
    "ek": 1, "one": 1,
    "do": 2, "two": 2,
    "teen": 3, "three": 3,
    "char": 4, "chaar": 4, "four": 4,
    "paanch": 5, "panch": 5, "five": 5,
    "chhe": 6, "che": 6, "six": 6,
    "saat": 7, "seven": 7,
    "aath": 8, "eight": 8,
    "nau": 9, "nine": 9,
    "das": 10, "ten": 10,
    "gyarah": 11, "barah": 12, "pandrah": 15, "bees": 20,
    "pachees": 25, "tees": 30, "chalis": 40, "pachas": 50, "sau": 100,
}

UNIT_ALIASES = {
    "patte": "strip", "patta": "strip", "strip": "strip", "strips": "strip",
    "bottle": "bottle", "bottles": "bottle", "shishi": "bottle",
    "sachet": "sachet", "sachets": "sachet", "pudiya": "sachet",
    "vial": "vial", "vials": "vial",
    "tube": "tube", "tubes": "tube",
    "tablet": "tablet", "tablets": "tablet", "goli": "tablet",
    "kg": "kg", "kilo": "kg",
    "packet": "packet", "pack": "packet", "dabba": "box", "box": "box",
}

MONTH_NAMES_RE = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)


def fuzzy_match_product(
    conn: sqlite3.Connection,
    shop_id: int,
    text: str,
) -> tuple[dict[str, Any] | None, float]:
    rows = conn.execute(
        "SELECT id, name, category, unit, mrp FROM products WHERE shop_id = ?",
        (shop_id,),
    ).fetchall()
    if not rows:
        return None, 0.0

    q = text.lower().strip()
    q_tokens = [t for t in re.split(r"[\s,()]+", q) if t]
    q_words = [t for t in q_tokens if _is_distinctive(t)]
    q_numbers = {t for t in q_tokens if t.isdigit()}
    best_row: sqlite3.Row | None = None
    best_score = 0.0

    for row in rows:
        pname = row["name"].lower()
        if re.search(rf"(?<![a-z0-9]){re.escape(pname)}(?![a-z0-9])", q):
            score = 0.98
        else:
            p_tokens = [t for t in re.split(r"[\s,()]+", pname) if t]
            # Match on brand/drug words only. Quantities ("10"), units ("ml", "patte") and
            # forms ("syrup", "tablet") are shared by many products, so they must not count:
            # before, "Crocin, 10 patte" matched "Cetirizine 10" and "Ascoril syrup" matched
            # "Benadryl Syrup".
            p_words = [t for t in p_tokens if _is_distinctive(t)]
            if not p_words:
                score = 0.0
            else:
                overlap = sum(
                    1 for pw in p_words
                    if any(pw == qw or difflib.SequenceMatcher(None, pw, qw).ratio() >= 0.85 for qw in q_words)
                )
                score = (overlap / len(p_words)) * 0.95
                # Same brand but the product's strength/size number isn't in the sentence
                # ("Pan D" vs "Pan 40"): keep the guess but below the confidence bar, so the
                # owner is asked to check it.
                p_numbers = {t for t in p_tokens if t.isdigit()}
                if score > 0 and p_numbers and not (p_numbers & q_numbers):
                    score = min(score, 0.7)

        if score > best_score:
            best_score = score
            best_row = row

    if best_row and best_score >= 0.6:
        return dict(best_row), round(best_score, 2)
    return None, round(best_score, 2)


_GENERIC_WORDS = {
    "syrup", "tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps", "gel", "cream",
    "powder", "drops", "injection", "ointment", "lotion", "spray", "strip", "strips", "patte", "patta",
    "bottle", "bottles", "sachet", "sachets", "tube", "tubes", "vial", "vials", "box", "pack", "packet",
    "ml", "mg", "gm", "g", "kg", "litre", "ltr", "vet", "batch", "expiry", "exp", "rate", "rs", "rupaye",
    "rupees", "becha", "bech", "sold", "sale", "kitna", "bacha", "hai", "add", "stock", "from", "se",
}


def _is_distinctive(token: str) -> bool:
    """A word that identifies a product (brand or drug name), not a number, unit or form."""
    t = token.strip(".:-?#")
    if len(t) < 2 or t in _GENERIC_WORDS or t in HINDI_NUMBERS:
        return False
    return not re.fullmatch(r"\d+(?:\.\d+)?(?:ml|mg|gm|g|kg)?", t)


def _extract_number_before_unit(text: str) -> tuple[float | None, str | None]:
    unit_pattern = "|".join(sorted(UNIT_ALIASES.keys(), key=len, reverse=True))
    m = re.search(rf"\b(\d+(?:\.\d+)?)\s*({unit_pattern})\b", text, re.IGNORECASE)
    if m:
        return float(m.group(1)), UNIT_ALIASES[m.group(2).lower()]

    num_words = "|".join(HINDI_NUMBERS.keys())
    m2 = re.search(rf"\b({num_words})\s*({unit_pattern})\b", text, re.IGNORECASE)
    if m2:
        return float(HINDI_NUMBERS[m2.group(1).lower()]), UNIT_ALIASES[m2.group(2).lower()]

    # Fallback: standalone quantity after comma or at start ("2 Dolo")
    m3 = re.search(rf"(?:^|,)\s*(\d+(?:\.\d+)?)\b", text)
    if m3:
        return float(m3.group(1)), None

    m4 = re.search(rf"\b({num_words})\b", text, re.IGNORECASE)
    if m4:
        return float(HINDI_NUMBERS[m4.group(1).lower()]), None

    return None, None


_NAME_NOISE_WORDS = (
    r"add|becha|bech|bechi|beche|sold|sale|stock|rate|batch|expiry|exp|kitna|kitni|kitne|bacha|bachi|"
    r"bache|hai|hain|kya|how|much|available|rupaye|rupees|rs|liya|liye|kharida|aaya|diya|se|from"
)


def _clean_product_name(text: str) -> str:
    """'5 kilo Tamatar becha' -> 'Tamatar'; 'Palak kitna bacha hai?' -> 'Palak'."""
    unit_pattern = "|".join(sorted((re.escape(u) for u in UNIT_ALIASES), key=len, reverse=True))
    hindi_nums = "|".join(sorted(HINDI_NUMBERS, key=len, reverse=True))
    t = re.sub(r"(?:rate|price|rs\.?|₹)\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:rupaye|rupees|rs)\b", " ", text, flags=re.IGNORECASE)
    t = re.sub(rf"\b(\d+(?:\.\d+)?|{hindi_nums})\s*({unit_pattern})\b", " ", t, flags=re.IGNORECASE)
    t = re.sub(rf"\b({_NAME_NOISE_WORDS})\b", " ", t, flags=re.IGNORECASE)
    t = re.sub(r"(?<![A-Za-z])\d+(?:\.\d+)?(?![A-Za-z])", " ", t) if not re.search(r"[A-Za-z]+\s*\d+\b", t) else t
    t = re.sub(r"[?.!:]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ,-")


def parse_voice_transcript(
    conn: sqlite3.Connection,
    shop_id: int,
    transcript: str,
) -> dict[str, Any]:
    """Parse Hindi/Hinglish/English stock, sale, or query voice commands into editable JSON."""
    raw = transcript.strip()
    lower = raw.lower()

    # Detect intent
    if any(w in lower for w in ("kitna", "bacha", "kya hai", "how much", "stock check", "available")):
        intent = "stock_query"
    elif any(w in lower for w in ("becha", "bech", "sale", "sold", "bik", "diya")):
        intent = "record_sale"
    else:
        intent = "add_stock"

    matched_product, match_score = fuzzy_match_product(conn, shop_id, raw)

    # Extract batch
    batch_no = ""
    bm = re.search(r"\bbatch\s*(?:no\.?|number)?\s*[:#-]?\s*([A-Za-z0-9-]+)", raw, re.IGNORECASE)
    if bm:
        batch_no = bm.group(1).upper()

    # Extract expiry
    expiry_iso = ""
    expiry_display = ""
    em_month = re.search(rf"\b(?:exp(?:iry)?\s*)?({MONTH_NAMES_RE})\s+(\d{{2,4}})\b", raw, re.IGNORECASE)
    em_slash = re.search(r"\b(?:exp(?:iry)?\s*)?(\d{1,2}[/-]\d{2,4})\b", raw, re.IGNORECASE)
    if em_month:
        expiry_display = f"{em_month.group(1)} {em_month.group(2)}"
        try:
            expiry_iso = parse_expiry_date(expiry_display).isoformat()
        except ValueError:
            expiry_iso = ""
    elif em_slash:
        expiry_display = em_slash.group(1)
        try:
            expiry_iso = parse_expiry_date(expiry_display).isoformat()
        except ValueError:
            expiry_iso = ""

    # Extract price / rate
    price: float | None = None
    pm = re.search(r"(?:rate|price|rs\.?|₹)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:rupaye|rupees|rs)\b", lower)
    if pm:
        price = float(pm.group(1) or pm.group(2))

    # Extract supplier (default: the shop's first supplier, e.g. "Primary Distributor")
    first_sup = conn.execute(
        "SELECT name FROM suppliers WHERE shop_id = ? ORDER BY id LIMIT 1", (shop_id,)
    ).fetchone()
    supplier_name = first_sup["name"] if first_sup else ""
    sm = re.search(r"(?:from|supplier|se)\s+([A-Za-z0-9 &]+?)(?:,|$)", raw, re.IGNORECASE)
    if sm:
        supplier_name = sm.group(1).strip()

    # Extract qty + unit
    qty, unit = _extract_number_before_unit(raw)

    # Product name fallback if no catalogue match
    if matched_product:
        product_name = matched_product["name"]
        unit = unit or matched_product["unit"]
    else:
        product_name = _clean_product_name(raw.split(",")[0]) or _clean_product_name(raw) or raw

    # Handle stock query directly for convenience
    stock_answer = None
    if intent == "stock_query" and matched_product:
        row = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) AS total_qty FROM batches WHERE product_id = ? AND qty > 0",
            (matched_product["id"],),
        ).fetchone()
        total_qty = float(row["total_qty"]) if row else 0.0
        stock_answer = f"{matched_product['name']}: {total_qty:g} {matched_product['unit']} in stock"

    # "5 kilo tamatar 150 rupaye me becha": is Rs 150 for all of it or per kilo? Take the
    # reading closer to the item's usual price. The owner sees and can correct it.
    usual = 0.0
    if matched_product:
        usual = float(matched_product["mrp"]) if intent == "record_sale" else _last_cost(conn, matched_product["id"])
    per_unit = re.search(
        r"\b(rate|price|per|har|bhav|bhaav|hisaab|hisab)\b|(rupaye|rupees|rs)\s*(kilo|kg|patta|patte|strip|piece|pc|packet|litre|dozen)\b",
        lower,
    )
    if price and qty and qty > 1 and usual > 0 and not per_unit:
        if abs(math.log(price / qty / usual)) < abs(math.log(price / usual)):
            price = round(price / qty, 2)

    low_confidence: list[str] = []
    if match_score < 0.75:
        low_confidence.append("product_name")
    if intent == "add_stock":
        if not batch_no:
            low_confidence.append("batch_no")
        if not expiry_iso:
            low_confidence.append("expiry_date")
        if price is None:
            low_confidence.append("purchase_price")
    if qty is None:
        low_confidence.append("qty")

    return {
        "intent": intent,
        "transcript": raw,
        "matched_product_id": matched_product["id"] if matched_product else None,
        "match_score": match_score,
        "extracted": {
            "product_name": product_name,
            "category": matched_product["category"] if matched_product else classify_product(product_name),
            "qty": qty if qty is not None else 1.0,
            "unit": unit or "strip",
            "batch_no": batch_no,
            "expiry_date": expiry_iso or expiry_display,
            "purchase_price": price if price is not None else 0.0,
            "supplier_name": supplier_name,
        },
        "low_confidence_fields": low_confidence,
        "requires_confirmation": True,
        "stock_answer": stock_answer,
    }


def _last_cost(conn: sqlite3.Connection, product_id: int) -> float:
    """What the shop paid last time (0 if unknown, so the owner fills it in)."""
    row = conn.execute(
        "SELECT purchase_price FROM batches WHERE product_id = ? AND purchase_price > 0 ORDER BY received_at DESC, id DESC LIMIT 1",
        (product_id,),
    ).fetchone()
    return float(row[0]) if row else 0.0


def parse_bill_text(
    conn: sqlite3.Connection,
    shop_id: int,
    raw_text: str,
) -> dict[str, Any]:
    """Parse OCR text from a distributor purchase bill into editable line items."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    supplier_name = lines[0].title() if lines else "Gupta Pharma Distributors"
    invoice_no = ""
    invoice_date = today_ist().isoformat()

    for ln in lines[:4]:
        inv_m = re.search(r"INV(?:OICE)?\s*[:#-]?\s*([A-Za-z0-9-]+)", ln, re.IGNORECASE)
        if inv_m:
            invoice_no = inv_m.group(1)
        dt_m = re.search(r"(\d{2}[/-]\d{2}[/-]\d{2,4})", ln)
        if dt_m:
            try:
                invoice_date = parse_expiry_date(dt_m.group(1)).isoformat()
            except ValueError:
                pass

    items: list[dict[str, Any]] = []
    # Match lines like: DOLO 650 15S  B:AB123 03/27  10  28.00
    line_re = re.compile(
        r"^(?P<name>.+?)\s+B:(?P<batch>[A-Za-z0-9-]+)\s+(?P<exp>\d{1,2}[/-]\d{2,4})\s+(?P<qty>\d+(?:\.\d+)?)(?:\s+(?P<rate>\d+(?:\.\d+)?))?$",
        re.IGNORECASE,
    )
    for ln in lines:
        if ln.startswith("---") or "TOTAL" in ln.upper() or "INV" in ln.upper():
            continue
        m = line_re.match(ln)
        if not m:
            continue
        raw_name = m.group("name").strip()
        batch_no = m.group("batch").upper()
        exp_raw = m.group("exp")
        qty = float(m.group("qty"))
        rate = float(m.group("rate")) if m.group("rate") else 0.0

        matched, score = fuzzy_match_product(conn, shop_id, raw_name)
        try:
            exp_iso = parse_expiry_date(exp_raw).isoformat()
        except ValueError:
            exp_iso = exp_raw

        needs_review = score < 0.7 or len(batch_no) < 4 or rate == 0.0
        items.append(
            {
                "product_name": matched["name"] if matched else raw_name.title(),
                "matched_product_id": matched["id"] if matched else None,
                "category": matched["category"] if matched else classify_product(raw_name),
                "unit": matched["unit"] if matched else "strip",
                "batch_no": batch_no,
                "expiry_date": exp_iso,
                "qty": qty,
                "purchase_price": rate if rate > 0 else (_last_cost(conn, matched["id"]) if matched else 0.0),
                "confidence": score,
                "needs_review": needs_review,
            }
        )

    return {
        "supplier_name": supplier_name,
        "invoice_no": invoice_no,
        "date": invoice_date,
        "items": items,
        "requires_confirmation": True,
    }
