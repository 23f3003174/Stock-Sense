# StockSense (`stocksaathi-mvp`)

StockSense helps small Indian businesses (MSMEs) stop losing money to **wastage, expiry, dead stock and wrong buying**. The owner records purchases, sales and wastage (by voice, bill scan or barcode). The app then analyses that data, shows **where the shop is losing money**, puts a rupee value on each problem, and says what to fix first.

**Who it is for (now):** pharmacies/chemists, doctors' clinics with medicine stock, vet medical stores, kirana stores and vegetable/fruit vendors. Each business type gets its own dashboard and tools.
**Coming later:** customers (compare nearby prices, order from your regular shop) and farmers (sell directly to vendors). They appear on the start screen as "coming soon".

## Core features

| Feature | What it does |
|---|---|
| **Profit plan ("What to do next")** | `services/advisor.py`. Ranked next steps, each with a ₹ value and labelled as per month, one time or cash stuck: return expired stock before the deadline, buy less / buy more of an item, clear stock that won't sell in time, fix loss-making prices, switch to a cheaper supplier, stop buying slow items, stock what customers ask for. Steps marked done come back only if the problem continues. Shows whether losses are falling. |
| **Demand model** | `services/demand_model.py`. See below. |
| **Buying list** | The quantity that maximises expected profit for each item, with the reason and how reliable it is. |
| **Business Health report** | `services/insights.py`. Every rupee lost, missed, at risk or stuck, and the items behind it. |
| **Wastage log** | Spoiled/damaged/expired stock in two taps, valued at purchase price. |
| **Expiry & returns** | 90/60/30-day alerts, supplier return windows, WhatsApp return lists. |
| **Voice / bill / barcode entry** | Hinglish voice ("das kilo pyaz 22 rupaye"), bill text parsing, barcode quick sale. |
| **Login & privacy** | Phone + PIN (stored hashed); each owner sees only their own shop; data export and delete. |

## The model

1. **Reads demand correctly.** Out-of-stock days are "unknown", not zero. On sell-out days it estimates how much more would have sold (Tobit-style correction). Gaps in recording and one-off bulk orders don't distort it.
2. **Learns patterns, sharing across the shop** because one small shop has little data: weekday pattern, trend, weather effect by category (starts as a small assumption, replaced by the shop's own sales), and time of year after 13 months.
3. **Combines five forecasting methods**, weighted by how well each did on this shop's own past.
4. **Forecasts a range, not just a number**, with the width corrected by its past errors.
5. **Picks the quantity with the best expected profit**: margin earned, minus what would spoil, minus money tied up. Increases go up in steps.

**How it is tested.** `uv run python -m evaluation.holdout` runs 60 simulated shops the model has never seen, where the true demand is known (Rs per shop per month):

| Shop type | Buying by habit | First version | This model | Perfect knowledge |
|---|---|---|---|---|
| Vegetable vendor | 63,960 | 7,365 | **77,633** | 79,872 |
| Kirana | 11,785 | loss | **14,394** | 15,187 |
| Pharmacy | 12,914 | 13,774 | **14,247** | 14,668 |

It beat both the first version and buying by habit in all 60 shops (median +15% profit over habit), and its 80% range was right 78-81% of the time. `python -m evaluation.claims` checks the plan's rupee claims: across 120 pieces of buy more / buy less advice, the real gain was 115% of what was claimed, and 2 lost money. When an owner already buys the right amount, an unusual month can still trigger wrong advice now and then; it corrects itself as more days come in.

These are **simulated** shops. They show the method is sound and better than the first version; they are not a promise of what a real shop will earn. In the app, each shop sees its own accuracy, measured on its own last 4 weeks. The model does not use festivals or official mandi price feeds yet.

## Using it with shop owners

1. Open the app link on the owner's phone (Chrome), tap **Add to Home screen**.
2. **Who are you?** → pick the business type → **Create my shop** (name, shop, mobile, 4-digit PIN).
3. Every day: add purchases **with the price paid and the selling price**, record sales, and in the evening record wastage.
4. After 2 weeks, open **Business Health** with the owner and go through "What to do next".

Demo shop: **Log in → Try the demo pharmacy** (phone 98290 12345, PIN 1234).

Forgot PIN / see who signed up (run on the server, in `backend/`):
```powershell
uv run python -m app.admin reset-pin 9876543210 4321
uv run python -m app.admin list-shops
uv run python -m app.admin backup
```

## Put it online for free (PythonAnywhere)

Checked on PythonAnywhere's own pages in December 2026. A free account gives one web app at `https://USERNAME.pythonanywhere.com` with HTTPS, 512 MB of disk that keeps the data, and access to the weather service. The sign-up form asks for no card.

1. Sign up for the free **Beginner** plan at pythonanywhere.com. Your username becomes the link, so pick something like `stocksense`.
2. **Consoles → Bash**, then run:
   ```bash
   git clone https://github.com/23f3003174/Stock-Sense.git
   mkvirtualenv stocksense --python=/usr/bin/python3.11
   pip install --no-cache-dir -r Stock-Sense/backend/requirements.txt
   ```
3. **Web → Add a new web app → Manual configuration → Python 3.11** (must match the version above).
4. On the Web tab, set **Virtualenv** to `/home/USERNAME/.virtualenvs/stocksense`.
5. Open the **WSGI configuration file** link, delete everything, and paste (with your username):
   ```python
   import sys
   path = "/home/USERNAME/Stock-Sense/backend"
   if path not in sys.path:
       sys.path.insert(0, path)
   from wsgi import application
   ```
6. Turn on **Force HTTPS** (the microphone needs it), click **Reload**, and open the link on a phone.

If it shows an error, open the **Error log** link on the Web tab; the last lines say what is wrong.

Keep it running:
- **Every month** the free web app expires. Log in and extend it from the Web tab before then.
- **Every week**, back up: in a Bash console run `cd ~/Stock-Sense/backend && workon stocksense && python -m app.admin backup`, then download the file from **Files → Stock-Sense/backend/backups**. Free accounts can't schedule this.
- **To release a change:** `cd ~/Stock-Sense && git pull`, then **Reload**. The database is not in Git, so shop data is not touched.

**When to move:** PythonAnywhere itself doesn't recommend SQLite as a production database, and one free worker serves one request at a time. That is fine for a pilot of roughly 10–20 shops. Before going wider, move to a paid plan and PostgreSQL.

**Tonight, with no sign-up (backup):** run the app on your laptop (`uv run uvicorn app.main:app --port 8000` in `backend/`) and share it with a free Cloudflare quick tunnel: `cloudflared tunnel --url http://localhost:8000`. It prints an `https://….trycloudflare.com` link that works on any phone while the laptop is on. The link changes each time.

**Paid option later:** `Dockerfile` + `render.yaml` deploy to Render with a persistent disk (Starter plan).

## Architecture

- **`backend/`**: Python FastAPI + SQLite + Forecasting, Expiry/Return, FEFO Sales, Hinglish voice and bill parsers, and Open-Meteo weather.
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
