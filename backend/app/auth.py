"""Phone + PIN login and per-request shop access checks.

Pilot-friendly: no SMS provider is needed. The owner picks a 4–6 digit PIN at sign-up.
PINs are stored as salted PBKDF2 hashes, never as plain text. Each login creates a
random session token that the app sends as `Authorization: Bearer <token>`.

Every shop-scoped endpoint uses `get_auth` and then `require_shop`, so an owner can only
read or change their own shop's data.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from typing import Optional

from fastapi import Header, HTTPException

from app.db import db_session

_ITERATIONS = 200_000


def hash_pin(pin: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), _ITERATIONS).hex()
    return f"pbkdf2${_ITERATIONS}${salt}${digest}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    check = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), int(iterations)).hex()
    return hmac.compare_digest(check, digest)


def normalize_phone(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    return "+" + digits


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, user_id))
    return token


@dataclass
class Auth:
    user_id: int
    shop_id: Optional[int]


def get_auth(authorization: str = Header(default="")) -> Auth:
    """FastAPI dependency: the signed-in user and their shop, or 401."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Please log in")
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT s.user_id, (SELECT id FROM shops WHERE owner_id = s.user_id ORDER BY id LIMIT 1) AS shop_id
            FROM sessions s WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Session expired, please log in again")
    return Auth(user_id=int(row["user_id"]), shop_id=row["shop_id"])


def require_shop(auth: Auth, shop_id: Optional[int] = None) -> int:
    """The caller's shop id. If a shop id was given in the request, it must be theirs."""
    if auth.shop_id is None:
        raise HTTPException(status_code=403, detail="Set up your shop first")
    if shop_id is not None and int(shop_id) != int(auth.shop_id):
        raise HTTPException(status_code=403, detail="This shop belongs to another account")
    return int(auth.shop_id)
