import React, { useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api';
import { t } from '../i18n';

const DOT = { red: '🔴', orange: '🟠', yellow: '🟡', green: '🟢' };
const PILL = { red: 'p-red', orange: 'p-orange', yellow: 'p-yellow', green: 'p-green' };

export function StockScreen({ lang, shopId, refreshKey }) {
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('all');
  const [category, setCategory] = useState('all');
  const [data, setData] = useState({ items: [], categories: [] });

  useEffect(() => {
    const q = new URLSearchParams({ search, status, category }).toString();
    apiGet(`/api/inventory/${shopId}?${q}`)
      .then((res) => setData(res.data))
      .catch(() => {});
  }, [shopId, search, status, category, refreshKey]);

  return (
    <div>
      <h2>{t(lang, 'stockTitle')}</h2>
      <div className="search-box">
        <span>🔍</span>
        <input
          placeholder={t(lang, 'searchHint')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      <div className="chips">
        {[
          ['all', 'All'],
          ['expired', '🔴 Expired'],
          ['soon', '🟠 ≤30 days'],
          ['watch', '🟡 31–90 days'],
          ['safe', '🟢 Safe'],
        ].map(([k, lbl]) => (
          <button
            key={k}
            className={`chip ${status === k ? 'on' : ''}`}
            onClick={() => setStatus(k)}
          >
            {lbl}
          </button>
        ))}
      </div>

      <div className="chips">
        <button className={`chip ${category === 'all' ? 'on' : ''}`} onClick={() => setCategory('all')}>
          All categories
        </button>
        {(data.categories || []).map((c) => (
          <button
            key={c}
            className={`chip ${category === c ? 'on' : ''}`}
            onClick={() => setCategory(c)}
          >
            {c}
          </button>
        ))}
      </div>

      {(data.items || []).map((x) => (
        <div key={x.batch_id} className="card">
          <div className="between">
            <div className="grow">
              <div className="item-name">{DOT[x.color]} {x.product_name}</div>
              <div className="meta">
                Batch {x.batch_no} · Exp {x.expiry_date} · {x.qty} {x.unit} · {x.supplier_name}
              </div>
            </div>
            <span className={`pill ${PILL[x.color]}`}>{x.label}</span>
          </div>
        </div>
      ))}
      {data.items?.length === 0 && <div className="meta">No matching stock items.</div>}
    </div>
  );
}

export function ExpiryScreen({ lang, shopId, refreshKey, showToast, onChanged }) {
  const [summary, setSummary] = useState(null);
  const [deadStock, setDeadStock] = useState([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    apiGet(`/api/expiry/${shopId}`).then((r) => setSummary(r.data)).catch(() => {});
    apiGet(`/api/inventory/${shopId}/dead-stock`).then((r) => setDeadStock(r.data.items || [])).catch(() => {});
  }, [shopId, refreshKey]);

  async function handleReturnClaim(group, markReturned) {
    setBusy(true);
    try {
      if (!markReturned && group.whatsapp_text) {
        if (navigator.clipboard) {
          await navigator.clipboard.writeText(group.whatsapp_text).catch(() => {});
        }
      }
      await apiPost('/api/returns', {
        shop_id: shopId,
        supplier_id: group.supplier_id,
        batch_ids: group.items.map((i) => i.batch_id),
        mark_returned: markReturned,
      });
      showToast(
        markReturned
          ? `Marked ₹${group.total_value} returned to ${group.supplier_name}`
          : `Return list copied for WhatsApp (${group.supplier_name})`
      );
      onChanged();
    } catch (e) {
      showToast(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!summary) return <div className="meta">Loading expiry report…</div>;

  return (
    <div>
      <h2>{t(lang, 'expiryTitle')}</h2>
      <div className="sub">Return window tracking & loss prevention</div>

      <div className="stats">
        <div className="stat" style={{ background: 'var(--red-bg)' }}>
          <div className="v" style={{ color: 'var(--red)' }}>₹{summary.returnable_value}</div>
          <div className="l">{t(lang, 'canBeReturned')}</div>
        </div>
        <div className="stat" style={{ background: '#f2f4f7' }}>
          <div className="v">₹{summary.lost_value}</div>
          <div className="l">{t(lang, 'lostMissed')}</div>
        </div>
      </div>

      <div className="sec">{t(lang, 'returnNow')}</div>
      {(summary.return_by_supplier || []).map((grp) => (
        <div key={grp.supplier_id} className="card">
          <div className="between" style={{ marginBottom: 6 }}>
            <b>{grp.supplier_name}</b>
            <span className="pill p-red">₹{grp.total_value}</span>
          </div>
          {grp.items.map((it) => (
            <div key={it.batch_id} className="between" style={{ padding: '4px 0', borderTop: '1px solid var(--line)' }}>
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>{it.product_name}</div>
                <div className="meta">{it.batch_no} · {it.qty} {it.unit} · ₹{it.value}</div>
              </div>
              <span className={`pill ${it.days_to_deadline <= 14 ? 'p-red' : 'p-orange'}`}>
                {it.days_to_deadline}d left
              </span>
            </div>
          ))}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn sm grow" disabled={busy} onClick={() => handleReturnClaim(grp, false)}>
              📤 WhatsApp List
            </button>
            <button className="btn sm ghost grow" disabled={busy} onClick={() => handleReturnClaim(grp, true)}>
              ✓ {t(lang, 'markReturned')}
            </button>
          </div>
        </div>
      ))}
      {summary.return_by_supplier?.length === 0 && (
        <div className="alert a-green"><b>No pending expired returns!</b>All return claims are up to date.</div>
      )}

      <div className="sec">{t(lang, 'expiringSoon')}</div>
      {(summary.expiring_soon || []).map((x) => (
        <div key={x.batch_id} className="card">
          <div className="between">
            <div>
              <div className="item-name">{x.product_name}</div>
              <div className="meta">Batch {x.batch_no} · {x.qty} {x.unit}</div>
            </div>
            <span className="pill p-orange">{x.label}</span>
          </div>
        </div>
      ))}

      <div className="sec">{t(lang, 'deadStock')}</div>
      {deadStock.map((d) => (
        <div key={d.product_id} className="card">
          <div className="between">
            <div className="grow">
              <div className="item-name">{d.product_name}</div>
              <div className="meta">{d.qty_on_hand} {d.unit} · ₹{d.locked_value} locked · {d.suggestion}</div>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}
