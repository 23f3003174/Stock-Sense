import React, { useEffect, useMemo, useState } from 'react';
import { apiGet, apiPost, todayLocal } from '../api';
import PlanSection from './PlanSection.jsx';

const L = (lang, en, hi) => (lang === 'hi' ? hi : en);
const rs = (v) => `₹${Math.round(Number(v) || 0).toLocaleString('en-IN')}`;

const KIND = {
  lost: { pill: 'p-red', en: 'Lost', hi: 'नुकसान' },
  recoverable: { pill: 'p-green', en: 'Can recover', hi: 'वापस मिल सकता है' },
  at_risk: { pill: 'p-orange', en: 'At risk', hi: 'खतरे में' },
  missed: { pill: 'p-yellow', en: 'Missed profit', hi: 'छूटा मुनाफ़ा' },
  locked: { pill: 'p-blue', en: 'Cash stuck', hi: 'फँसा पैसा' },
};

// Business Health: first the plan (what to do next), then the full loss report behind it.
export function HealthScreen({ lang, shopId, refreshKey, onOpen, showToast, onChanged }) {
  const [days, setDays] = useState(30);
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    setError('');
    apiGet(`/api/insights/${shopId}?days=${days}`)
      .then((r) => setData(r.data))
      .catch((e) => setError(e.message));
  }, [shopId, days, refreshKey]);

  const s = data?.summary;
  const actionScreen = {
    wastage: 'wastage',
    expired_lost: 'expiry',
    returnable: 'expiry',
    expiry_risk: 'expiry',
    stockouts: 'forecast',
    over_buying: 'forecast',
    dead_stock: 'stock',
    low_margin: 'stock',
  };

  return (
    <div>
      <h2>{L(lang, 'Business Health', 'बिज़नेस हेल्थ')}</h2>
      <div className="sub">{L(lang, 'Where your shop is losing money, and how to fix it', 'आपकी दुकान में कहाँ नुकसान हो रहा है और कैसे ठीक करें')}</div>

      <PlanSection
        lang={lang}
        shopId={shopId}
        refreshKey={refreshKey}
        onOpen={onOpen}
        showToast={showToast}
        onChanged={onChanged}
      />

      <div className="sec">{L(lang, 'Full report', 'पूरी रिपोर्ट')}</div>
      <div className="chips">
        {[7, 30, 90].map((d) => (
          <button key={d} className={`chip ${days === d ? 'on' : ''}`} onClick={() => setDays(d)}>
            {L(lang, `Last ${d} days`, `पिछले ${d} दिन`)}
          </button>
        ))}
      </div>

      {error && <div className="alert a-red">{error}</div>}
      {!data && !error && <div className="meta">{L(lang, 'Analysing your records…', 'आपके रिकॉर्ड जाँच रहे हैं…')}</div>}

      {data && (
        <>
          {s.guessed_price_pct >= 10 && (
            <div className="alert a-orange">
              {L(
                lang,
                `Profit is only a guess: ${s.guessed_price_pct}% of sales use an assumed selling price (cost + 18%).`,
                `मुनाफ़ा सिर्फ़ अनुमान है: ${s.guessed_price_pct}% बिक्री में भाव माना हुआ है (लागत + 18%)।`,
              )}
            </div>
          )}
          {data.data_note && <div className="alert a-orange">{lang === 'hi' ? data.data_note_hi : data.data_note}</div>}

          <div className="stats">
            <div className="stat">
              <div className="v">{rs(s.revenue)}</div>
              <div className="l">{L(lang, 'Sales', 'बिक्री')}</div>
            </div>
            <div className="stat">
              <div className="v" style={{ color: 'var(--green)' }}>{rs(s.profit_after_losses)}</div>
              <div className="l">
                {L(lang, 'Profit after losses', 'नुकसान के बाद मुनाफ़ा')}
                {s.gross_margin_pct != null && ` · ${L(lang, 'margin', 'मार्जिन')} ${s.gross_margin_pct}%`}
              </div>
            </div>
          </div>
          <div className="stats">
            <div className="stat">
              <div className="v" style={{ color: 'var(--red)' }}>{rs(s.money_lost)}</div>
              <div className="l">{L(lang, 'Money lost (wastage, expiry, below cost)', 'नुकसान (खराबी, एक्सपायरी, घाटे पर बिक्री)')}</div>
            </div>
            <div className="stat">
              <div className="v" style={{ color: 'var(--orange)' }}>{rs(s.money_at_risk + s.profit_missed)}</div>
              <div className="l">{L(lang, 'At risk + missed profit', 'खतरे में + छूटा मुनाफ़ा')}</div>
            </div>
          </div>
          {(s.money_recoverable > 0 || s.money_locked > 0) && (
            <div className="stats">
              <div className="stat">
                <div className="v" style={{ color: 'var(--green)' }}>{rs(s.money_recoverable)}</div>
                <div className="l">{L(lang, 'You can still get back', 'अभी वापस मिल सकता है')}</div>
              </div>
              <div className="stat">
                <div className="v" style={{ color: 'var(--blue)' }}>{rs(s.money_locked)}</div>
                <div className="l">{L(lang, 'Cash stuck in slow stock', 'धीमे माल में फँसा पैसा')}</div>
              </div>
            </div>
          )}

          <div className="sec">{L(lang, 'Problems found', 'मिली समस्याएँ')}</div>
          {data.issues.length === 0 && (
            <div className="card">
              {L(lang, 'No money leaks found in this period. Keep recording sales and wastage daily.', 'इस अवधि में कोई नुकसान नहीं मिला। रोज़ बिक्री और खराबी लिखते रहें।')}
            </div>
          )}
          {data.issues.map((iss) => {
            const k = KIND[iss.kind];
            const isOpen = open === iss.type;
            return (
              <div key={iss.type} className="card" style={{ cursor: 'pointer' }} onClick={() => setOpen(isOpen ? null : iss.type)}>
                <div className="between">
                  <b>{lang === 'hi' ? iss.title_hi : iss.title}</b>
                  <span className={`pill ${k.pill}`}>{rs(iss.value)}</span>
                </div>
                <div className="meta" style={{ marginTop: 2 }}>
                  {L(lang, k.en, k.hi)} · {lang === 'hi' ? iss.explanation_hi : iss.explanation}
                </div>
                {isOpen && (
                  <div style={{ marginTop: 8 }}>
                    {iss.items.map((it, j) => (
                      <div key={j} className="between" style={{ borderTop: '1px solid var(--line)', padding: '6px 0' }}>
                        <div className="grow">
                          <div style={{ fontWeight: 600, fontSize: 14 }}>{it.name}</div>
                          <div className="meta">{it.detail}</div>
                        </div>
                        {it.value > 0 && <b style={{ fontSize: 13 }}>{rs(it.value)}</b>}
                      </div>
                    ))}
                    <div className="sec" style={{ marginTop: 6 }}>{L(lang, 'How to fix', 'कैसे ठीक करें')}</div>
                    <ul style={{ margin: '0 0 8px', paddingLeft: 18, fontSize: 13 }}>
                      {(lang === 'hi' ? iss.actions_hi : iss.actions).map((a) => <li key={a}>{a}</li>)}
                    </ul>
                    {actionScreen[iss.type] && onOpen && (
                      <button
                        className="btn sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpen(actionScreen[iss.type]);
                        }}
                      >
                        {L(lang, 'Open', 'खोलें')} ›
                      </button>
                    )}
                  </div>
                )}
                {!isOpen && <div className="meta" style={{ marginTop: 4 }}>{L(lang, 'Tap to see items and fixes ›', 'सामान और उपाय देखने के लिए दबाएँ ›')}</div>}
              </div>
            );
          })}
          <div className="meta" style={{ margin: '10px 2px' }}>{L(lang, data.method, 'आपकी अपनी बिक्री, खरीद, स्टॉक, खराबी और स्टॉक खत्म होने के रिकॉर्ड से गणना। मूल्य खरीद भाव पर।')}</div>
        </>
      )}
    </div>
  );
}

