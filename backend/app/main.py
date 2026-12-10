from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.db import db_session, init_db
from app.routers.api import router as api_router
from app.seed import seed_database
from app.services.categories import migrate_to_use_based_categories


@asynccontextmanager
async def lifespan(_: FastAPI):
    with db_session() as conn:
        init_db(conn)
        seed_database(conn)
        # Upgrade databases created before use-based categories (no-op once done).
        migrate_to_use_based_categories(conn)
    yield


app = FastAPI(
    title="StockSaathi API",
    version="0.1.0",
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
