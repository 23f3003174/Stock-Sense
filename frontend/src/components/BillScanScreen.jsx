import React, { useState } from 'react';
import { apiPost } from '../api';
import { t } from '../i18n';
import CategorySelect from './CategorySelect.jsx';

const SAMPLE_BILL = `GUPTA PHARMA DISTRIBUTORS
INV 4471 · 08/12/2026
DOLO 650 15S  B:AB123 03/27  10  28.00
ORS POWDER    B:OR882 11/27  24  16.50
AZEE 500 3S   B:AZ19  06/27   5  98.00
CETIRIZINE 10 B:CT55  01/28  20  16.00
ODOMOS CRM    B:OD71  09/28  12  68.00`;

export default function BillScanScreen({ lang, shopId, onBack, onDone, showToast }) {
  const [rawText, setRawText] = useState(SAMPLE_BILL);
  const [parsed, setParsed] = useState(null);
  const [busy, setBusy] = useState(false);

  async function extractBill() {
    setBusy(true);
    try {
      const { data } = await apiPost('/api/bill/parse', { shop_id: shopId, raw_text: rawText });
      setParsed(data);
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  function updateRow(idx, field, val) {
    const next = [...parsed.items];
    next[idx] = { ...next[idx], [field]: val };
    setParsed({ ...parsed, items: next });
  }

  function removeRow(idx) {
    setParsed({ ...parsed, items: parsed.items.filter((_, i) => i !== idx) });
  }

  async function confirmAll() {
    setBusy(true);
    try {
      const { data } = await apiPost('/api/bill/confirm', {
        shop_id: shopId,
        supplier_name: parsed.supplier_name,
        invoice_no: parsed.invoice_no,
        date: parsed.date,
        items: parsed.items.map((x) => ({
          product_name: x.product_name,
          category: x.category || '',
          unit: x.unit || 'strip',
          batch_no: x.batch_no,
          expiry_date: x.expiry_date,
          qty: Number(x.qty) || 1,
          purchase_price: Number(x.purchase_price) || 0,
        })),
      });
      showToast(`${data.added_count} items added to stock ✓`);
      onDone();
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <button className="back-btn" onClick={onBack}>{t(lang, 'back')}</button>
      <h2>{t(lang, 'billTitle')}</h2>
      <div className="sub">{t(lang, 'billSub')}</div>

      {!parsed ? (
        <>
          <div className="field">
            <label>Bill OCR Text (sample Gupta Pharma bill pre-loaded)</label>
            <textarea
              rows={7}
              value={rawText}
              onChange={(e) => setRawText(e.target.value)}
              style={{ fontFamily: 'monospace', fontSize: 12, lineHeight: 1.5 }}
            />
          </div>
          <button className="btn" disabled={busy || !rawText.trim()} onClick={extractBill}>
            📄 {t(lang, 'captureBill')}
          </button>
        </>
      ) : (
        <div>
          <div className="card" style={{ background: 'var(--green-bg)', borderColor: '#b7e4cf' }}>
            <b>{parsed.items.length} items found</b> · {parsed.supplier_name} {parsed.invoice_no ? `· Inv ${parsed.invoice_no}` : ''}
          </div>
          <table>
            <thead>
              <tr>
                <th>Item</th>
                <th>Batch</th>
                <th>Exp</th>
                <th>Qty</th>
                <th>Rate ₹</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {parsed.items.map((it, idx) => (
                <tr key={idx} style={it.needs_review ? { background: 'var(--orange-bg)' } : undefined}>
                  <td>
                    <input
                      value={it.product_name}
                      onChange={(e) => updateRow(idx, 'product_name', e.target.value)}
                      style={{ width: 92, border: 'none', background: 'transparent', fontWeight: 600 }}
                    />
                    <CategorySelect
                      shopId={shopId}
                      value={it.category}
                      onChange={(v) => updateRow(idx, 'category', v)}
                      style={{ width: 92, fontSize: 10, border: 'none', background: 'transparent', color: 'var(--muted)' }}
                    />
                  </td>
                  <td>
                    <input
                      value={it.batch_no}
                      onChange={(e) => updateRow(idx, 'batch_no', e.target.value)}
                      style={{ width: 54, border: 'none', background: 'transparent' }}
                    />
                  </td>
                  <td>
                    <input
                      value={it.expiry_date}
                      onChange={(e) => updateRow(idx, 'expiry_date', e.target.value)}
                      style={{ width: 76, border: 'none', background: 'transparent' }}
                    />
                  </td>
                  <td>
                    <input
                      type="number"
                      value={it.qty}
                      onChange={(e) => updateRow(idx, 'qty', e.target.value)}
                      style={{ width: 38, border: 'none', background: 'transparent' }}
                    />
                  </td>
                  <td>
                    <input
                      type="number"
                      value={it.purchase_price}
                      onChange={(e) => updateRow(idx, 'purchase_price', e.target.value)}
                      style={{ width: 46, border: 'none', background: 'transparent' }}
                    />
                  </td>
                  <td>
                    <button
                      onClick={() => removeRow(idx)}
                      style={{ all: 'unset', cursor: 'pointer', color: 'var(--red)', fontWeight: 700 }}
                    >
                      ✕
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="meta" style={{ margin: '8px 0 12px' }}>
            ⚠️ Highlighted rows had low confidence. Tap any cell to edit before saving.
          </div>
          <button className="btn" disabled={busy || parsed.items.length === 0} onClick={confirmAll}>
            {t(lang, 'addAllToStock')}
          </button>
          <button className="btn ghost" style={{ marginTop: 8 }} onClick={() => setParsed(null)}>
            Scan another bill
          </button>
        </div>
      )}
    </div>
  );
}
