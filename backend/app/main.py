from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.db import db_session, init_db
from app.routers.api import router as api_router
import os

from app.seed import ensure_demo_pin, seed_database
from app.services.categories import migrate_to_use_based_categories


def prepare_database() -> None:
    """Create tables, add the demo shop (unless STOCKSAATHI_DEMO=0) and run upgrades.

    Safe to run on every start. Called by the FastAPI lifespan, and directly by wsgi.py
    on hosts that run the app through WSGI (PythonAnywhere), where lifespan doesn't run.
    """
    with db_session() as conn:
        init_db(conn)
        # The demo pharmacy (phone 98290 12345, PIN 1234) is for showing the app.
        if os.environ.get("STOCKSAATHI_DEMO", "1") != "0":
            seed_database(conn)
            ensure_demo_pin(conn)
        # Upgrade databases created before use-based categories (no-op once done).
        migrate_to_use_based_categories(conn)


@asynccontextmanager
async def lifespan(_: FastAPI):
    prepare_database()
    yield


app = FastAPI(
    title="StockSaathi API",
    version="0.2.0",
    description="Voice-first, weather-aware inventory & demand forecasting backend for India's small retailers",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "StockSaathi"}


frontend_dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
