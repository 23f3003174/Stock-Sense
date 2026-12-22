"""Admin tasks for the pilot, run on the server.

    python -m app.admin reset-pin 9876543210 4321   # owner forgot their PIN
    python -m app.admin list-shops                   # who has signed up
    python -m app.admin backup                       # safe copy of all data, even while running
"""

from __future__ import annotations

import sqlite3
import sys

from app.auth import hash_pin, normalize_phone
from app.clock import today_ist
from app.db import db_session, get_db_path, init_db


def main(argv: list[str]) -> int:
    if len(argv) >= 1 and argv[0] == "list-shops":
        with db_session() as conn:
            init_db(conn)
            rows = conn.execute(
                """
                SELECT s.id, s.name, s.type, u.name AS owner, u.phone, s.created_at,
                       (SELECT COUNT(*) FROM sales WHERE shop_id = s.id) AS sales,
                       (SELECT COUNT(*) FROM wastage WHERE shop_id = s.id) AS wastage
                FROM shops s JOIN users u ON u.id = s.owner_id ORDER BY s.id
                """
            ).fetchall()
            for r in rows:
                print(f"{r['id']:>4}  {r['type']:<8} {r['name']:<28} {r['owner']:<18} {r['phone']:<14} "
                      f"sales={r['sales']:<5} wastage={r['wastage']:<4} since {r['created_at'][:10]}")
        return 0
    if len(argv) >= 1 and argv[0] == "backup":
        folder = get_db_path().parent / "backups"
        folder.mkdir(exist_ok=True)
        target = folder / f"stocksense-{today_ist().isoformat()}.db"
        with db_session() as conn:
            copy = sqlite3.connect(target)
            conn.backup(copy)
            copy.close()
        old = sorted(folder.glob("stocksense-*.db"))[:-7]  # keep the last 7
        for f in old:
            f.unlink()
        print(f"Saved {target}")
        return 0
    if len(argv) == 3 and argv[0] == "reset-pin":
        phone, pin = normalize_phone(argv[1]), argv[2]
        if not (pin.isdigit() and 4 <= len(pin) <= 6):
            print("PIN must be 4-6 digits")
            return 1
        with db_session() as conn:
            init_db(conn)
            cur = conn.execute("UPDATE users SET pin_hash = ? WHERE phone = ?", (hash_pin(pin), phone))
            if cur.rowcount == 0:
                print(f"No user with phone {phone}")
                return 1
            # Log out every device of this user
            conn.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE phone = ?)", (phone,))
        print(f"PIN reset for {phone}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