const REASONS = [
  ['spoiled', '🥀', 'Spoiled / rotten', 'सड़ा / खराब'],
  ['damaged', '💥', 'Damaged', 'टूटा / डैमेज'],
  ['expired', '⏰', 'Expired', 'एक्सपायर'],
  ['other', '•', 'Other', 'अन्य'],
];

// Wastage log: what was thrown away today. This is what the loss model learns from.
export function WastageScreen({ lang, shopId, refreshKey, showToast, onChanged }) {
  const [stock, setStock] = useState([]);
  const [log, setLog] = useState(null);
  const [productId, setProductId] = useState('');
  const [qty, setQty] = useState('');
  const [reason, setReason] = useState('spoiled');
  const [busy, setBusy] = useState(false);

  function load() {
    apiGet(`/api/inventory/${shopId}`).then((r) => setStock(r.data.items || [])).catch(() => {});
    apiGet(`/api/wastage/${shopId}?days=30`).then((r) => setLog(r.data)).catch(() => {});
  }
  useEffect(load, [shopId, refreshKey]);

  // One row per product (stock list is per batch)
  const products = useMemo(() => {
    const m = new Map();
    for (const b of stock) {
      const p = m.get(b.product_id) || { id: b.product_id, name: b.product_name, unit: b.unit, qty: 0 };
      p.qty += Number(b.qty) || 0;
      m.set(b.product_id, p);
    }
    return [...m.values()].filter((p) => p.qty > 0).sort((a, b) => a.name.localeCompare(b.name));
  }, [stock]);
  const selected = products.find((p) => String(p.id) === String(productId));

  async function save() {
    const q = Number(qty);
    if (!selected || !(q > 0)) return showToast(L(lang, 'Pick an item and quantity', 'सामान और मात्रा चुनें'));
    setBusy(true);
    try {
      const payload = { product_id: selected.id, qty: q, reason, date: todayLocal() };
      const { data, queued } = await apiPost('/api/wastage', { shop_id: shopId, ...payload }, { action_type: 'wastage', payload });
      showToast(
        queued
          ? L(lang, 'Saved offline, will sync', 'ऑफ़लाइन सेव, बाद में सिंक होगा')
          : `${L(lang, 'Recorded', 'दर्ज किया')}: ${data.product_name} ${data.qty} · ₹${Math.round(data.value)}`,
      );
      setQty('');
      setProductId('');
      onChanged?.();
      load();
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <h2>{L(lang, 'Wastage / spoilage', 'खराब माल')}</h2>
      <div className="sub">
        {L(lang, 'Every evening, note what you threw away. It shows your real loss and fixes your buying.', 'हर शाम जो माल फेंका, उसे लिखें। इससे असली नुकसान दिखेगा और खरीद सुधरेगी।')}
      </div>

      <div className="field">
        <label>{L(lang, 'Item', 'सामान')}</label>
        <select value={productId} onChange={(e) => setProductId(e.target.value)}>
          <option value="">{L(lang, '— choose —', '— चुनें —')}</option>
          {products.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ({L(lang, 'have', 'है')} {p.qty} {p.unit})
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label>{L(lang, 'Quantity thrown away', 'कितना फेंका')} {selected ? `(${selected.unit})` : ''}</label>
        <input type="number" inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} />
      </div>
      <div className="chips">
        {REASONS.map(([id, icon, en, hi]) => (
          <button key={id} className={`chip ${reason === id ? 'on' : ''}`} onClick={() => setReason(id)}>
            {icon} {L(lang, en, hi)}
          </button>
        ))}
      </div>
      <button className="btn" disabled={busy} onClick={save}>{L(lang, 'Save wastage', 'खराबी सेव करें')}</button>

      <div className="sec">
        {L(lang, 'Last 30 days', 'पिछले 30 दिन')} · {rs(log?.total_value)} {L(lang, 'lost', 'नुकसान')}
      </div>
      {(log?.items || []).length === 0 && (
        <div className="meta">{L(lang, 'Nothing recorded yet.', 'अभी कुछ दर्ज नहीं।')}</div>
      )}
      {(log?.items || []).map((w, i) => (
        <div key={i} className="card between">
          <div className="grow">
            <div className="item-name">{w.product_name}</div>
            <div className="meta">{w.date} · {w.qty} {w.unit} · {w.reason}</div>
          </div>
          <b style={{ color: 'var(--red)' }}>{rs(w.value)}</b>
        </div>
      ))}
    </div>
  );
}
