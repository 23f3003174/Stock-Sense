import React, { useCallback, useEffect, useState } from 'react';
import { apiDelete, apiGet, clearSession, flushOfflineQueue, getOfflineQueue, getToken } from './api';
import { t } from './i18n';
import { label, navFor, SCREEN_LABELS, tabsFor } from './roles';
import LoginSetupScreen from './components/LoginSetupScreen.jsx';
import VoiceScreen from './components/VoiceScreen.jsx';
import BillScanScreen from './components/BillScanScreen.jsx';
import BarcodeSaleScreen from './components/BarcodeSaleScreen.jsx';
import { ExpiryScreen, StockScreen } from './components/StockExpiryScreens.jsx';
import { HealthScreen, WastageScreen } from './components/HealthWastageScreens.jsx';
import {
  ForecastScreen,
  PricesScreen,
  SettingsScreen,
  WeatherScreen,
} from './components/WeatherForecastPricesScreens.jsx';

const L = (lang, en, hi) => (lang === 'hi' ? hi : en);
const rs = (v) => `₹${Math.round(Number(v) || 0).toLocaleString('en-IN')}`;

export default function App() {
  const [lang, setLang] = useState(localStorage.getItem('stocksense_lang') || 'hi');
  const [shopId, setShopId] = useState(null);
  const [shopType, setShopType] = useState(null);
  const [screen, setScreenRaw] = useState(getToken() ? 'loading' : 'login');
  const [dash, setDash] = useState(null);
  const [fromCache, setFromCache] = useState(false);
  const [queueCount, setQueueCount] = useState(getOfflineQueue().length);
  const [refreshKey, setRefreshKey] = useState(0);
  const [toastMsg, setToastMsg] = useState('');

  useEffect(() => localStorage.setItem('stocksense_lang', lang), [lang]);

  const allowed = navFor(shopType);
  // Never open a screen that isn't part of this business type's app.
  const setScreen = useCallback(
    (s) => setScreenRaw(s === 'login' || allowed.includes(s) ? s : 'home'),
    [allowed],
  );

  const showToast = useCallback((msg) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg((prev) => (prev === msg ? '' : prev)), 3000);
  }, []);

  const bumpRefresh = useCallback(() => {
    setRefreshKey((k) => k + 1);
    setQueueCount(getOfflineQueue().length);
  }, []);

  const logout = useCallback(() => {
    clearSession();
    setShopId(null);
    setShopType(null);
    setDash(null);
    setScreenRaw('login');
  }, []);

  // Restore the login on this phone
  useEffect(() => {
    if (!getToken()) return;
    apiGet('/api/auth/me')
      .then(({ data }) => {
        if (!data.shop_id) return logout();
        setShopId(data.shop_id);
        setShopType(data.shop?.type || 'pharmacy');
        setScreenRaw('home');
      })
      .catch(() => logout());
  }, [logout]);

  useEffect(() => {
    window.addEventListener('stocksense:logout', logout);
    return () => window.removeEventListener('stocksense:logout', logout);
  }, [logout]);

  const loadDashboard = useCallback(() => {
    if (!shopId || screen === 'login' || screen === 'loading') return;
    apiGet(`/api/dashboard/${shopId}`)
      .then((res) => {
        setDash(res.data);
        setFromCache(res.fromCache);
        if (res.data?.shop?.type) setShopType(res.data.shop.type);
      })
      .catch(() => {});
  }, [shopId, screen, refreshKey]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  useEffect(() => {
    function handleOnline() {
      if (!shopId) return;
      flushOfflineQueue(shopId)
        .then((res) => {
          if (res.failed_count > 0) {
            showToast(`⚠️ ${res.failed_count} offline action(s) could not be saved: ${res.failed_errors[0]}`);
            bumpRefresh();
          } else if (res.synced_count > 0) {
            showToast(`Synced ${res.synced_count} offline actions ✓`);
            bumpRefresh();
          }
        })
        .catch(() => {});
    }
    window.addEventListener('online', handleOnline);
    if (shopId && navigator.onLine && getOfflineQueue().length > 0) handleOnline();
    return () => window.removeEventListener('online', handleOnline);
  }, [shopId, showToast, bumpRefresh]);

  async function deleteMyData() {
    const ok = window.confirm(
      L(lang, 'Delete your shop and all its data permanently? This cannot be undone.', 'दुकान और उसका पूरा डेटा हमेशा के लिए डिलीट करें? यह वापस नहीं होगा।'),
    );
    if (!ok) return;
    try {
      await apiDelete(`/api/shop/${shopId}/data`);
      logout();
    } catch (e) {
      showToast(e.message);
    }
  }

  const loggedIn = screen !== 'login' && screen !== 'loading';
  const medical = shopType === 'pharmacy' || shopType === 'vet';
  const vendor = shopType === 'vendor';
  const health = dash?.health;

  return (
    <div className="app-shell">
      <aside className="side-panel">
        <h1>StockSense</h1>
        <p>
          {L(lang, 'Cut wastage, expiry and dead stock. Earn more profit.', 'खराबी, एक्सपायरी और रुका माल घटाएँ। मुनाफ़ा बढ़ाएँ।')}
        </p>
        {loggedIn &&
          allowed.map((id) => (
            <button key={id} className={`side-nav-btn ${screen === id ? 'on' : ''}`} onClick={() => setScreen(id)}>
              {SCREEN_LABELS[id][0]} {label(lang, id)}
            </button>
          ))}
        {loggedIn && (
          <button className="side-nav-btn" onClick={logout}>
            ↩ {L(lang, 'Log out', 'लॉग आउट')}
          </button>
        )}
      </aside>

      <div className="phone">
        <div className="topbar">
          <span>StockSense</span>
          <div className="row" style={{ gap: 6 }}>
            <button
              onClick={() => setLang((l) => (l === 'hi' ? 'en' : 'hi'))}
              style={{ all: 'unset', cursor: 'pointer', color: 'var(--brand)', fontWeight: 700 }}
            >
              {lang === 'hi' ? 'EN' : 'हिन्दी'}
            </button>
            {loggedIn && (
              <button
                onClick={() => setScreen('settings')}
                style={{ all: 'unset', cursor: 'pointer', fontSize: 15 }}
                title="Settings"
              >
                ⚙️
              </button>
            )}
          </div>
        </div>

        <main className="screen">
          {screen === 'loading' && <div className="meta">…</div>}
          {screen === 'login' && (
            <LoginSetupScreen
              lang={lang}
              setLang={setLang}
              onAuthenticated={(id, type) => {
                setShopId(id);
                if (type) setShopType(type);
                setScreenRaw('home');
                bumpRefresh();
              }}
            />
          )}

          {screen === 'home' && (
            <div>
              <div className="between">
                <div>
                  <h2>Namaste{dash?.shop?.owner_name ? `, ${dash.shop.owner_name.split(' ')[0]} ji` : ''}</h2>
                  <div className="sub">{dash?.shop?.name || ''} · {dash?.today || ''}</div>
                </div>
                <span className={`pill ${fromCache || queueCount > 0 ? 'p-orange' : 'p-green'}`}>
                  {queueCount > 0 ? `⏳ ${queueCount} queued` : fromCache ? t(lang, 'offlineQueued') : `● ${t(lang, 'synced')}`}
                </span>
              </div>

              {/* Business health: the main thing the owner should see */}
              <div className="card health-card" onClick={() => setScreen('health')}>
                <div className="between">
                  <b>📉 {L(lang, 'Business Health · last 30 days', 'बिज़नेस हेल्थ · पिछले 30 दिन')}</b>
                  <span className="meta">›</span>
                </div>
                <div className="row" style={{ marginTop: 6, gap: 14 }}>
                  <div>
                    <div className="v" style={{ color: 'var(--red)' }}>{rs(health?.money_lost)}</div>
                    <div className="meta">{L(lang, 'lost', 'नुकसान')}</div>
                  </div>
                  <div>
                    <div className="v" style={{ color: 'var(--orange)' }}>{rs((health?.money_at_risk || 0) + (health?.profit_missed || 0))}</div>
                    <div className="meta">{L(lang, 'at risk / missed', 'खतरे में / छूटा')}</div>
                  </div>
                </div>
                {health?.top_action && (
                  <div className="meta" style={{ marginTop: 6, color: 'var(--ink)' }}>
                    👉 {lang === 'hi' ? health.top_action_hi : health.top_action}
                  </div>
                )}
              </div>

              <div className="sec">{t(lang, 'todaysActions')}</div>

              {vendor && (
                <div className="alert a-red" onClick={() => setScreen('wastage')}>
                  <b>🗑️ {L(lang, 'Record today’s spoiled stock', 'आज का खराब माल लिखें')}</b>
                  {L(lang, 'Takes 1 minute. This is how the app finds your real loss.', '1 मिनट लगेगा। इसी से असली नुकसान पता चलता है।')}
                </div>
              )}

              {medical && (
                <div className="alert a-red" onClick={() => setScreen('expiry')}>
                  <b>
                    ↩️ {dash?.actions?.return_count ?? 0} {L(lang, 'items to return', 'सामान वापस करें')} · {rs(dash?.actions?.return_value)}
                  </b>
                  {dash?.actions?.min_return_days_left != null
                    ? L(lang, `Return window closes in ${dash.actions.min_return_days_left} days`, `वापसी का समय ${dash.actions.min_return_days_left} दिन में खत्म`)
                    : L(lang, 'Check supplier return windows', 'सप्लायर वापसी समय जाँचें')}
                </div>
              )}

              {!vendor && (dash?.actions?.expiring_soon_count ?? 0) > 0 && (
                <div className="alert a-orange" onClick={() => setScreen('expiry')}>
                  <b>⏰ {dash.actions.expiring_soon_count} {L(lang, 'items expire within 30 days', 'सामान 30 दिन में एक्सपायर')}</b>
                  {L(lang, 'Sell these first or offer a discount', 'इन्हें पहले बेचें या छूट दें')}
                </div>
              )}

              <div className="alert a-green" onClick={() => setScreen('forecast')}>
                <b>
                  🛒 {vendor ? L(lang, 'Mandi buying list', 'मंडी खरीद सूची') : L(lang, 'Buy list ready', 'खरीद सूची तैयार')}: {dash?.actions?.buy_items_count ?? 0}{' '}
                  {L(lang, 'items', 'सामान')}
                </b>
                {L(lang, 'How much to buy, from your own sales', 'आपकी बिक्री के हिसाब से कितना खरीदें')}
              </div>

              {dash?.actions?.weather_alert && (
                <div className="alert a-blue" onClick={() => setScreen('weather')}>
                  <b>🌧️ {L(lang, 'Weather alert', 'मौसम अलर्ट')}</b>
                  {dash.actions.weather_alert}
                </div>
              )}

              <div className="sec">{L(lang, 'Record', 'दर्ज करें')}</div>
              <div className="quick">
                <button onClick={() => setScreen('voice')}>
                  <span className="i">🎙️</span>{t(lang, 'speak')}
                </button>
                {!vendor && (
                  <button onClick={() => setScreen('bill')}>
                    <span className="i">📄</span>{t(lang, 'scanBill')}
                  </button>
                )}
                {!vendor && (
                  <button onClick={() => setScreen('barcode')}>
                    <span className="i">💸</span>{t(lang, 'quickSale')}
                  </button>
                )}
                {allowed.includes('wastage') && (
                  <button onClick={() => setScreen('wastage')}>
                    <span className="i">🗑️</span>{L(lang, 'Wastage', 'खराबी')}
                  </button>
                )}
                {vendor && (
                  <button onClick={() => setScreen('stock')}>
                    <span className="i">📦</span>{L(lang, 'Stock', 'स्टॉक')}
                  </button>
                )}
              </div>

              <div className="stats">
                {medical ? (
                  <div className="stat">
                    <div className="v">{rs(dash?.stats?.saved_this_month)}</div>
                    <div className="l">{t(lang, 'savedThisMonth')}</div>
                  </div>
                ) : (
                  <div className="stat">
                    <div className="v">{dash?.stats?.sku_count ?? 0}</div>
                    <div className="l">{L(lang, 'Items you sell', 'आपके सामान')}</div>
                  </div>
                )}
                <div className="stat">
                  <div className="v">{dash?.stats?.total_units ?? 0}</div>
                  <div className="l">{t(lang, 'itemsInStock')}</div>
                </div>
              </div>

              {allowed.includes('prices') && (
                <div className="card" style={{ cursor: 'pointer' }} onClick={() => setScreen('prices')}>
                  <div className="between">
                    <b>{t(lang, 'marketPricesToday')}</b>
                    <span className="meta">{t(lang, 'seeAll')} ›</span>
                  </div>
                  <div className="meta" style={{ marginTop: 4 }}>
                    {(dash?.top_prices || []).map((p) => `${p.item_name} ₹${p.low}–${p.high}/${p.unit}`).join(' · ')}
                  </div>
                </div>
              )}
            </div>
          )}

          {screen === 'health' && (
            <HealthScreen
              lang={lang}
              shopId={shopId}
              refreshKey={refreshKey}
              onOpen={setScreen}
              showToast={showToast}
              onChanged={bumpRefresh}
            />
          )}
          {screen === 'wastage' && (
            <WastageScreen lang={lang} shopId={shopId} refreshKey={refreshKey} showToast={showToast} onChanged={bumpRefresh} />
          )}

          {screen === 'voice' && (
            <VoiceScreen
              lang={lang}
              shopId={shopId}
              shopType={shopType}
              onBack={() => setScreen('home')}
              onDone={() => {
                bumpRefresh();
                setScreen('stock');
              }}
              showToast={showToast}
            />
          )}

          {screen === 'bill' && (
            <BillScanScreen
              lang={lang}
              shopId={shopId}
              onBack={() => setScreen('home')}
              onDone={() => {
                bumpRefresh();
                setScreen('stock');
              }}
              showToast={showToast}
            />
          )}

          {screen === 'barcode' && (
            <BarcodeSaleScreen
              lang={lang}
              shopId={shopId}
              onBack={() => setScreen('home')}
              showToast={showToast}
              onStockChanged={bumpRefresh}
            />
          )}

          {screen === 'stock' && <StockScreen lang={lang} shopId={shopId} refreshKey={refreshKey} />}
          {screen === 'expiry' && (
            <ExpiryScreen
              lang={lang}
              shopId={shopId}
              refreshKey={refreshKey}
              showToast={showToast}
              onChanged={bumpRefresh}
            />
          )}
          {screen === 'weather' && (
            <WeatherScreen lang={lang} shopId={shopId} onBack={() => setScreen('home')} showToast={showToast} />
          )}
          {screen === 'forecast' && (
            <ForecastScreen lang={lang} shopId={shopId} refreshKey={refreshKey} showToast={showToast} />
          )}
          {screen === 'prices' && <PricesScreen lang={lang} />}
          {screen === 'settings' && (
            <div>
              <SettingsScreen
                lang={lang}
                setLang={setLang}
                shopId={shopId}
                onBack={() => setScreen('home')}
                showToast={showToast}
              />
              <div className="card">
                <button className="btn ghost" onClick={logout}>↩ {L(lang, 'Log out', 'लॉग आउट')}</button>
                <button className="btn danger" style={{ marginTop: 8 }} onClick={deleteMyData}>
                  🗑️ {L(lang, 'Delete my shop and all data', 'मेरी दुकान और सारा डेटा डिलीट करें')}
                </button>
              </div>
            </div>
          )}
        </main>

        {loggedIn && (
          <nav className="tabbar">
            {tabsFor(shopType).map((id) => (
              <button
                key={id}
                className={`${id === 'voice' ? 'add ' : ''}${screen === id ? 'on' : ''}`}
                onClick={() => setScreen(id)}
              >
                <span className="i">{id === 'voice' ? '＋' : SCREEN_LABELS[id][0]}</span>
                {id === 'voice' ? t(lang, 'navAdd') : label(lang, id).split(' ')[0]}
              </button>
            ))}
          </nav>
        )}

        {toastMsg && <div className="toast">{toastMsg}</div>}
      </div>
    </div>
  );
}
