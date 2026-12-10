import React, { useState } from 'react';
import { apiPost, setToken } from '../api';
import { BENEFITS, ROLES } from '../roles';

const L = (lang, en, hi) => (lang === 'hi' ? hi : en);

// Start screen: pick who you are -> see what the app does for you -> sign up (or log in).
export default function LoginSetupScreen({ lang, setLang, onAuthenticated }) {
  const [step, setStep] = useState('role'); // role | soon | intro | register | login
  const [role, setRole] = useState(null);
  const [phone, setPhone] = useState('');
  const [pin, setPin] = useState('');
  const [pin2, setPin2] = useState('');
  const [ownerName, setOwnerName] = useState('');
  const [shopName, setShopName] = useState('');
  const [address, setAddress] = useState('');
  const [returnWindow, setReturnWindow] = useState(90);
  const [consent, setConsent] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const cleanPhone = phone.replace(/\D/g, '');
  const phoneOk = cleanPhone.length === 10 || (cleanPhone.length === 12 && cleanPhone.startsWith('91'));
  const pinOk = /^\d{4,6}$/.test(pin);

  function go(next) {
    setError('');
    setStep(next);
  }

  function pickRole(r) {
    setRole(r);
    go(r.comingSoon ? 'soon' : 'intro');
  }

  function getLocation() {
    return new Promise((resolve) => {
      if (!navigator.geolocation) return resolve(null);
      navigator.geolocation.getCurrentPosition(
        (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude }),
        () => resolve(null),
        { timeout: 6000 },
      );
    });
  }

  async function handleRegister() {
    if (!phoneOk) return setError(L(lang, 'Enter a 10-digit mobile number', '10 अंकों का मोबाइल नंबर डालें'));
    if (!pinOk) return setError(L(lang, 'PIN must be 4–6 digits', 'PIN 4–6 अंकों का होना चाहिए'));
    if (pin !== pin2) return setError(L(lang, 'The two PINs don’t match', 'दोनों PIN एक जैसे नहीं हैं'));
    if (!ownerName.trim() || !shopName.trim()) return setError(L(lang, 'Enter your name and shop name', 'अपना और दुकान का नाम डालें'));
    setBusy(true);
    setError('');
    try {
      // Location is used for the weather forecast near the shop. Optional.
      const loc = await getLocation();
      const { data } = await apiPost('/api/auth/register', {
        phone: cleanPhone,
        pin,
        owner_name: ownerName.trim(),
        language: lang === 'hi' ? 'hi' : 'en',
        shop_name: shopName.trim(),
        shop_type: role.shopType,
        address: address.trim(),
        ...(loc || {}),
        consent_shared_model: consent,
        consent_analytics: consent,
        default_return_window_days: Number(returnWindow) || 90,
      });
      setToken(data.token);
      onAuthenticated(data.shop_id, data.shop?.type || role.shopType);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleLogin(demo = false) {
    const ph = demo ? '9829012345' : cleanPhone;
    const p = demo ? '1234' : pin;
    if (!demo && !phoneOk) return setError(L(lang, 'Enter a 10-digit mobile number', '10 अंकों का मोबाइल नंबर डालें'));
    setBusy(true);
    setError('');
    try {
      const { data } = await apiPost('/api/auth/login', { phone: ph, pin: p });
      setToken(data.token);
      onAuthenticated(data.shop_id, null);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const header = (
    <>
      <div style={{ fontSize: 40, textAlign: 'center', marginTop: 8 }}>🧾</div>
      <h2 style={{ textAlign: 'center', marginBottom: 2 }}>StockSaathi · स्टॉक साथी</h2>
      <div className="sub" style={{ textAlign: 'center' }}>
        {L(lang, 'Cut wastage, expiry and dead stock. Earn more profit.', 'खराबी, एक्सपायरी और रुका माल घटाएँ। मुनाफ़ा बढ़ाएँ।')}
      </div>
      <div className="lang-grid" style={{ marginBottom: 10 }}>
        <button className={lang === 'hi' ? 'on' : ''} onClick={() => setLang('hi')}>हिन्दी</button>
        <button className={lang === 'en' ? 'on' : ''} onClick={() => setLang('en')}>English</button>
      </div>
      {error && <div className="alert a-red">{error}</div>}
    </>
  );

  if (step === 'role') {
    return (
      <div>
        {header}
        <div className="sec">{L(lang, 'Who are you?', 'आप कौन हैं?')}</div>
        {ROLES.map((r) => (
          <button key={r.id} className={`role-card ${r.comingSoon ? 'soon' : ''}`} onClick={() => pickRole(r)}>
            <span className="role-icon">{r.icon}</span>
            <span className="grow">
              <b>{L(lang, r.en, r.hi)}</b>
              {r.comingSoon && <span className="pill p-yellow" style={{ marginLeft: 6 }}>{L(lang, 'Coming soon', 'जल्द')}</span>}
              <span className="meta" style={{ display: 'block' }}>{L(lang, r.doEn, r.doHi)}</span>
            </span>
            <span className="meta">›</span>
          </button>
        ))}
        <button className="btn ghost" style={{ marginTop: 8 }} onClick={() => go('login')}>
          {L(lang, 'Already registered? Log in', 'पहले से रजिस्टर हैं? लॉग इन करें')}
        </button>
      </div>
    );
  }

  if (step === 'soon') {
    return (
      <div>
        {header}
        <button className="back-btn" onClick={() => go('role')}>‹ {L(lang, 'Back', 'वापस')}</button>
        <div className="card" style={{ textAlign: 'center' }}>
          <div style={{ fontSize: 40 }}>{role.icon}</div>
          <h3>{L(lang, role.en, role.hi)}</h3>
          <div className="meta" style={{ marginBottom: 10 }}>{L(lang, role.doEn, role.doHi)}</div>
          <div className="alert a-blue" style={{ textAlign: 'left' }}>
            {L(
              lang,
              'Right now StockSaathi helps small shop owners reduce wastage, expiry and dead stock. This section will open once shops near you are using the app.',
              'अभी स्टॉक साथी छोटे दुकानदारों की खराबी, एक्सपायरी और रुके माल को कम करने में मदद करता है। आपके आस-पास की दुकानें जुड़ने पर यह हिस्सा खुलेगा।',
            )}
          </div>
        </div>
      </div>
    );
  }

  if (step === 'intro') {
    return (
      <div>
        {header}
        <button className="back-btn" onClick={() => go('role')}>‹ {L(lang, 'Back', 'वापस')}</button>
        <div className="sec">
          {role.icon} {L(lang, `What StockSaathi does for you`, 'स्टॉक साथी आपके लिए क्या करेगा')}
        </div>
        {(BENEFITS[role.shopType] || []).map(([icon, en, hi]) => (
          <div key={en} className="card row">
            <span style={{ fontSize: 22 }}>{icon}</span>
            <span>{L(lang, en, hi)}</span>
          </div>
        ))}
        <div className="meta" style={{ margin: '8px 2px 12px' }}>
          {L(
            lang,
            'Record your purchases, sales and wastage for 2 weeks. The app then shows where you lose money and what to fix first.',
            '2 हफ़्ते तक खरीद, बिक्री और खराबी लिखें। फिर ऐप बताएगा कि कहाँ नुकसान हो रहा है और पहले क्या ठीक करें।',
          )}
        </div>
        <button className="btn" onClick={() => go('register')}>{L(lang, 'Create my shop', 'मेरी दुकान बनाएँ')}</button>
      </div>
    );
  }

  if (step === 'register') {
    const medical = role.shopType === 'pharmacy' || role.shopType === 'vet';
    return (
      <div>
        {header}
        <button className="back-btn" onClick={() => go('intro')}>‹ {L(lang, 'Back', 'वापस')}</button>
        <div className="sec">{role.icon} {L(lang, role.en, role.hi)}</div>
        <div className="field">
          <label>{L(lang, 'Your name', 'आपका नाम')}</label>
          <input value={ownerName} onChange={(e) => setOwnerName(e.target.value)} />
        </div>
        <div className="field">
          <label>{L(lang, 'Shop name', 'दुकान का नाम')}</label>
          <input value={shopName} onChange={(e) => setShopName(e.target.value)} />
        </div>
        <div className="field">
          <label>{L(lang, 'Area / market (optional)', 'इलाका / बाज़ार (वैकल्पिक)')}</label>
          <input value={address} onChange={(e) => setAddress(e.target.value)} />
        </div>
        <div className="field">
          <label>{L(lang, 'Mobile number', 'मोबाइल नंबर')}</label>
          <input inputMode="numeric" placeholder="98xxxxxxxx" value={phone} onChange={(e) => setPhone(e.target.value)} />
        </div>
        <div className="row">
          <div className="field grow">
            <label>{L(lang, 'Choose a 4-digit PIN', '4 अंकों का PIN चुनें')}</label>
            <input type="password" inputMode="numeric" maxLength={6} value={pin} onChange={(e) => setPin(e.target.value)} />
          </div>
          <div className="field grow">
            <label>{L(lang, 'PIN again', 'PIN दोबारा')}</label>
            <input type="password" inputMode="numeric" maxLength={6} value={pin2} onChange={(e) => setPin2(e.target.value)} />
          </div>
        </div>
        {medical && (
          <div className="field">
            <label>{L(lang, 'Supplier return window for expired stock (days)', 'एक्सपायर माल वापसी का समय (दिन)')}</label>
            <input type="number" value={returnWindow} onChange={(e) => setReturnWindow(e.target.value)} />
          </div>
        )}
        <label className="card row" style={{ fontSize: 12, cursor: 'pointer' }}>
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
          <span>
            {L(
              lang,
              'I agree that my shop data is stored to give me reports. Anonymous sales totals may improve forecasts (DPDP 2023). I can download or delete my data anytime.',
              'मैं सहमत हूँ कि रिपोर्ट के लिए मेरी दुकान का डेटा रखा जाए। गुमनाम बिक्री आँकड़े पूर्वानुमान सुधारने में उपयोग हो सकते हैं (DPDP 2023)। मैं कभी भी डेटा डाउनलोड या डिलीट कर सकता हूँ।',
            )}
          </span>
        </label>
        <button className="btn" disabled={busy || !consent} onClick={handleRegister}>
          {busy ? '…' : L(lang, 'Start using StockSaathi', 'स्टॉक साथी शुरू करें')}
        </button>
      </div>
    );
  }

  // login
  return (
    <div>
      {header}
      <button className="back-btn" onClick={() => go('role')}>‹ {L(lang, 'Back', 'वापस')}</button>
      <div className="sec">{L(lang, 'Log in', 'लॉग इन')}</div>
      <div className="field">
        <label>{L(lang, 'Mobile number', 'मोबाइल नंबर')}</label>
        <input inputMode="numeric" value={phone} onChange={(e) => setPhone(e.target.value)} />
      </div>
      <div className="field">
        <label>PIN</label>
        <input
          type="password"
          inputMode="numeric"
          maxLength={6}
          value={pin}
          onChange={(e) => setPin(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleLogin()}
        />
      </div>
      <button className="btn" disabled={busy} onClick={() => handleLogin()}>
        {L(lang, 'Log in', 'लॉग इन')}
      </button>
      <button className="btn ghost" style={{ marginTop: 8 }} disabled={busy} onClick={() => handleLogin(true)}>
        {L(lang, 'Try the demo pharmacy', 'डेमो मेडिकल स्टोर देखें')}
      </button>
      <div className="meta" style={{ marginTop: 8 }}>
        {L(lang, 'Forgot PIN? Ask the StockSaathi team to reset it.', 'PIN भूल गए? स्टॉक साथी टीम से रीसेट करवाएँ।')}
      </div>
    </div>
  );
}
