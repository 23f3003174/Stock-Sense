import React, { useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api';

const L = (lang, en, hi) => (lang === 'hi' ? hi : en);
const rs = (v) => `₹${Math.round(Number(v) || 0).toLocaleString('en-IN')}`;

// What the rupee figure on a step means. Never shown without saying which.
const VALUE_LABEL = {
  per_month: ['more per month', 'ज़्यादा हर महीने'],
  one_time: ['one time', 'एक बार'],
  protects: ['profit at stake', 'मुनाफ़ा दाँव पर'],
  cash: ['cash stuck', 'फँसा पैसा'],
};

function PriceInput({ lang, item, onSaved, showToast }) {
  const [price, setPrice] = useState('');
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  async function save() {
    if (!(Number(price) > 0)) return showToast(L(lang, 'Enter the selling price', 'बिक्री भाव डालें'));
    setBusy(true);
    try {
      await apiPost(`/api/products/${item.product_id}/price`, { price: Number(price) });
      setSaved(true);
      onSaved();
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (saved) return <span className="pill p-green">✓ ₹{price}</span>;
  return (
    <span className="row" style={{ gap: 4 }}>
      <input
        type="number"
        inputMode="decimal"
        aria-label={`${L(lang, 'Selling price of', 'बिक्री भाव')} ${item.name}`}
        placeholder="₹"
        value={price}
        onChange={(e) => setPrice(e.target.value)}
        style={{ width: 70, padding: 8, borderRadius: 8, border: '1px solid var(--line)', fontSize: 15 }}
      />
      <button className="btn sm" disabled={busy} onClick={save}>{L(lang, 'Save', 'सेव')}</button>
    </span>
  );
}

function Progress({ lang, progress }) {
  if (!progress) return null;
  const { now, before, days } = progress;
  const lostNow = now.wasted + now.missed;
  const lostBefore = before.wasted + before.missed;
  const diff = lostBefore - lostNow;
  const same = Math.abs(diff) < Math.max(50, lostBefore * 0.05);
  return (
    <div className="card">
      <b>{L(lang, `Last ${days} days compared with the ${days} before`, `पिछले ${days} दिन, उससे पहले के ${days} दिन की तुलना में`)}</b>
      <div className={`plan-verdict ${same ? '' : diff > 0 ? 'good' : 'bad'}`}>
        {same
          ? L(lang, 'Losses are about the same', 'नुकसान लगभग उतना ही है')
          : diff > 0
            ? L(lang, `Losing ${rs(diff)} less`, `${rs(diff)} कम नुकसान`)
            : L(lang, `Losing ${rs(-diff)} more`, `${rs(-diff)} ज़्यादा नुकसान`)}
      </div>
      <table className="plan-table">
        <tbody>
          {[
            [L(lang, 'Sales', 'बिक्री'), before.sales, now.sales],
            [L(lang, 'Thrown away', 'फेंका हुआ माल'), before.wasted, now.wasted],
            [L(lang, 'Missed when out of stock (estimate)', 'माल न होने से छूटा (अनुमान)'), before.missed, now.missed],
            [L(lang, 'Profit after wastage', 'खराबी के बाद मुनाफ़ा'), before.profit, now.profit],
          ].map(([name, a, b]) => (
            <tr key={name}>
              <td>{name}</td>
              <td className="num meta">{rs(a)}</td>
              <td className="num"><b>{rs(b)}</b></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// "What to do next": the profit plan from the model, most valuable step first.
export default function PlanSection({ lang, shopId, refreshKey, onOpen, showToast, onChanged }) {
  const [plan, setPlan] = useState(null);
  const [open, setOpen] = useState(null);
  const [error, setError] = useState('');

  function load() {
    apiGet(`/api/plan/${shopId}`)
      .then((r) => { setPlan(r.data); setError(''); })
      .catch((e) => setError(e.message));
  }
  useEffect(load, [shopId, refreshKey]);

  async function act(step, status) {
    try {
      await apiPost(`/api/plan/${shopId}/action`, { kind: step.kind, items: step.item_ids, status });
      showToast(
        status === 'done'
          ? L(lang, 'Done. It returns only if the problem continues.', 'हो गया। समस्या रही तो ही वापस आएगा।')
          : L(lang, 'Hidden for a month', 'एक महीने के लिए हटाया'),
      );
      setOpen(null);
      load();
      onChanged?.();
    } catch (e) {
      showToast(e.message);
    }
  }

  if (error) return <div className="alert a-red">{error}</div>;
  if (!plan) return <div className="meta">{L(lang, 'Working out your next steps…', 'आपके अगले कदम निकाल रहे हैं…')}</div>;

  return (
    <div>
      {(plan.gain_per_month > 0 || plan.gain_one_time > 0) && (
        <div className="plan-total">
          {plan.gain_per_month > 0 && (
            <div>
              <div className="v">{rs(plan.gain_per_month)}</div>
              <div>{L(lang, 'more profit a month, if you follow this plan (estimate)', 'हर महीने ज़्यादा मुनाफ़ा, अगर यह योजना मानें (अनुमान)')}</div>
            </div>
          )}
          {plan.gain_one_time > 0 && (
            <div>
              <div className="v">{rs(plan.gain_one_time)}</div>
              <div>{L(lang, 'you can still save, one time', 'अभी बचा सकते हैं, एक बार')}</div>
            </div>
          )}
        </div>
      )}

      <div className="sec">{L(lang, 'What to do next', 'आगे क्या करें')}</div>
      {plan.steps.length === 0 && (
        <div className="card">
          {L(lang, 'Nothing urgent. Keep recording sales and wastage every day.', 'अभी कुछ ज़रूरी नहीं। रोज़ बिक्री और खराबी लिखते रहें।')}
        </div>
      )}
      {plan.steps.map((s, i) => {
        const isOpen = open === s.key || (open === null && i === 0);
        const label = VALUE_LABEL[s.value_kind];
        return (
          <div key={s.key} className={`card plan-step ${i === 0 ? 'first' : ''}`}>
            <button className="plan-head" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? '' : s.key)}>
              <span className="plan-num">{i + 1}</span>
              <span className="grow">
                <b>{lang === 'hi' ? s.title_hi : s.title}</b>
                {s.value > 0 && label && (
                  <span className="plan-value">
                    {s.certain ? '' : L(lang, 'about ', 'लगभग ')}{rs(s.value)} {L(lang, label[0], label[1])}
                  </span>
                )}
                {s.came_back && (
                  <span className="meta" style={{ display: 'block' }}>
                    {L(lang, 'You marked this done, but it is still happening', 'आपने इसे पूरा बताया था, पर यह अब भी हो रहा है')}
                  </span>
                )}
              </span>
              <span className="meta" aria-hidden="true">{isOpen ? '▴' : '▾'}</span>
            </button>
            {isOpen && (
              <div className="plan-body">
                <p>{lang === 'hi' ? s.why_hi : s.why}</p>
                {s.items.map((it) => (
                  <div key={it.name} className="between plan-item">
                    <div className="grow">
                      <div style={{ fontWeight: 600 }}>{it.name}</div>
                      <div className="meta">{lang === 'hi' ? it.detail_hi : it.detail}</div>
                    </div>
                    {it.needs_price
                      ? <PriceInput lang={lang} item={it} showToast={showToast} onSaved={() => onChanged?.()} />
                      : it.value > 0 && <b style={{ fontSize: 13 }}>{rs(it.value)}</b>}
                  </div>
                ))}
                <ol>
                  {(lang === 'hi' ? s.how_hi : s.how).map((h) => <li key={h}>{h}</li>)}
                </ol>
                <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
                  {s.screen && onOpen && (
                    <button className="btn sm" onClick={() => onOpen(s.screen)}>{L(lang, 'Open', 'खोलें')}</button>
                  )}
                  {!['learning', 'set_price'].includes(s.kind) && (
                    <>
                      <button className="btn sm ghost" onClick={() => act(s, 'done')}>✓ {L(lang, 'Done', 'हो गया')}</button>
                      <button className="btn sm plain" onClick={() => act(s, 'dismissed')}>{L(lang, 'Not for me', 'मेरे लिए नहीं')}</button>
                    </>
                  )}
                </div>
              </div>
            )}
          </div>
        );
      })}

      <Progress lang={lang} progress={plan.progress} />
    </div>
  );
}
