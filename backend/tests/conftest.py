import os
import sys
from datetime import date

import pytest

# Tests must not depend on the internet
os.environ["STOCKSENSE_LIVE_WEATHER"] = "0"

TODAY = date(2026, 12, 10)


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch: pytest.MonkeyPatch):
    """Everything in the app sees the same fixed day, so tests pass on any date."""
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and hasattr(module, "today_ist"):
            monkeypatch.setattr(module, "today_ist", lambda: TODAY)
        if name.startswith("app.") and hasattr(module, "hour_ist"):
            monkeypatch.setattr(module, "hour_ist", lambda: 9)
