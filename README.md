# StockSaathi MVP (`stocksaathi-mvp`)

A voice-first, weather-aware inventory assistant and demand forecasting MVP for India's small retailers (pharmacies, veterinary medical stores, kirana stores, and vegetable/fruit vendors).

Built from `01_Problem_Statement.md`, `02_Core_Functionality.md`, and `03_Prototype.html`.

## Architecture

- **`backend/`**: Python FastAPI + SQLite (offline-first/local dev schema matching Section 5 of `02_Core_Functionality.md`) + Forecasting, Expiry/Return, FEFO Sales, Hinglish Voice & Bill OCR Parsers, Open-Meteo Weather Rules, and Market Price Tracker.
- **`frontend/`**: Mobile-first Bilingual (Hindi / English) React + Vite PWA with offline cache & sync queue, Web Speech API voice entry + confirmation flow, bill review table, barcode lookup, and all 9 MVP screens.

## Quick Start

### Backend
```powershell
cd stocksaathi-mvp\backend
uv sync --extra dev
uv run uvicorn app.main:app --reload --port 8000
```

Run backend tests:
```powershell
cd stocksaathi-mvp\backend
uv run pytest
```

### Frontend
```powershell
cd stocksaathi-mvp\frontend
npm install
npm run dev
```
