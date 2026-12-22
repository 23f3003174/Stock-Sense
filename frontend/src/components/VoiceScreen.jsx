import React, { useState } from 'react';
import { apiPost, todayLocal } from '../api';
import { t } from '../i18n';
import CategorySelect from './CategorySelect.jsx';

const L = (lang, en, hi) => (lang === 'hi' ? hi : en);

const SAMPLES = {
  medical: [
    'Dolo 650, das patte, batch AB123, expiry March 2027, rate 28 rupaye',
    '2 Dolo 650 becha',
    'ORS Powder kitna bacha hai?',
  ],
  vendor: ['Tamatar 20 kilo, rate 18 rupaye', '5 kilo Tamatar becha', 'Palak kitna bacha hai?'],
  kirana: ['Toor dal 10 kilo, rate 120 rupaye', '2 kilo Toor dal becha', 'Toor dal kitna bacha hai?'],
};

export default function VoiceScreen({ lang, shopId, shopType, onBack, onDone, showToast }) {
  // Vegetables and loose kirana goods have no printed expiry; the server uses the usual
  // shelf life instead. Medicines always need the real date.
  const expiryRequired = shopType !== 'vendor' && shopType !== 'kirana';
  const SAMPLE_SENTENCES = SAMPLES[shopType] || SAMPLES.medical;
  const [listening, setListening] = useState(false);
  const [transcript, setTranscript] = useState('');
  const [parsed, setParsed] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);

  async function parseText(text) {
    setBusy(true);
    try {
      const { data } = await apiPost('/api/voice/parse', { shop_id: shopId, transcript: text });
      setParsed(data);
      // In a sale, the price that was spoken is the selling price
      const spoken = data.intent === 'record_sale' ? data.extracted.purchase_price : 0;
      setForm({ ...data.extracted, sale_price: spoken > 0 ? spoken : '' });
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  function startMic() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      // Don't pretend the owner said something: tell them, and let them type or tap a sample.
      showToast('Voice input is not supported in this browser. Type the text or tap a sample below.');
      return;
    }

    const rec = new SpeechRec();
    rec.lang = lang === 'hi' ? 'hi-IN' : 'en-IN';
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    setListening(true);
    rec.onresult = (event) => {
      const spoken = event.results[0][0].transcript;
      setTranscript(spoken);
      setListening(false);
      parseText(spoken);
    };
    rec.onerror = () => {
      setListening(false);
      showToast('Mic unavailable — tap a sample sentence below or type directly');
    };
    rec.onend = () => setListening(false);
    rec.start();
  }

  async function handleConfirmSave() {
    if (!parsed || !form) return;
    setBusy(true);
    try {
      if (parsed.intent === 'record_sale') {
        if (!parsed.matched_product_id) {
          showToast('Select a matching product in stock first');
          setBusy(false);
          return;
        }
        const payload = {
          items: [{
            product_id: parsed.matched_product_id,
            qty: Number(form.qty) || 1,
            ...(Number(form.sale_price) > 0 ? { unit_price: Number(form.sale_price) } : {}),
          }],
          date: todayLocal(), // so a sale saved offline keeps its real day
        };
        const { queued } = await apiPost('/api/sales', { shop_id: shopId, ...payload }, {
          action_type: 'record_sale',
          payload,
        });
        showToast(queued ? 'Offline: sale queued for sync' : `Saved sale ✓ ${form.product_name} × ${form.qty}`);
      } else {
        // Never invent an expiry date: the whole expiry/return feature depends on it being real.
        if (expiryRequired && !String(form.expiry_date || '').trim()) {
          showToast('Please enter the expiry date before saving');
          setBusy(false);
          return;
        }
        const payload = {
          product_name: form.product_name,
          category: form.category || '',
          unit: form.unit || 'strip',
          supplier_name: form.supplier_name || '',
          batch_no: form.batch_no || '',
          expiry_date: form.expiry_date,
          qty: Number(form.qty) || 1,
          purchase_price: Number(form.purchase_price) || 0,
          mrp: Number(form.sale_price) || 0,
        };
        const { queued } = await apiPost('/api/inventory/batch', { shop_id: shopId, ...payload }, {
          action_type: 'add_batch',
          payload,
        });
        showToast(queued ? 'Offline: stock queued for sync' : `Saved ✓ ${form.product_name} · ${form.qty} ${form.unit}`);
      }
      onDone();
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  const lowSet = new Set(parsed?.low_confidence_fields || []);

  return (
    <div>
      <button className="back-btn" onClick={onBack}>{t(lang, 'back')}</button>
      <h2>{t(lang, 'voiceTitle')}</h2>
      <div className="sub">{t(lang, 'voiceSub')}</div>

      {!parsed ? (
        <>
          <button className={`mic-btn ${listening ? 'rec' : ''}`} onClick={startMic}>
            {listening ? '■' : '🎙️'}
          </button>
          <div style={{ textAlign: 'center' }} className="meta">
            {listening ? t(lang, 'listening') : t(lang, 'tapToSpeak')}
          </div>

          <div className="sec">Or type / tap sample</div>
          <div className="field">
            <label>Voice text</label>
            <input
              placeholder={`e.g. ${SAMPLE_SENTENCES[0]}`}
              value={transcript}
              onChange={(e) => setTranscript(e.target.value)}
            />
          </div>
          <button
            className="btn"
            disabled={busy || !transcript.trim()}
            onClick={() => parseText(transcript)}
            style={{ marginBottom: 12 }}
          >
            Parse Text
          </button>

          {SAMPLE_SENTENCES.map((s) => (
            <button
              key={s}
              className="card"
              style={{ width: '100%', textAlign: 'left', cursor: 'pointer', fontSize: 13 }}
              onClick={() => {
                setTranscript(s);
                parseText(s);
              }}
            >
              “{s}”
            </button>
          ))}
        </>
      ) : (
        <div>
          <div className="transcript">“{parsed.transcript}”</div>
          <div className="between" style={{ marginBottom: 8 }}>
            <span className="pill p-blue">
              {{
                add_stock: L(lang, 'Adding stock', 'स्टॉक जोड़ रहे हैं'),
                record_sale: L(lang, 'Recording a sale', 'बिक्री लिख रहे हैं'),
                stock_query: L(lang, 'Checking stock', 'स्टॉक देख रहे हैं'),
              }[parsed.intent] || parsed.intent}
            </span>
            {parsed.stock_answer && <span className="pill p-green">{parsed.stock_answer}</span>}
          </div>

          {parsed.intent !== 'stock_query' ? (
            <>
              <div className="sec">{t(lang, 'checkBeforeSave')}</div>
              <div className={`field ${lowSet.has('product_name') ? 'warn' : ''}`}>
                <label>Item {lowSet.has('product_name') ? '⚠️ check' : ''}</label>
                <input value={form.product_name} onChange={(e) => setForm({ ...form, product_name: e.target.value })} />
              </div>
              <div className="row">
                <div className={`field grow ${lowSet.has('qty') ? 'warn' : ''}`}>
                  <label>Quantity</label>
                  <input type="number" value={form.qty} onChange={(e) => setForm({ ...form, qty: e.target.value })} />
                </div>
                <div className="field grow">
                  <label>Unit</label>
                  <input value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })} />
                </div>
              </div>
              <div className="field">
                <label>
                  {parsed.intent === 'record_sale'
                    ? L(lang, `Sold at ₹ per ${form.unit} (blank = usual price)`, `बिक्री भाव ₹ प्रति ${form.unit} (खाली = सामान्य भाव)`)
                    : L(lang, `You sell it at ₹ per ${form.unit}`, `आप बेचते हैं ₹ प्रति ${form.unit}`)}
                </label>
                <input
                  type="number"
                  inputMode="decimal"
                  value={form.sale_price ?? ''}
                  onChange={(e) => setForm({ ...form, sale_price: e.target.value })}
                />
                {parsed.intent === 'record_sale' && Number(form.sale_price) > 0 && Number(form.qty) > 0 && (
                  <div className="meta">
                    = <b>₹{(Number(form.sale_price) * Number(form.qty)).toFixed(0)}</b> {L(lang, 'total', 'कुल')}
                  </div>
                )}
              </div>
              {parsed.intent === 'add_stock' && (
                <>
                  <div className="field">
                    <label>Category (what it's used for)</label>
                    <CategorySelect
                      shopId={shopId}
                      value={form.category}
                      onChange={(v) => setForm({ ...form, category: v })}
                    />
                  </div>
                  <div className="row">
                    {expiryRequired && <div className={`field grow ${lowSet.has('batch_no') ? 'warn' : ''}`}>
                      <label>Batch {lowSet.has('batch_no') ? '⚠️ check' : ''}</label>
                      <input value={form.batch_no} onChange={(e) => setForm({ ...form, batch_no: e.target.value })} />
                    </div>}
                    <div className={`field grow ${expiryRequired && lowSet.has('expiry_date') ? 'warn' : ''}`}>
                      <label>Expiry (YYYY-MM-DD / MM/YYYY){expiryRequired ? '' : ' · optional'}</label>
                      <input value={form.expiry_date} onChange={(e) => setForm({ ...form, expiry_date: e.target.value })} />
                    </div>
                  </div>
                  <div className="row">
                    <div className={`field grow ${lowSet.has('purchase_price') ? 'warn' : ''}`}>
                      <label>{L(lang, `You paid ₹ per ${form.unit}`, `आपने दिए ₹ प्रति ${form.unit}`)}</label>
                      <input type="number" value={form.purchase_price} onChange={(e) => setForm({ ...form, purchase_price: e.target.value })} />
                      {Number(form.purchase_price) > 0 && Number(form.qty) > 0 && (
                        <div className="meta">= <b>₹{(Number(form.purchase_price) * Number(form.qty)).toFixed(0)}</b> {L(lang, 'total', 'कुल')}</div>
                      )}
                    </div>
                    <div className="field grow">
                      <label>Supplier</label>
                      <input value={form.supplier_name} onChange={(e) => setForm({ ...form, supplier_name: e.target.value })} />
                    </div>
                  </div>
                </>
              )}
              <button className="btn" disabled={busy} onClick={handleConfirmSave}>
                {t(lang, 'save')}
              </button>
            </>
          ) : (
            <div className="alert a-green">
              <b>{parsed.stock_answer || 'Product not found in stock'}</b>
              Use Stock screen to inspect batches and expiry.
            </div>
          )}

          <button
            className="btn ghost"
            style={{ marginTop: 8 }}
            onClick={() => {
              setParsed(null);
              setForm(null);
            }}
          >
            {t(lang, 'speakAgain')}
          </button>
        </div>
      )}
    </div>
  );
}
