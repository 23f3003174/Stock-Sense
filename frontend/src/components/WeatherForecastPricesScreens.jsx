import React, { useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api';
import { t } from '../i18n';

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

export function WeatherScreen({ lang, shopId, onBack, showToast }) {
  const [data, setData] = useState(null);
  const [syncing, setSyncing] = useState(false);

  function loadWeather(live = false) {
    if (live) setSyncing(true);
    apiGet(`/api/weather/${shopId}${live ? '?live=true' : ''}`)
      .then((r) => {
        setData(r.data);
        if (live) {
          showToast(`Weather source: ${r.data.sync?.source || 'cache'}`);
        }
      })
      .catch(() => {})
      .finally(() => setSyncing(false));
  }

  useEffect(() => {
    loadWeather(false);
  }, [shopId]);

  if (!data) return <div className="meta">Loading weather forecast…</div>;

  return (
    <div>
      <button className="back-btn" onClick={onBack}>{t(lang, 'back')}</button>
      <div className="between">
        <div>
          <h2>{t(lang, 'weatherTitle')}</h2>
          <div className="sub">Next 7 days · {data.location}</div>
        </div>
        <button className="btn sm ghost" disabled={syncing} onClick={() => loadWeather(true)}>
          {syncing ? '…' : 'Refresh'}
        </button>
      </div>

      {data.has_forecast === false && (
        <div className="alert a-orange">
          <b>No weather forecast saved for your shop's location yet</b>
          Tap Refresh while online to download the 7-day forecast.
        </div>
      )}

      <div className="forecast-strip">
        {(data.days || []).map((d) => {
          const dt = new Date(d.date);
          const rain = d.rain_mm >= 5 || d.humidity >= 80;
          const icon = d.rain_mm >= 10 ? '🌧️' : d.rain_mm > 0 ? '🌦️' : d.temp_max >= 38 ? '🔥' : '☀️';
          return (
            <div key={d.date} className={`day-box ${rain ? 'bad' : ''}`}>
              <div style={{ fontSize: 22 }}>{icon}</div>
              <div>{WEEKDAYS[dt.getDay()]}</div>
              <b>{Math.round(d.temp_max)}°</b>
            </div>
          );
        })}
      </div>

      {(data.triggered_tips || []).map((tip, idx) => (
        <div key={idx} className="alert a-blue">
          <b>{tip.condition.replace('_', ' ').toUpperCase()}</b>
          {tip.message}
        </div>
      ))}

      <div className="sec">{t(lang, 'suggestedStock')}</div>
      {(data.suggested_items || []).map((it) => (
        <div key={it.product_id} className="card">
          <div className="between">
            <div>
              <div className="item-name">{it.product_name}</div>
              <div className="meta">You have {it.have_qty} {it.unit} · suggested {it.suggested_total}</div>
            </div>
            <span className="pill p-orange">+{it.add_qty}</span>
          </div>
        </div>
      ))}
      <div className="meta" style={{ marginTop: 8 }}>{data.disclaimer}</div>
    </div>
  );
}

export function ForecastScreen({ lang, shopId, refreshKey, showToast }) {
  const [data, setData] = useState(null);

  function load() {
    apiGet(`/api/forecast/${shopId}`).then((r) => setData(r.data)).catch(() => {});
  }

  useEffect(() => {
    load();
  }, [shopId, refreshKey]);

  async function act(sug, status) {
    try {
      await apiPost(`/api/forecast/suggestion/${sug.suggestion_id}/action`, { status });
      showToast(`${sug.product_name}: marked ${status}`);
      load();
    } catch (e) {
      showToast(e.message);
    }
  }

  function shareOrderList() {
    if (!data) return;
    const toBuy = data.suggestions.filter((s) => s.suggested_qty > 0);
    const msg = [
      '*StockSaathi Reorder List*',
      ...toBuy.map((s, i) => `${i + 1}. ${s.product_name}: ${s.suggested_qty} ${s.unit}`),
    ].join('\n');
    if (navigator.clipboard) navigator.clipboard.writeText(msg).catch(() => {});
    showToast(`Copied order list (${toBuy.length} items) for WhatsApp`);
  }

  if (!data) return <div className="meta">Computing demand forecast…</div>;

  return (
    <div>
      <h2>{t(lang, 'forecastTitle')}</h2>
      <div className="sub">Next {data.horizon_days} days · demand model</div>

      <div className="card" style={{ background: 'var(--brand-2)', borderColor: '#b7e4cf' }}>
        <div className="between">
          <b>Model: {data.model_version}</b>
          <span className="pill p-green">{data.history_days} days history</span>
        </div>
        <div className="meta" style={{ marginTop: 4 }}>
          Learns from your sales, stock-outs, weather & festivals. Gets sharper every quarter.
        </div>
      </div>

      {data.suggestions.slice(0, 8).map((s) => (
        <div key={s.product_id} className="card">
          <div className="between">
            <div className="grow">
              <div className="item-name">{s.product_name}</div>
              <div className="meta">Have {s.have_qty} · range {s.range_low}–{s.range_high} {s.unit}</div>
              <div className="meta" style={{ color: 'var(--ink)' }}>💡 {s.reason}</div>
            </div>
            <span className={`pill ${s.suggested_qty > 0 ? 'p-green' : 'p-red'}`} style={{ fontSize: 13 }}>
              {s.suggested_qty > 0 ? `Buy ${s.suggested_qty}` : 'Skip'}
            </span>
          </div>
          {s.suggested_qty > 0 && (
            <div className="row" style={{ marginTop: 8 }}>
              <button className="btn sm ghost grow" onClick={() => act(s, 'accepted')}>✓ Accept</button>
              <button className="btn sm warn grow" onClick={() => act(s, 'ignored')}>Ignore</button>
            </div>
          )}
        </div>
      ))}

      <button className="btn" onClick={shareOrderList}>📤 {t(lang, 'sendOrderList')}</button>

      <div className="sec">{t(lang, 'forecastAccuracy')}</div>
      <div className="stats">
        <div className="stat">
          <div className="v">{data.accuracy_pct != null ? `${data.accuracy_pct}%` : '—'}</div>
          <div className="l">
            {data.accuracy_pct != null ? t(lang, 'forecastAccuracy') : 'Not enough sales yet to measure'}
          </div>
        </div>
        <div className="stat">
          <div className="v">{data.wape != null ? data.wape : '—'}</div>
          <div className="l">Backtest WAPE</div>
        </div>
      </div>
      <div className="meta">{data.disclaimer}</div>
    </div>
  );
}

export function PricesScreen({ lang }) {
  const [category, setCategory] = useState('Vegetables');
  const [items, setItems] = useState([]);

  useEffect(() => {
    apiGet(`/api/prices?category=${encodeURIComponent(category)}`)
      .then((r) => setItems(r.data.items || []))
      .catch(() => {});
  }, [category]);

  return (
    <div>
      <h2>{t(lang, 'pricesTitle')}</h2>
      <div className="sub">Today · Jaipur area · low / avg / high</div>

      <div className="chips">
        {['Vegetables', 'Grains', 'Pulses', 'Oil', 'all'].map((c) => (
          <button key={c} className={`chip ${category === c ? 'on' : ''}`} onClick={() => setCategory(c)}>
            {c === 'all' ? 'All' : c}
          </button>
        ))}
      </div>

      {items.map((x) => {
        const span = x.high - x.low;
        const pos = span > 0 ? ((x.avg - x.low) / span) * 100 : 50;
        const hasTrend = x.trend_pct != null;
        const up = hasTrend && x.trend_pct > 0;
        const trColor = up ? 'var(--red)' : hasTrend && x.trend_pct < 0 ? 'var(--green)' : 'var(--muted)';
        const trLabel = !hasTrend
          ? 'new this week'
          : up
            ? `▲ ${x.trend_pct}% vs last week`
            : x.trend_pct < 0
              ? `▼ ${Math.abs(x.trend_pct)}% vs last week`
              : '– same as last week';
        return (
          <div key={x.item_name} className="card">
            <div className="between">
              <div className="item-name">{x.item_name}</div>
              <span style={{ color: trColor, fontWeight: 700, fontSize: 13 }}>{trLabel}</span>
            </div>
            <div className="range-bar">
              <span className="range-dot" style={{ left: `calc(${pos}% - 7px)` }} />
            </div>
            <div className="between meta">
              <span>Low ₹{x.low}</span>
              <span>Avg ₹{x.avg}/{x.unit}</span>
              <span>High ₹{x.high}</span>
            </div>
          </div>
        );
      })}
      <div className="meta">
        Sources: Agmarknet, e-NAM, Dept. of Consumer Affairs, and anonymised bills. Shown as a range, never a fixed price.
      </div>
    </div>
  );
}

export function SettingsScreen({ lang, setLang, shopId, onBack, showToast }) {
  async function handleExport() {
    try {
      const { data } = await apiGet(`/api/shop/${shopId}/export`);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `stocksaathi-shop-${shopId}.json`;
      a.click();
      URL.revokeObjectURL(url);
      showToast('Exported shop data JSON ✓');
    } catch (e) {
      showToast(e.message);
    }
  }

  return (
    <div>
      <button className="back-btn" onClick={onBack}>{t(lang, 'back')}</button>
      <h2>{t(lang, 'settingsPrivacy')}</h2>
      <div className="sub">DPDP Act 2023 controls & language</div>

      <div className="sec">{t(lang, 'chooseLanguage')}</div>
      <div className="lang-grid">
        <button className={lang === 'hi' ? 'on' : ''} onClick={() => setLang('hi')}>हिन्दी</button>
        <button className={lang === 'en' ? 'on' : ''} onClick={() => setLang('en')}>English</button>
      </div>

      <div className="card">
        <b>Data portability & consent</b>
        <div className="meta" style={{ margin: '6px 0 10px' }}>
          You own your shop records. Export your products, batches, suppliers, and sales anytime.
        </div>
        <button className="btn ghost" onClick={handleExport}>⬇️ {t(lang, 'exportData')}</button>
      </div>
    </div>
  );
}
