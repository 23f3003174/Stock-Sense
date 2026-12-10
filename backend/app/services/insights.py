"""Business health / loss analysis ("where is this shop losing money?").

Reads the shop's own records (sales, purchases, batches, wastage, stock-outs, unmet
requests) for a period, finds the problems that cost it money, puts a rupee value on
each one, and turns them into a short list of actions, biggest first.

It is a rules-and-statistics model: every number can be traced back to the shop's
records, which matters when explaining it to an owner. It needs no training data, so it
works from the first weeks of use, and the estimates get sharper as more days of sales
are recorded.

Money is reported in four kinds, because the owner acts on them differently:
  lost        - already gone (thrown away, return window missed, sold below cost)
  missed      - profit not earned (customers turned away when the item was out of stock)
  at_risk     - will be lost soon unless the owner acts (stock that won't sell before expiry)
  recoverable - can still be claimed back (expired stock inside the return window)
  locked      - cash tied up in stock that is not moving
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.services.expiry import get_expiry_summary, parse_expiry_date
from app.services.inventory import get_dead_stock

MIN_SALE_DAYS_FOR_FULL_ANALYSIS = 14


def _rupees(x: float) -> float:
    return round(float(x), 0)


def analyze_shop(
    conn: sqlite3.Connection,
    shop_id: int,
    days: int = 30,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or date.today()
    start = ref - timedelta(days=days)
    start_s, ref_s = start.isoformat(), ref.isoformat()

    products = {
        r["id"]: dict(r)
        for r in conn.execute(
            "SELECT id, name, category, unit, mrp FROM products WHERE shop_id = ?", (shop_id,)
        ).fetchall()
    }

    # ---- Sales, cost of goods and margin per product -------------------------------
    sales_rows = conn.execute(
        """
        SELECT b.product_id,
               SUM(si.qty) AS qty,
               SUM(si.qty * si.price) AS revenue,
               SUM(si.qty * b.purchase_price) AS cogs
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        JOIN batches b ON b.id = si.batch_id
        WHERE s.shop_id = ? AND s.date >= ? AND s.date <= ?
        GROUP BY b.product_id
        """,
        (shop_id, start_s, ref_s),
    ).fetchall()
    sold = {r["product_id"]: dict(r) for r in sales_rows}
    revenue = sum(float(r["revenue"] or 0) for r in sales_rows)
    cogs = sum(float(r["cogs"] or 0) for r in sales_rows)
    gross_profit = revenue - cogs

    sale_days = conn.execute(
        "SELECT COUNT(DISTINCT date) FROM sales WHERE shop_id = ? AND date >= ? AND date <= ?",
        (shop_id, start_s, ref_s),
    ).fetchone()[0]

    # Stock-out days per product inside the period
    stockout_days: dict[int, int] = defaultdict(int)
    for so in conn.execute(
        "SELECT product_id, start_date, COALESCE(end_date, ?) AS end_d FROM stock_outs "
        "WHERE shop_id = ? AND COALESCE(end_date, ?) >= ?",
        (ref_s, shop_id, ref_s, start_s),
    ).fetchall():
        s_d = max(date.fromisoformat(so["start_date"]), start)
        e_d = min(date.fromisoformat(so["end_d"]), ref)
        stockout_days[so["product_id"]] += max(0, (e_d - s_d).days)

    # When each product was first seen (first stock received or first sale). A product
    # added 3 days ago must be judged on 3 days, not on the whole period.
    first_seen: dict[int, date] = {}
    for r in conn.execute(
        """
        SELECT p.id,
               MIN(b.received_at) AS first_batch,
               (SELECT MIN(s.date) FROM sale_items si JOIN sales s ON s.id = si.sale_id
                JOIN batches b2 ON b2.id = si.batch_id WHERE b2.product_id = p.id) AS first_sale
        FROM products p LEFT JOIN batches b ON b.product_id = p.id
        WHERE p.shop_id = ? GROUP BY p.id
        """,
        (shop_id,),
    ).fetchall():
        dates = [date.fromisoformat(d[:10]) for d in (r["first_batch"], r["first_sale"]) if d]
        if dates:
            first_seen[r["id"]] = min(dates)

    def age_days(pid: int) -> int:
        """Days the product has been in the shop (at least 1)."""
        fs = first_seen.get(pid)
        return max((ref - fs).days + 1, 1) if fs else 1

    def daily_demand(pid: int) -> float:
        """Average units sold per day while the item was actually in stock."""
        qty = float(sold.get(pid, {}).get("qty") or 0)
        active_days = min(days, age_days(pid))
        in_stock_days = max(active_days - stockout_days.get(pid, 0), 1)
        return qty / in_stock_days

    def unit_price_and_cost(pid: int) -> tuple[float, float]:
        s = sold.get(pid)
        if s and float(s["qty"] or 0) > 0:
            return float(s["revenue"]) / float(s["qty"]), float(s["cogs"]) / float(s["qty"])
        cost_row = conn.execute(
            "SELECT AVG(purchase_price) FROM batches WHERE product_id = ?", (pid,)
        ).fetchone()
        cost = float(cost_row[0] or 0)
        return float(products[pid]["mrp"] or cost), cost

    issues: list[dict[str, Any]] = []

    # ---- 1. Wastage: stock thrown away (spoiled / damaged / expired) ---------------
    waste_rows = conn.execute(
        """
        SELECT w.product_id, SUM(w.qty) AS qty, SUM(w.value) AS value,
               GROUP_CONCAT(DISTINCT w.reason) AS reasons
        FROM wastage w
        WHERE w.shop_id = ? AND w.date >= ? AND w.date <= ?
        GROUP BY w.product_id
        ORDER BY value DESC
        """,
        (shop_id, start_s, ref_s),
    ).fetchall()
    waste_total = sum(float(r["value"]) for r in waste_rows)
    if waste_total > 0:
        items = []
        for r in waste_rows[:5]:
            pid = r["product_id"]
            bought = float(sold.get(pid, {}).get("qty") or 0) + float(r["qty"])
            waste_pct = (float(r["qty"]) / bought * 100) if bought else 100.0
            items.append({
                "product_id": pid,
                "name": products[pid]["name"],
                "detail": f"{float(r['qty']):g} {products[pid]['unit']} thrown away ({waste_pct:.0f}% of what you had) · {r['reasons']}",
                "value": _rupees(r["value"]),
            })
        issues.append({
            "type": "wastage",
            "kind": "lost",
            "title": "Stock is being thrown away",
            "title_hi": "माल खराब होकर फेंका जा रहा है",
            "value": _rupees(waste_total),
            "explanation": f"In the last {days} days you threw away stock worth ₹{waste_total:.0f} at purchase price.",
            "actions": [
                f"Buy less of {items[0]['name']} each time: buy for 1–2 days at a time instead of a week.",
                "Sell older stock first and keep it in front; give a small discount in the evening before it spoils.",
                "Record wastage every day so the buy suggestions learn the right quantity.",
            ],
            "items": items,
        })

    # ---- 2. Expired stock: return window missed / still recoverable ----------------
    expiry = get_expiry_summary(conn, shop_id, ref)
    if expiry["lost_value"] > 0:
        issues.append({
            "type": "expired_lost",
            "kind": "lost",
            "title": "Expired stock that can no longer be returned",
            "title_hi": "एक्सपायर माल जिसकी वापसी का समय निकल गया",
            "value": _rupees(expiry["lost_value"]),
            "explanation": "These items expired and the supplier's return window has closed, so the money is lost.",
            "actions": [
                "Check the Expiry screen every week and return items as soon as they expire.",
                "Ask your supplier for their exact return window and set it in Settings so alerts come on time.",
            ],
            "items": [
                {"product_id": x["product_id"], "name": x["product_name"],
                 "detail": f"Batch {x['batch_no']} · {x['qty']:g} {x['unit']} · expired {x['expiry_date']}",
                 "value": _rupees(x["value"])}
                for x in expiry["lost_items"][:5]
            ],
        })
    if expiry["returnable_value"] > 0:
        soonest = min((x["days_to_deadline"] for x in expiry["return_items"]), default=0)
        issues.append({
            "type": "returnable",
            "kind": "recoverable",
            "title": "Expired stock you can still return for money",
            "title_hi": "एक्सपायर माल जो अभी वापस हो सकता है",
            "value": _rupees(expiry["returnable_value"]),
            "explanation": f"Return these to your suppliers. The first return window closes in {soonest} days.",
            "actions": ["Open Expiry & returns, send the return list to each supplier on WhatsApp, and mark them returned."],
            "items": [
                {"product_id": x["product_id"], "name": x["product_name"],
                 "detail": f"{x['supplier_name']} · {x['qty']:g} {x['unit']} · {x['days_to_deadline']} days left",
                 "value": _rupees(x["value"])}
                for x in sorted(expiry["return_items"], key=lambda x: x["days_to_deadline"])[:5]
            ],
        })

    # ---- 3. Stock that will expire before it can be sold ---------------------------
    at_risk_items = []
    at_risk_total = 0.0
    batch_rows = conn.execute(
        """
        SELECT b.id, b.product_id, b.batch_no, b.expiry_date, b.qty, b.purchase_price
        FROM batches b JOIN products p ON p.id = b.product_id
        WHERE p.shop_id = ? AND b.qty > 0
        ORDER BY b.product_id, b.expiry_date ASC
        """,
        (shop_id,),
    ).fetchall()
    by_product: dict[int, list] = defaultdict(list)
    for b in batch_rows:
        by_product[b["product_id"]].append(b)
    for pid, batches in by_product.items():
        demand = daily_demand(pid)
        cumulative = 0.0
        risk_qty = 0.0
        risk_value = 0.0
        first_exp = None
        for b in batches:
            exp = parse_expiry_date(b["expiry_date"])
            days_left = (exp - ref).days
            cumulative += float(b["qty"])
            if days_left < 0 or days_left > 120:
                continue  # already expired (handled above) or far away
            # FEFO: everything up to and including this batch must sell before it expires
            sellable = demand * days_left
            unsold = max(0.0, min(float(b["qty"]), cumulative - sellable))
            if unsold > 0:
                risk_qty += unsold
                risk_value += unsold * float(b["purchase_price"])
                first_exp = first_exp or exp
        if risk_value >= 1:
            at_risk_total += risk_value
            at_risk_items.append({
                "product_id": pid,
                "name": products[pid]["name"],
                "detail": f"~{risk_qty:.0f} {products[pid]['unit']} won't sell before {first_exp.isoformat()} at {demand:.1f}/day",
                "value": _rupees(risk_value),
            })
    at_risk_pids = {x["product_id"] for x in at_risk_items}
    if at_risk_total > 0:
        at_risk_items.sort(key=lambda x: -x["value"])
        issues.append({
            "type": "expiry_risk",
            "kind": "at_risk",
            "title": "Stock likely to expire before it sells",
            "title_hi": "माल जो बिकने से पहले एक्सपायर हो सकता है",
            "value": _rupees(at_risk_total),
            "explanation": "At your current selling speed, part of this stock will still be on the shelf when it expires.",
            "actions": [
                "Put these items in front and suggest them to customers first.",
                "Offer a small discount now, while there is still time to sell.",
                "Ask the supplier if they will take back near-expiry stock, and don't reorder until it is sold.",
            ],
            "items": at_risk_items[:5],
        })

    # ---- 4. Lost sales from running out of stock -----------------------------------
    stockout_items = []
    stockout_total = 0.0
    for pid, so_days in stockout_days.items():
        if pid not in products or so_days <= 0:
            continue
        demand = daily_demand(pid)
        price, cost = unit_price_and_cost(pid)
        missed_units = demand * so_days
        missed_profit = missed_units * max(price - cost, 0)
        if missed_units >= 0.5:
            stockout_total += missed_profit
            stockout_items.append({
                "product_id": pid,
                "name": products[pid]["name"],
                "detail": f"Out of stock {so_days} days · ~{missed_units:.0f} {products[pid]['unit']} not sold",
                "value": _rupees(missed_profit),
            })
    unmet = conn.execute(
        """
        SELECT LOWER(TRIM(item_text)) AS item, COUNT(*) AS n
        FROM unmet_requests WHERE shop_id = ? AND date >= ? AND date <= ?
        GROUP BY LOWER(TRIM(item_text)) ORDER BY n DESC LIMIT 5
        """,
        (shop_id, start_s, ref_s),
    ).fetchall()
    if stockout_items or unmet:
        stockout_items.sort(key=lambda x: -x["value"])
        items = stockout_items[:5] + [
            {"product_id": None, "name": r["item"].title(), "detail": f"Customers asked {r['n']} time(s), you didn't have it", "value": 0}
            for r in unmet
        ]
        issues.append({
            "type": "stockouts",
            "kind": "missed",
            "title": "Customers turned away: items out of stock",
            "title_hi": "माल खत्म होने से ग्राहक लौट गए",
            "value": _rupees(stockout_total),
            "explanation": "Profit you could have earned if these items had been in stock (estimated from your normal daily sales).",
            "actions": [
                "Reorder fast-selling items before they run out: follow the Buy suggestions screen.",
                "Keep a small extra stock of your top sellers.",
                "Stock items customers keep asking for if they ask more than 2–3 times a month.",
            ],
            "items": items,
        })

    # ---- 5. Selling below cost / very thin margin ----------------------------------
    margin_items = []
    margin_loss = 0.0
    for pid, s in sold.items():
        qty = float(s["qty"] or 0)
        if qty <= 0 or pid not in products:
            continue
        rev, cost = float(s["revenue"] or 0), float(s["cogs"] or 0)
        margin_pct = ((rev - cost) / rev * 100) if rev > 0 else -100.0
        if margin_pct < 5:
            loss = max(cost - rev, 0)
            margin_loss += loss
            margin_items.append({
                "product_id": pid,
                "name": products[pid]["name"],
                "detail": f"Selling at ₹{rev / qty:.1f}, buying at ₹{cost / qty:.1f} · margin {margin_pct:.0f}%",
                "value": _rupees(loss),
                "margin_pct": round(margin_pct, 1),
            })
    if margin_items:
        margin_items.sort(key=lambda x: (x["margin_pct"], -x["value"]))
        issues.append({
            "type": "low_margin",
            "kind": "lost",
            "title": "Items sold at a loss or almost no profit",
            "title_hi": "बिना मुनाफ़े या घाटे पर बिकने वाला माल",
            "value": _rupees(margin_loss),
            "explanation": "These items earned less than 5% over what you paid for them.",
            "actions": [
                "Check the selling price: raise it towards MRP or stop giving discounts on these items.",
                "Compare purchase prices with other suppliers or the market price screen.",
            ],
            "items": margin_items[:5],
        })

    # ---- 6. Over-buying: much more bought than sold --------------------------------
    bought = {
        r["product_id"]: float(r["qty"])
        for r in conn.execute(
            """
            SELECT b.product_id, SUM(pi.qty) AS qty
            FROM purchase_items pi
            JOIN purchases pu ON pu.id = pi.purchase_id
            JOIN batches b ON b.id = pi.batch_id
            WHERE pu.shop_id = ? AND pu.date >= ? AND pu.date <= ?
            GROUP BY b.product_id
            """,
            (shop_id, start_s, ref_s),
        ).fetchall()
    }
    over_items = []
    over_total = 0.0
    for pid, bought_qty in bought.items():
        # Too new to judge, or already counted as "will expire before it sells"
        if pid not in products or pid in at_risk_pids or age_days(pid) < 14:
            continue
        sold_qty = float(sold.get(pid, {}).get("qty") or 0)
        demand = daily_demand(pid)
        stock_qty = sum(float(b["qty"]) for b in by_product.get(pid, []))
        cover_days = (stock_qty / demand) if demand > 0 else float("inf")
        if bought_qty > 1.5 * max(sold_qty, 1) and cover_days > 45:
            extra = max(0.0, stock_qty - demand * 30)
            cost = unit_price_and_cost(pid)[1]
            value = extra * cost
            if value >= 1:
                over_total += value
                over_items.append({
                    "product_id": pid,
                    "name": products[pid]["name"],
                    "detail": f"Bought {bought_qty:g}, sold {sold_qty:g} in {days} days · stock lasts "
                              + ("forever at current sales" if cover_days == float("inf") else f"{cover_days:.0f} days"),
                    "value": _rupees(value),
                })
    if over_items:
        over_items.sort(key=lambda x: -x["value"])
        issues.append({
            "type": "over_buying",
            "kind": "locked",
            "title": "Buying much more than you sell",
            "title_hi": "बिक्री से बहुत ज़्यादा खरीद",
            "value": _rupees(over_total),
            "explanation": "Cash is tied up in extra stock that will take more than a month and a half to sell.",
            "actions": [
                "Buy smaller quantities more often; follow the Buy suggestions quantities.",
                "Don't accept bulk 'scheme' offers on slow items unless you can sell the stock before expiry.",
            ],
            "items": over_items[:5],
        })

    # ---- 7. Dead stock: not sold for 60+ days --------------------------------------
    # Only unexpired stock: expired stock is already counted above as returnable or lost.
    dead = []
    for d in get_dead_stock(conn, shop_id, inactive_days=60, today=ref):
        if d["product_id"] in at_risk_pids or age_days(d["product_id"]) < 60:
            continue  # counted above, or not in the shop long enough to be "dead"
        live = [
            b for b in by_product.get(d["product_id"], [])
            if parse_expiry_date(b["expiry_date"]) >= ref
        ]
        value = sum(float(b["qty"]) * float(b["purchase_price"]) for b in live)
        if value >= 1:
            d = dict(d, locked_value=value, qty_on_hand=sum(float(b["qty"]) for b in live))
            dead.append(d)
    dead.sort(key=lambda d: -d["locked_value"])
    dead_total = sum(float(d["locked_value"]) for d in dead)
    if dead_total > 0:
        issues.append({
            "type": "dead_stock",
            "kind": "locked",
            "title": "Dead stock: not sold in 60+ days",
            "title_hi": "रुका हुआ माल: 60+ दिन से नहीं बिका",
            "value": _rupees(dead_total),
            "explanation": "Money stuck on the shelf. It may expire before anyone buys it.",
            "actions": [
                "Return it to the supplier if they allow it.",
                "Sell with a discount or bundle it with fast-selling items.",
                "Stop reordering these items.",
            ],
            "items": [
                {"product_id": d["product_id"], "name": d["product_name"],
                 "detail": f"{d['qty_on_hand']:g} {d['unit']} · last sold {d['last_sold_date'] or 'never'}",
                 "value": _rupees(d["locked_value"])}
                for d in dead[:5]
            ],
        })

    for i in issues:
        i["explanation_hi"] = to_hindi(i["explanation"])
        i["actions_hi"] = [to_hindi(a) for a in i["actions"]]

    # ---- Summary ---------------------------------------------------------------------
    # Order by what the owner should act on first: money with a deadline (returns, stock
    # about to expire) counts more than cash that is merely tied up.
    urgency = {"recoverable": 1.5, "at_risk": 1.3, "lost": 1.0, "missed": 1.0, "locked": 0.6}
    issues.sort(key=lambda i: -i["value"] * urgency[i["kind"]])

    totals = defaultdict(float)
    for i in issues:
        totals[i["kind"]] += i["value"]

    top_actions = []
    for i in issues[:3]:
        if i["actions"]:
            top_actions.append({
                "issue": i["title"], "issue_hi": i["title_hi"],
                "action": i["actions"][0], "action_hi": i["actions_hi"][0], "value": i["value"],
            })

    data_note = None
    if sale_days < MIN_SALE_DAYS_FOR_FULL_ANALYSIS:
        data_note = (
            f"Sales recorded on only {sale_days} day(s) in this period. Record every sale and every "
            f"wastage for at least {MIN_SALE_DAYS_FOR_FULL_ANALYSIS} days for reliable numbers."
        )

    money_lost = totals["lost"]
    return {
        "period_days": days,
        "period_start": start_s,
        "period_end": ref_s,
        "summary": {
            "revenue": _rupees(revenue),
            "cost_of_goods": _rupees(cogs),
            "gross_profit": _rupees(gross_profit),
            "gross_margin_pct": round(gross_profit / revenue * 100, 1) if revenue > 0 else None,
            "money_lost": _rupees(money_lost),
            "profit_after_losses": _rupees(gross_profit - money_lost),
            "profit_missed": _rupees(totals["missed"]),
            "money_at_risk": _rupees(totals["at_risk"]),
            "money_recoverable": _rupees(totals["recoverable"]),
            "money_locked": _rupees(totals["locked"]),
            "sale_days": sale_days,
        },
        "issues": issues,
        "top_actions": top_actions,
        "data_note": data_note,
        "data_note_hi": to_hindi(data_note) if data_note else None,
        "method": "Calculated from your own sales, purchases, stock, wastage and stock-out records. Values at purchase price.",
    }


# ---- Hindi text for the owner-facing advice ------------------------------------------

_HI_STATIC = {
    "Sell older stock first and keep it in front; give a small discount in the evening before it spoils.":
        "पुराना माल पहले बेचें और आगे रखें; खराब होने से पहले शाम को थोड़ी छूट दें।",
    "Record wastage every day so the buy suggestions learn the right quantity.":
        "रोज़ खराबी लिखें ताकि खरीद सुझाव सही मात्रा सीख सकें।",
    "These items expired and the supplier's return window has closed, so the money is lost.":
        "ये सामान एक्सपायर हो गए और सप्लायर की वापसी का समय निकल गया, इसलिए पैसा डूब गया।",
    "Check the Expiry screen every week and return items as soon as they expire.":
        "हर हफ़्ते एक्सपायरी स्क्रीन देखें और एक्सपायर होते ही सामान वापस करें।",
    "Ask your supplier for their exact return window and set it in Settings so alerts come on time.":
        "सप्लायर से उनका वापसी समय पूछें और उसे दर्ज करें ताकि अलर्ट समय पर आएँ।",
    "Open Expiry & returns, send the return list to each supplier on WhatsApp, and mark them returned.":
        "एक्सपायरी और वापसी खोलें, हर सप्लायर को व्हाट्सएप पर वापसी सूची भेजें और वापस किया चिह्नित करें।",
    "At your current selling speed, part of this stock will still be on the shelf when it expires.":
        "अभी की बिक्री की रफ़्तार से इस माल का कुछ हिस्सा एक्सपायरी तक नहीं बिकेगा।",
    "Put these items in front and suggest them to customers first.":
        "इन सामानों को आगे रखें और ग्राहकों को पहले यही सुझाएँ।",
    "Offer a small discount now, while there is still time to sell.":
        "अभी थोड़ी छूट दें, जब तक बेचने का समय है।",
    "Ask the supplier if they will take back near-expiry stock, and don't reorder until it is sold.":
        "सप्लायर से पूछें कि क्या वे एक्सपायरी के पास वाला माल वापस लेंगे, और बिकने तक दोबारा न मँगाएँ।",
    "Profit you could have earned if these items had been in stock (estimated from your normal daily sales).":
        "अगर ये सामान स्टॉक में होते तो यह मुनाफ़ा होता (आपकी रोज़ की बिक्री से अनुमान)।",
    "Reorder fast-selling items before they run out: follow the Buy suggestions screen.":
        "ज़्यादा बिकने वाला माल खत्म होने से पहले मँगाएँ: खरीद सुझाव स्क्रीन देखें।",
    "Keep a small extra stock of your top sellers.":
        "सबसे ज़्यादा बिकने वाले सामान का थोड़ा अतिरिक्त स्टॉक रखें।",
    "Stock items customers keep asking for if they ask more than 2–3 times a month.":
        "जो सामान ग्राहक महीने में 2–3 से ज़्यादा बार माँगें, उसे रखना शुरू करें।",
    "These items earned less than 5% over what you paid for them.":
        "इन सामानों पर खरीद से 5% से भी कम मुनाफ़ा हुआ।",
    "Check the selling price: raise it towards MRP or stop giving discounts on these items.":
        "बिक्री का भाव जाँचें: MRP के करीब ले जाएँ या इन पर छूट देना बंद करें।",
    "Compare purchase prices with other suppliers or the market price screen.":
        "खरीद भाव दूसरे सप्लायर या बाज़ार भाव स्क्रीन से मिलाएँ।",
    "Cash is tied up in extra stock that will take more than a month and a half to sell.":
        "पैसा ऐसे अतिरिक्त माल में फँसा है जिसे बिकने में डेढ़ महीने से ज़्यादा लगेगा।",
    "Buy smaller quantities more often; follow the Buy suggestions quantities.":
        "कम मात्रा में, ज़्यादा बार खरीदें; खरीद सुझाव की मात्रा मानें।",
    "Don't accept bulk 'scheme' offers on slow items unless you can sell the stock before expiry.":
        "धीमे बिकने वाले सामान पर बल्क 'स्कीम' तभी लें जब एक्सपायरी से पहले बिक सके।",
    "Money stuck on the shelf. It may expire before anyone buys it.":
        "पैसा शेल्फ पर फँसा है। हो सकता है कोई खरीदे उससे पहले एक्सपायर हो जाए।",
    "Return it to the supplier if they allow it.": "सप्लायर अनुमति दे तो वापस करें।",
    "Sell with a discount or bundle it with fast-selling items.":
        "छूट पर बेचें या ज़्यादा बिकने वाले सामान के साथ जोड़कर बेचें।",
    "Stop reordering these items.": "इन सामानों को दोबारा मँगाना बंद करें।",
}

_HI_PATTERNS = [
    (re.compile(r"In the last (\d+) days you threw away stock worth ₹(\d+) at purchase price\."),
     "पिछले {0} दिनों में आपने ₹{1} (खरीद भाव पर) का माल फेंका।"),
    (re.compile(r"Buy less of (.+) each time: buy for 1–2 days at a time instead of a week\."),
     "{0} हर बार कम खरीदें: हफ़्ते भर की जगह 1–2 दिन का माल लें।"),
    (re.compile(r"Return these to your suppliers\. The first return window closes in (-?\d+) days\."),
     "ये सामान सप्लायर को वापस करें। पहली वापसी का समय {0} दिन में खत्म होगा।"),
    (re.compile(r"Sales recorded on only (\d+) day\(s\) in this period\..*?at least (\d+) days.*"),
     "इस अवधि में सिर्फ़ {0} दिन की बिक्री दर्ज है। सही आँकड़ों के लिए कम से कम {1} दिन तक हर बिक्री और खराबी लिखें।"),
]


def to_hindi(text: str) -> str:
    if text in _HI_STATIC:
        return _HI_STATIC[text]
    for pattern, template in _HI_PATTERNS:
        m = pattern.fullmatch(text)
        if m:
            return template.format(*m.groups())
    return text
