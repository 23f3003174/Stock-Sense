# StockSaathi (`stocksaathi-mvp`)

StockSaathi helps small Indian businesses (MSMEs) stop losing money to **wastage, expiry, dead stock and wrong buying**. The owner records purchases, sales and wastage (by voice, bill scan or barcode). The app then analyses that data, shows **where the shop is losing money**, puts a rupee value on each problem, and says what to fix first.

**Who it is for (now):** pharmacies/chemists, doctors' clinics with medicine stock, vet medical stores, kirana stores and vegetable/fruit vendors. Each business type gets its own dashboard and tools.
**Coming later:** customers (compare nearby prices, order from your regular shop) and farmers (sell directly to vendors). They appear on the start screen as "coming soon".

## Core features

| Feature | What it does |
|---|---|
| **Business Health (loss-analysis model)** | `backend/app/services/insights.py`. From the shop's own records it finds: stock thrown away, expired stock past the return window, expired stock still returnable, stock that will expire before it sells, customers turned away (stock-outs, unmet requests), items sold at a loss, over-buying and dead stock. Each problem gets a ₹ value, the items behind it, and fixes in Hindi and English. The top 3 become "Do these first". |
| **Demand forecast / buy suggestions** | P10/P50/P90 demand from sales, stock-outs, weather and festivals, capped by shelf life. |
| **Wastage log** | Record spoiled/damaged/expired stock in two taps; valued at purchase price; feeds the loss model. |
| **Expiry & returns** | 90/60/30-day alerts, supplier return windows, WhatsApp return lists (pharmacy, vet, kirana). |
| **Voice / bill / barcode entry** | Hinglish voice ("das kilo pyaz 22 rupaye"), bill text parsing, barcode quick sale. Vegetables don't need an expiry date. |
| **Weather & mandi prices** | Weather-driven demand tips by product use; daily mandi prices for vendors and kirana. |
| **Login & privacy** | Phone + PIN (stored hashed); every API call is limited to the owner's own shop; data export and delete (DPDP 2023). |

## Using it with shop owners

1. Open the app link on the owner's phone (Chrome), tap **Add to Home screen**.
2. **Who are you?** → pick the business type → **Create my shop** (name, shop, mobile, 4-digit PIN).
3. For 2 weeks: add purchases (voice/bill), record sales, and every evening record wastage.
4. Open **Business Health** with the owner: it shows money lost, money at risk and what to do first.

Demo shop: **Log in → Try the demo pharmacy** (phone 98290 12345, PIN 1234).

Forgot PIN / see who signed up (run on the server, in `backend/`):
```powershell
uv run python -m app.admin reset-pin 9876543210 4321
uv run python -m app.admin list-shops
```

## Deploy (so owners can use it on their phones)

The repo has a `Dockerfile` (builds the React app and serves it from FastAPI) and a `render.yaml`.

1. Sign in at render.com with GitHub → **New + → Blueprint** → pick this repo → **Apply**.
2. It creates one web service with a 1 GB disk at `/data` for the SQLite database. The disk needs Render's paid Starter plan; **without a disk every restart wipes all shops' data.**
3. Open the `https://….onrender.com` link on a phone. HTTPS is needed for the microphone and "Add to Home screen".

Set `STOCKSAATHI_DEMO=0` to start without the demo pharmacy.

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
