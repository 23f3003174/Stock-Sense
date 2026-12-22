import React, { useEffect, useState } from 'react';
import { apiGet, apiPost, todayLocal } from '../api';
import { t } from '../i18n';

export default function BarcodeSaleScreen({ lang, shopId, onBack, showToast, onStockChanged }) {
  const [barcode, setBarcode] = useState('');
  const [lookupResult, setLookupResult] = useState(null);
  const [items, setItems] = useState([]);
  const [unmetText, setUnmetText] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    apiGet(`/api/inventory/${shopId}`)
      .then(({ data }) => {
        const seen = new Map();
        for (const row of data.items || []) {
          if (!seen.has(row.product_id)) {
            seen.set(row.product_id, {
              product_id: row.product_id,
              product_name: row.product_name,
              unit: row.unit,
              mrp: row.mrp,
              barcode: row.barcode,
            });
          }
        }
        setItems(Array.from(seen.values()));
      })
      .catch(() => {});
  }, [shopId]);

  async function handleBarcodeLookup() {
    if (!barcode.trim()) return;
    setBusy(true);
    try {
      const { data } = await apiGet(`/api/products/${shopId}/lookup?barcode=${encodeURIComponent(barcode.trim())}`);
      setLookupResult(data);
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function quickSell(product) {
    setBusy(true);
    try {
      const payload = { items: [{ product_id: product.product_id || product.id, qty: 1 }], date: todayLocal() };
      const { data, queued } = await apiPost('/api/sales', { shop_id: shopId, ...payload }, {
        action_type: 'record_sale',
        payload,
      });
      if (queued) {
        showToast(`Offline: 1 ${product.product_name || product.name} sale queued`);
      } else {
        const batchUsed = data.deductions?.[0]?.batch_no || '';
        const soNote = data.stock_outs_triggered?.length ? ' · ⚠️ Out of stock logged!' : '';
        showToast(`Sold 1 ${product.product_name || product.name} (FEFO batch ${batchUsed})${soNote}`);
      }
      onStockChanged();
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function logUnmet() {
    if (!unmetText.trim()) return;
    setBusy(true);
    try {
      const payload = { item_text: unmetText.trim() };
      const { queued } = await apiPost('/api/unmet-requests', { shop_id: shopId, ...payload }, {
        action_type: 'unmet_request',
        payload,
      });
      showToast(queued ? 'Offline: unmet request queued' : `Logged unmet demand: "${unmetText.trim()}"`);
      setUnmetText('');
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <button className="back-btn" onClick={onBack}>{t(lang, 'back')}</button>
      <h2>{t(lang, 'barcode')} & {t(lang, 'quickSale')}</h2>
      <div className="sub">FEFO deduction (earliest-expiring safe batch first)</div>

      <div className="sec">Barcode lookup (F5)</div>
      <div className="row" style={{ marginBottom: 10 }}>
        <div className="field grow" style={{ marginBottom: 0 }}>
          <label>Barcode / QR</label>
          <input value={barcode} onChange={(e) => setBarcode(e.target.value)} />
        </div>
        <button className="btn sm" disabled={busy} onClick={handleBarcodeLookup}>Lookup</button>
      </div>
      {lookupResult && (
        <div className="card" style={{ background: lookupResult.found ? 'var(--green-bg)' : 'var(--orange-bg)' }}>
          {lookupResult.found ? (
            <div className="between">
              <div>
                <div className="item-name">{lookupResult.product.name}</div>
                <div className="meta">In stock: {lookupResult.product.total_qty} {lookupResult.product.unit} · MRP ₹{lookupResult.product.mrp}</div>
              </div>
              <button className="btn sm" onClick={() => quickSell(lookupResult.product)}>Sell 1</button>
            </div>
          ) : (
            <div className="meta">Barcode {lookupResult.barcode} not found. Add it via Voice or Bill Scan.</div>
          )}
        </div>
      )}

      <div className="sec">Quick-tap sale (FEFO) (F7)</div>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 14 }}>
        {items.slice(0, 6).map((p) => (
          <button
            key={p.product_id}
            className="card"
            style={{ textAlign: 'left', cursor: 'pointer', marginBottom: 0 }}
            disabled={busy}
            onClick={() => quickSell(p)}
          >
            <div className="item-name" style={{ fontSize: 13 }}>{p.product_name}</div>
            <div className="meta">Tap to sell 1 {p.unit} · ₹{p.mrp}</div>
          </button>
        ))}
      </div>

      <div className="sec">Item not available (unmet demand)</div>
      <div className="row">
        <div className="field grow" style={{ marginBottom: 0 }}>
          <label>Customer asked for…</label>
          <input
            placeholder="e.g. Zincovit Syrup, N95 Mask"
            value={unmetText}
            onChange={(e) => setUnmetText(e.target.value)}
          />
        </div>
        <button className="btn sm warn" disabled={busy || !unmetText.trim()} onClick={logUnmet}>
          Log Not Available
        </button>
      </div>
    </div>
  );
}
