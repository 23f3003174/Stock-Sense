import React, { useEffect, useState } from 'react';
import { apiGet, apiPatch, apiPost } from '../api';
import { t } from '../i18n';

const L = (lang, en, hi) => (lang === 'hi' ? hi : en);

const TIP_TITLE = {
  rain_or_humidity: ['Rain or high humidity', 'बारिश या नमी'],
  temp_drop: ['Getting colder', 'ठंड बढ़ रही है'],
  heatwave: ['Heatwave', 'लू'],
  poor_aqi: ['Poor air quality', 'खराब हवा'],
};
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

  function shareLocation() {
    if (!navigator.geolocation) return showToast(L(lang, 'This phone does not share location', 'यह फ़ोन लोकेशन नहीं देता'));
    setSyncing(true);
    navigator.geolocation.getCurrentPosition(
      async (p) => {
        try {
          await apiPost(`/api/shop/${shopId}/location`, { lat: p.coords.latitude, lng: p.coords.longitude });
          loadWeather(true);
        } catch (e) {
          setSyncing(false);
          showToast(e.message);
        }
      },
      () => {
        setSyncing(false);
        showToast(L(lang, 'Allow location in your browser and try again', 'ब्राउज़र में लोकेशन की अनुमति दें और फिर कोशिश करें'));
      },
      { timeout: 10000 },
    );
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

      {data.location_known === false ? (
        <div className="alert a-orange">
          <b>{L(lang, 'Where is your shop?', 'आपकी दुकान कहाँ है?')}</b>
          {L(lang, 'Share your location while you are at the shop to see its weather.', 'दुकान पर रहते हुए लोकेशन दें, तभी वहाँ का मौसम दिखेगा।')}
          <button className="btn sm" style={{ marginTop: 8 }} disabled={syncing} onClick={shareLocation}>
            📍 {L(lang, 'Use my location', 'मेरी लोकेशन लें')}
          </button>
        </div>
      ) : data.has_forecast === false && (
        <div className="alert a-orange">
          <b>{L(lang, 'No weather forecast yet', 'अभी मौसम की जानकारी नहीं')}</b>
          {L(lang, 'Tap Refresh when you have internet.', 'इंटरनेट होने पर रिफ़्रेश दबाएँ।')}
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
          <b>{L(lang, ...(TIP_TITLE[tip.condition] || [tip.condition, tip.condition]))}</b>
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

const CONFIDENCE = {
  high: ['p-green', 'Reliable', 'भरोसेमंद'],
  medium: ['p-yellow', 'Fair', 'ठीक-ठाक'],
  low: ['p-orange', 'Early guess', 'शुरुआती अनुमान'],
};

export function ForecastScreen({ lang, shopId, refreshKey, showToast }) {
  const [data, setData] = useState(null);
  const [showRest, setShowRest] = useState(false);

  function load() {
    apiGet(`/api/forecast/${shopId}`).then((r) => setData(r.data)).catch((e) => showToast(e.message));
  }

  useEffect(() => {
    load();
  }, [shopId, refreshKey]);

  async function act(sug, status) {
    try {
      await apiPost(`/api/forecast/suggestion/${sug.suggestion_id}/action`, { status });
      load();
    } catch (e) {
      showToast(e.message);
    }
  }

  if (!data) return <div className="meta">{L(lang, 'Working out what to buy…', 'क्या खरीदें, निकाल रहे हैं…')}</div>;

  const toBuy = data.suggestions.filter((s) => s.suggested_qty > 0);
  const order = toBuy.filter((s) => s.status !== 'ignored');
  const rest = data.suggestions.filter((s) => !(s.suggested_qty > 0));

  function shareOrderList() {
    const msg = [
      L(lang, '*Order list*', '*ऑर्डर सूची*'),
      ...order.map((s, i) => `${i + 1}. ${s.product_name}: ${s.suggested_qty} ${s.unit}`),
    ].join('\n');
    window.open(`https://wa.me/?text=${encodeURIComponent(msg)}`, '_blank', 'noopener');
  }

  return (
    <div>
      <h2>{t(lang, 'forecastTitle')}</h2>
      <div className="sub">
        {L(lang, 'The quantity that should earn you the most, from your own sales', 'आपकी अपनी बिक्री से, वह मात्रा जिससे सबसे ज़्यादा कमाई होनी चाहिए')}
      </div>

      {data.for_tomorrow && (
        <div className="alert a-blue">
          <b>{L(lang, 'For tomorrow morning', 'कल सुबह के लिए')}</b>
          {L(lang, 'Based on what is left in your stock now.', 'अभी आपके स्टॉक में जो बचा है, उसके हिसाब से।')}
        </div>
      )}

      {!data.ready && (
        <div className="alert a-orange">
          <b>
            {L(lang, `Still learning your shop: ${data.days_to_ready} more days of sales needed`, `अभी आपकी दुकान सीख रहा है: ${data.days_to_ready} दिन की बिक्री और चाहिए`)}
          </b>
          {L(lang, 'Treat these as early guesses and buy a little less if unsure.', 'इन्हें शुरुआती अनुमान मानें और शक हो तो थोड़ा कम खरीदें।')}
        </div>
      )}

      {toBuy.length === 0 && (
        <div className="card">
          {data.recording_days === 0
            ? L(lang, 'Record your sales for a few days and your buying list will appear here.', 'कुछ दिन बिक्री लिखें, फिर आपकी खरीद सूची यहाँ दिखेगी।')
            : L(lang, 'You have enough of everything for now.', 'अभी सब कुछ पर्याप्त है।')}
        </div>
      )}

      {toBuy.map((s) => {
        const [pill, en, hi] = CONFIDENCE[s.confidence];
        const decided = s.status !== 'pending';
        return (
          <div key={s.product_id} className="card" style={{ opacity: s.status === 'ignored' ? 0.55 : 1 }}>
            <div className="between">
              <div className="grow">
                <div className="item-name">{s.product_name}</div>
                <span className={`pill ${pill}`}>{L(lang, en, hi)}</span>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div style={{ fontSize: 20, fontWeight: 800, color: 'var(--green)' }}>{s.suggested_qty} {s.unit}</div>
                <div className="meta">
                  {L(lang, s.cover_days <= 1 ? (s.for_tomorrow ? 'for tomorrow' : 'for today') : `for about ${Math.round(s.cover_days)} days`, s.cover_days <= 1 ? (s.for_tomorrow ? 'कल के लिए' : 'आज के लिए') : `लगभग ${Math.round(s.cover_days)} दिन के लिए`)}
                </div>
              </div>
            </div>
            <div className="meta" style={{ marginTop: 6, color: 'var(--ink)' }}>{lang === 'hi' ? s.reason_hi : s.reason}</div>
            {decided ? (
              <div className="between" style={{ marginTop: 8 }}>
                <span className="meta">
                  {s.status === 'ignored' ? L(lang, 'Skipped today', 'आज छोड़ा') : L(lang, '✓ On your list', '✓ आपकी सूची में')}
                </span>
                <button className="btn sm plain" onClick={() => act(s, s.status === 'ignored' ? 'accepted' : 'ignored')}>
                  {L(lang, 'Change', 'बदलें')}
                </button>
              </div>
            ) : (
              <div className="row" style={{ marginTop: 8 }}>
                <button className="btn sm ghost grow" onClick={() => act(s, 'accepted')}>✓ {L(lang, 'Will buy', 'खरीदूँगा')}</button>
                <button className="btn sm plain grow" onClick={() => act(s, 'ignored')}>{L(lang, 'Skip', 'छोड़ें')}</button>
              </div>
            )}
          </div>
        );
      })}

      {order.length > 0 && <button className="btn" onClick={shareOrderList}>📤 {t(lang, 'sendOrderList')}</button>}

      {rest.length > 0 && (
        <>
          <button className="btn sm plain" aria-expanded={showRest} onClick={() => setShowRest(!showRest)}>
            {L(lang, `Don't buy now (${rest.length})`, `अभी न खरीदें (${rest.length})`)} {showRest ? '▴' : '▾'}
          </button>
          {showRest && rest.map((s) => (
            <div key={s.product_id} className="card">
              <div className="item-name">{s.product_name}</div>
              <div className="meta">{lang === 'hi' ? s.reason_hi : s.reason}</div>
            </div>
          ))}
        </>
      )}

      <div className="sec">{L(lang, 'How good are these numbers?', 'ये आँकड़े कितने सही हैं?')}</div>
      <div className="card">
        {data.accuracy_pct != null ? (
          <>
            <b>{L(lang, `${Math.round(data.accuracy_pct)}% accurate`, `${Math.round(data.accuracy_pct)}% सही`)}</b>
            <div className="meta">
              {L(
                lang,
                'Tested on your last 4 weeks: the model forecast each week without seeing it, then we compared with what you really sold.',
                'आपके पिछले 4 हफ़्तों पर जाँचा: मॉडल ने हर हफ़्ते का अनुमान बिना देखे लगाया, फिर असली बिक्री से मिलाया।',
              )}
            </div>
          </>
        ) : (
          <div className="meta">
            {L(lang, 'Not enough sales yet to test. A score appears after about 3 weeks.', 'जाँचने के लिए बिक्री अभी कम है। लगभग 3 हफ़्ते बाद स्कोर दिखेगा।')}
          </div>
        )}
      </div>
      <div className="meta">
        {L(lang, data.disclaimer, 'आपके अपने रिकॉर्ड से अनुमान। सिर्फ़ स्टॉक मात्रा के लिए, इलाज की सलाह नहीं।')}
      </div>
    </div>
  );
}

export function PricesScreen({ lang }) {
  const [data, setData] = useState(null);

  useEffect(() => {
    apiGet('/api/prices').then((r) => setData(r.data)).catch(() => setData({ items: [] }));
  }, []);

  if (!data) return <div className="meta">…</div>;

  return (
    <div>
      <h2>{L(lang, 'What you pay', 'आपके खरीद भाव')}</h2>
      <div className="sub">
        {L(lang, 'Your purchase prices in the last 7 days, compared with the week before', 'पिछले 7 दिन के आपके खरीद भाव, उससे पहले के हफ़्ते की तुलना में')}
      </div>
      {data.sample && (
        <div className="alert a-orange">
          <b>{L(lang, 'Sample prices for the demo', 'डेमो के लिए नमूना भाव')}</b>
          {L(lang, 'These are not real market prices.', 'ये असली बाज़ार भाव नहीं हैं।')}
        </div>
      )}
      {data.items.length === 0 && (
        <div className="card">
          {L(lang, 'Add your purchases with their rate, and price changes will show here.', 'भाव के साथ अपनी खरीद लिखें, फिर भाव के बदलाव यहाँ दिखेंगे।')}
        </div>
      )}
      {data.items.map((x) => {
        const c = x.trend_pct;
        const color = c == null || Math.abs(c) < 1 ? 'var(--muted)' : c > 0 ? 'var(--red)' : 'var(--green)';
        const text = c == null
          ? L(lang, 'no price last week', 'पिछले हफ़्ते भाव नहीं')
          : Math.abs(c) < 1
            ? L(lang, 'same as last week', 'पिछले हफ़्ते जैसा')
            : c > 0
              ? L(lang, `▲ ${c}% costlier`, `▲ ${c}% महँगा`)
              : L(lang, `▼ ${Math.abs(c)}% cheaper`, `▼ ${Math.abs(c)}% सस्ता`);
        return (
          <div key={`${x.item_name}-${x.unit}`} className="card between">
            <div className="grow">
              <div className="item-name">{x.item_name}</div>
              <div style={{ color, fontWeight: 700, fontSize: 13 }}>{text}</div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <b>₹{x.avg}/{x.unit}</b>
              {x.low !== x.high && <div className="meta">₹{x.low}–{x.high}</div>}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function ReturnWindows({ lang, shopId, showToast }) {
  const [suppliers, setSuppliers] = useState([]);

  useEffect(() => {
    apiGet(`/api/suppliers/${shopId}`).then((r) => setSuppliers(r.data)).catch(() => {});
  }, [shopId]);

  async function save(s, value) {
    const days = Math.round(Number(value));
    if (value === '' || !(days >= 0 && days <= 365)) return showToast(L(lang, 'Enter 0 to 365 days', '0 से 365 दिन डालें'));
    if (days === s.return_window_days) return;
    try {
      await apiPatch(`/api/suppliers/${s.id}`, { return_window_days: days });
      setSuppliers((all) => all.map((x) => (x.id === s.id ? { ...x, return_window_days: days } : x)));
      showToast(L(lang, `Saved: ${s.name}, ${days} days`, `सेव: ${s.name}, ${days} दिन`));
    } catch (e) {
      showToast(e.message);
    }
  }

  if (!suppliers.length) return null;
  return (
    <div className="card">
      <b>{L(lang, 'Return time for expired stock', 'एक्सपायर माल वापसी का समय')}</b>
      <div className="meta" style={{ margin: '4px 0 6px' }}>
        {L(lang, 'Days after expiry each supplier still takes stock back. Ask them. 0 = never.', 'एक्सपायरी के कितने दिन बाद तक सप्लायर माल वापस लेता है। उनसे पूछें। 0 = कभी नहीं।')}
      </div>
      {suppliers.map((s) => (
        <label key={s.id} className="between plan-item">
          <span className="grow">{s.name}</span>
          <input
            type="number"
            inputMode="numeric"
            defaultValue={s.return_window_days}
            onBlur={(e) => save(s, e.target.value)}
            style={{ width: 70, padding: 8, borderRadius: 8, border: '1px solid var(--line)', fontSize: 15 }}
          />
          <span className="meta">{L(lang, 'days', 'दिन')}</span>
        </label>
      ))}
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
      a.download = `stocksense-shop-${shopId}.json`;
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

      <ReturnWindows lang={lang} shopId={shopId} showToast={showToast} />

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
