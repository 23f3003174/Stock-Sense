import React, { useCallback, useEffect, useState } from 'react';
import { apiGet, flushOfflineQueue, getOfflineQueue } from './api';
import { t } from './i18n';
import LoginSetupScreen from './components/LoginSetupScreen.jsx';
import VoiceScreen from './components/VoiceScreen.jsx';
import BillScanScreen from './components/BillScanScreen.jsx';
import BarcodeSaleScreen from './components/BarcodeSaleScreen.jsx';
import { ExpiryScreen, StockScreen } from './components/StockExpiryScreens.jsx';
import {
  ForecastScreen,
  PricesScreen,
  SettingsScreen,
  WeatherScreen,
} from './components/WeatherForecastPricesScreens.jsx';

export default function App() {
  const [lang, setLang] = useState('hi');
  const [shopId, setShopId] = useState(1);
  const [screen, setScreen] = useState('login');
  const [dash, setDash] = useState(null);
  const [fromCache, setFromCache] = useState(false);
  const [queueCount, setQueueCount] = useState(getOfflineQueue().length);
  const [refreshKey, setRefreshKey] = useState(0);
  const [toastMsg, setToastMsg] = useState('');

  const showToast = useCallback((msg) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg((prev) => (prev === msg ? '' : prev)), 2600);
  }, []);

  const bumpRefresh = useCallback(() => {
    setRefreshKey((k) => k + 1);
    setQueueCount(getOfflineQueue().length);
  }, []);

  const loadDashboard = useCallback(() => {
    if (!shopId || screen === 'login') return;
    apiGet(`/api/dashboard/${shopId}`)
      .then((res) => {
        setDash(res.data);
        setFromCache(res.fromCache);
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
    // Also flush anything left queued from an earlier session once we're logged in and online,
    // not only when the browser fires an 'online' event.
    if (screen !== 'login' && navigator.onLine && getOfflineQueue().length > 0) handleOnline();
    return () => window.removeEventListener('online', handleOnline);
  }, [shopId, screen, showToast, bumpRefresh]);

  const navItems = [
    ['home', '1. Home — today’s actions'],
    ['voice', '2. Add / sell by voice'],
    ['bill', '3. Scan purchase bill'],
    ['barcode', '4. Barcode & FEFO sale'],
    ['stock', '5. Stock list'],
    ['expiry', '6. Expiry & returns'],
    ['weather', '7. Weather & demand tips'],
    ['forecast', '8. Buy suggestions (forecast)'],
    ['prices', '9. Market prices'],
    ['settings', '10. Settings & DPDP export'],
  ];

  return (
    <div className="app-shell">
      <aside className="side-panel">
        <h1>StockSaathi MVP</h1>
        <p>
          Voice-first, weather-aware inventory assistant. Switch screens below or tap directly inside the phone.
        </p>
        {navItems.map(([id, label]) => (
          <button
            key={id}
            className={`side-nav-btn ${screen === id ? 'on' : ''}`}
            onClick={() => setScreen(id)}
          >
            {label}
          </button>
        ))}
        <button className="side-nav-btn" onClick={() => setScreen('login')}>
          ↺ Login / Shop Setup
        </button>
      </aside>

      <div className="phone">
        <div className="topbar">
          <span>StockSaathi</span>
          <div className="row" style={{ gap: 6 }}>
            <button
              onClick={() => setLang((l) => (l === 'hi' ? 'en' : 'hi'))}
              style={{ all: 'unset', cursor: 'pointer', color: 'var(--brand)', fontWeight: 700 }}
            >
              {lang === 'hi' ? 'EN' : 'हिन्दी'}
            </button>
            {screen !== 'login' && (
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
          {screen === 'login' && (
            <LoginSetupScreen
              lang={lang}
              setLang={setLang}
              onAuthenticated={(id) => {
                setShopId(id);
                setScreen('home');
                bumpRefresh();
              }}
            />
          )}

          {screen === 'home' && (
            <div>
              <div className="between">
                <div>
                  <h2>Namaste, {dash?.shop?.owner_name?.split(' ')[0] || 'Ramesh'} ji</h2>
                  <div className="sub">{dash?.shop?.name || 'Sharma Medical Store'} · {dash?.today || ''}</div>
                </div>
                <span className={`pill ${fromCache || queueCount > 0 ? 'p-orange' : 'p-green'}`}>
                  {queueCount > 0 ? `⏳ ${queueCount} queued` : fromCache ? t(lang, 'offlineQueued') : `● ${t(lang, 'synced')}`}
                </span>
              </div>

              <div className="sec">{t(lang, 'todaysActions')}</div>

              <div className="alert a-red" onClick={() => setScreen('expiry')}>
                <b>
                  {dash?.actions?.return_count ?? 0} items to return · ₹{dash?.actions?.return_value ?? 0}
                </b>
                {dash?.actions?.min_return_days_left != null
                  ? `Return window closes in ${dash.actions.min_return_days_left} days`
                  : 'Check supplier return windows'}
              </div>

              <div className="alert a-orange" onClick={() => setScreen('expiry')}>
                <b>{dash?.actions?.expiring_soon_count ?? 0} items expire within 30 days</b>
                Sell these first (FEFO) or offer a discount
              </div>

              <div className="alert a-green" onClick={() => setScreen('forecast')}>
                <b>🛒 Buy list ready: {dash?.actions?.buy_items_count ?? 0} items</b>
                Forecasted for your next purchase with reasons
              </div>

              {dash?.actions?.weather_alert && (
                <div className="alert a-blue" onClick={() => setScreen('weather')}>
                  <b>🌧️ Weather alert</b>
                  {dash.actions.weather_alert}
                </div>
              )}

              <div className="sec">{t(lang, 'addStock')}</div>
              <div className="quick">
                <button onClick={() => setScreen('voice')}>
                  <span className="i">🎙️</span>{t(lang, 'speak')}
                </button>
                <button onClick={() => setScreen('bill')}>
                  <span className="i">📄</span>{t(lang, 'scanBill')}
                </button>
                <button onClick={() => setScreen('barcode')}>
                  <span className="i">▥</span>{t(lang, 'barcode')}
                </button>
                <button onClick={() => setScreen('barcode')}>
                  <span className="i">💸</span>{t(lang, 'quickSale')}
                </button>
              </div>

              <div className="stats">
                <div className="stat">
                  <div className="v">₹{dash?.stats?.saved_this_month ?? 0}</div>
                  <div className="l">{t(lang, 'savedThisMonth')}</div>
                </div>
                <div className="stat">
                  <div className="v">{dash?.stats?.total_units ?? 0}</div>
                  <div className="l">{t(lang, 'itemsInStock')}</div>
                </div>
              </div>

              <div className="card" style={{ cursor: 'pointer' }} onClick={() => setScreen('prices')}>
                <div className="between">
                  <b>{t(lang, 'marketPricesToday')}</b>
                  <span className="meta">{t(lang, 'seeAll')} ›</span>
                </div>
                <div className="meta" style={{ marginTop: 4 }}>
                  {(dash?.top_prices || [])
                    .map((p) => `${p.item_name} ₹${p.low}–${p.high}/${p.unit}`)
                    .join(' · ')}
                </div>
              </div>
            </div>
          )}

          {screen === 'voice' && (
            <VoiceScreen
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
            <SettingsScreen
              lang={lang}
              setLang={setLang}
              shopId={shopId}
              onBack={() => setScreen('home')}
              showToast={showToast}
            />
          )}
        </main>

        {screen !== 'login' && (
          <nav className="tabbar">
            <button className={screen === 'home' ? 'on' : ''} onClick={() => setScreen('home')}>
              <span className="i">🏠</span>{t(lang, 'navHome')}
            </button>
            <button className={screen === 'stock' ? 'on' : ''} onClick={() => setScreen('stock')}>
              <span className="i">📦</span>{t(lang, 'navStock')}
            </button>
            <button className={`add ${screen === 'voice' ? 'on' : ''}`} onClick={() => setScreen('voice')}>
              <span className="i">＋</span>{t(lang, 'navAdd')}
            </button>
            <button className={screen === 'expiry' ? 'on' : ''} onClick={() => setScreen('expiry')}>
              <span className="i">⏰</span>{t(lang, 'navExpiry')}
            </button>
            <button className={screen === 'prices' ? 'on' : ''} onClick={() => setScreen('prices')}>
              <span className="i">₹</span>{t(lang, 'navPrices')}
            </button>
            <button className={screen === 'forecast' ? 'on' : ''} onClick={() => setScreen('forecast')}>
              <span className="i">🛒</span>{t(lang, 'navBuy')}
            </button>
          </nav>
        )}

        {toastMsg && <div className="toast">{toastMsg}</div>}
      </div>
    </div>
  );
}
