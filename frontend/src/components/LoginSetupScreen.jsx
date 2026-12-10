import React, { useState } from 'react';
import { apiPost } from '../api';
import { t } from '../i18n';

export default function LoginSetupScreen({ lang, setLang, onAuthenticated }) {
  const [phone, setPhone] = useState('+91 98290 12345');
  const [step, setStep] = useState('phone'); // phone | otp | setup
  const [otp, setOtp] = useState('1234');
  const [userId, setUserId] = useState(1);
  const [ownerName, setOwnerName] = useState('Ramesh Sharma');
  const [shopName, setShopName] = useState('Sharma Medical Store');
  const [shopType, setShopType] = useState('pharmacy');
  const [returnWindow, setReturnWindow] = useState(90);
  const [consent, setConsent] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function handleSendOtp() {
    setBusy(true);
    setError('');
    try {
      const { data } = await apiPost('/api/auth/send-otp', {
        phone: phone.replace(/\s+/g, ''),
        language: lang === 'hi' ? 'hi' : 'en',
      });
      setUserId(data.user_id);
      setStep('otp');
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyOtp(skipToSetup = false) {
    setBusy(true);
    setError('');
    try {
      const { data } = await apiPost('/api/auth/verify-otp', {
        phone: phone.replace(/\s+/g, ''),
        otp,
        language: lang === 'hi' ? 'hi' : 'en',
      });
      setUserId(data.user_id);
      if (skipToSetup || data.needs_setup || !data.shop_id) {
        setStep('setup');
      } else {
        onAuthenticated(data.shop_id);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveSetup() {
    setBusy(true);
    setError('');
    try {
      const { data } = await apiPost('/api/shop/setup', {
        user_id: userId,
        owner_name: ownerName,
        language: lang === 'hi' ? 'hi' : 'en',
        shop_name: shopName,
        shop_type: shopType,
        consent_shared_model: consent,
        consent_analytics: consent,
        default_return_window_days: Number(returnWindow) || 90,
      });
      onAuthenticated(data.id);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', minHeight: '100%' }}>
      <div style={{ fontSize: 48, textAlign: 'center', marginTop: 14 }}>🧾</div>
      <h2 style={{ textAlign: 'center' }}>{t(lang, 'appTitle')}</h2>
      <div className="sub" style={{ textAlign: 'center' }}>{t(lang, 'tagline')}</div>

      <div className="sec">{t(lang, 'chooseLanguage')}</div>
      <div className="lang-grid">
        <button className={lang === 'hi' ? 'on' : ''} onClick={() => setLang('hi')}>हिन्दी</button>
        <button className={lang === 'en' ? 'on' : ''} onClick={() => setLang('en')}>English</button>
      </div>

      {error && <div className="alert a-red">{error}</div>}

      {step === 'phone' && (
        <>
          <div className="field">
            <label>{t(lang, 'mobileNumber')}</label>
            <input value={phone} onChange={(e) => setPhone(e.target.value)} />
          </div>
          <div style={{ flex: 1 }} />
          <button className="btn" disabled={busy} onClick={handleSendOtp}>
            {t(lang, 'sendOtp')}
          </button>
        </>
      )}

      {step === 'otp' && (
        <>
          <div className="field">
            <label>{t(lang, 'verifyOtp')}</label>
            <input value={otp} onChange={(e) => setOtp(e.target.value)} />
          </div>
          <div style={{ display: 'grid', gap: 8, marginTop: 'auto' }}>
            <button className="btn" disabled={busy} onClick={() => handleVerifyOtp(false)}>
              {t(lang, 'verifyOtp')}
            </button>
            <button className="btn ghost" disabled={busy} onClick={() => handleVerifyOtp(true)}>
              {t(lang, 'shopSetup')}
            </button>
          </div>
        </>
      )}

      {step === 'setup' && (
        <>
          <div className="field">
            <label>{t(lang, 'ownerName')}</label>
            <input value={ownerName} onChange={(e) => setOwnerName(e.target.value)} />
          </div>
          <div className="field">
            <label>{t(lang, 'shopName')}</label>
            <input value={shopName} onChange={(e) => setShopName(e.target.value)} />
          </div>
          <div className="row">
            <div className="field grow">
              <label>{t(lang, 'shopType')}</label>
              <select value={shopType} onChange={(e) => setShopType(e.target.value)}>
                <option value="pharmacy">Pharmacy / Medical</option>
                <option value="vet">Vet Medical</option>
                <option value="kirana">Kirana</option>
                <option value="vendor">Fruit & Veg Vendor</option>
              </select>
            </div>
            <div className="field grow">
              <label>{t(lang, 'returnWindow')}</label>
              <input type="number" value={returnWindow} onChange={(e) => setReturnWindow(e.target.value)} />
            </div>
          </div>
          <label className="card row" style={{ fontSize: 12, cursor: 'pointer' }}>
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <span>{t(lang, 'consentLabel')}</span>
          </label>
          <button className="btn" disabled={busy || !consent} onClick={handleSaveSetup}>
            {t(lang, 'saveAndStart')}
          </button>
        </>
      )}
    </div>
  );
}
