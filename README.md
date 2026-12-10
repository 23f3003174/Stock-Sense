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

## Put it online for free (PythonAnywhere, no card needed)

PythonAnywhere's free plan keeps files on disk, so the SQLite database (all shops' data) survives restarts. The app runs there through `backend/wsgi.py`. The built screens are committed in `frontend/dist`, so the host needs no Node.js.

1. Sign up for a free **Beginner** account at pythonanywhere.com. Your username becomes the link: `https://USERNAME.pythonanywhere.com`. Pick something like `stocksaathi`.
2. **Consoles → Bash**, then run:
   ```bash
   git clone https://github.com/23f3003174/Stock-Saathi.git
   mkvirtualenv --python=/usr/bin/python3.11 stocksaathi
   pip install -r Stock-Saathi/backend/requirements.txt
   ```
3. **Web → Add a new web app → Manual configuration → Python 3.11**.
4. On the Web tab, set **Virtualenv** to `/home/USERNAME/.virtualenvs/stocksaathi`.
5. Click the **WSGI configuration file** link, delete everything in it, and paste this (with your username):
   ```python
   import sys
   path = "/home/USERNAME/Stock-Saathi/backend"
   if path not in sys.path:
       sys.path.insert(0, path)
   from wsgi import application
   ```
6. Turn on **Force HTTPS** (the microphone needs HTTPS), click **Reload**, and open `https://USERNAME.pythonanywhere.com`.

Keep it running:
- **Once a month**, open the Web tab and click **"Run until 1 month from today"**. Free web apps stop if you don't.
- **Update** after a new push: in a Bash console run `cd Stock-Saathi && git pull`, then **Reload** on the Web tab.
- **Back up** the data now and then: **Files** → `Stock-Saathi/backend/stocksaathi.db` → download.
- Free accounts can only reach some websites. If live weather is blocked, the app uses its stored weather instead.

**Tonight, with no sign-up (backup):** run the app on your laptop (`uv run uvicorn app.main:app --port 8000` in `backend/`) and share it with a free Cloudflare quick tunnel: `cloudflared tunnel --url http://localhost:8000`. It prints an `https://….trycloudflare.com` link that works on any phone while the laptop is on. The link changes each time.

**Paid option later:** `Dockerfile` + `render.yaml` deploy to Render with a persistent disk (Starter plan).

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
