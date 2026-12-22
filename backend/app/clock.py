"""Today's date in India.

Hosts usually run on UTC, where 12:00 am to 5:30 am in India is still "yesterday". Vegetable
vendors buy at the mandi in exactly those hours, so their records would land on the wrong day.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def today_ist() -> date:
    return datetime.now(IST).date()


def hour_ist() -> int:
    return datetime.now(IST).hour
