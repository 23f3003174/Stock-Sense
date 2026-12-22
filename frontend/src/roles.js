// Who uses the app, and what each business sees.
//
// Current scope: small business owners (MSMEs). Each business type gets only its own
// tools: a pharmacy never sees mandi prices or a vegetable wastage log, a vegetable vendor
// never sees supplier return windows or barcodes. Customers and farmers are shown on the
// start screen so people know they are planned, but they are marked "coming soon".

export const ROLES = [
  {
    id: 'pharmacy',
    shopType: 'pharmacy',
    icon: '💊',
    en: 'Pharmacy / Chemist',
    hi: 'मेडिकल स्टोर / केमिस्ट',
    doEn: 'Stop losing money on expired medicines, return them on time, buy the right quantity',
    doHi: 'एक्सपायरी से नुकसान रोकें, समय पर वापसी करें, सही मात्रा में खरीदें',
  },
  {
    id: 'clinic',
    shopType: 'pharmacy',
    icon: '🩺',
    en: 'Doctor / Clinic with medicine stock',
    hi: 'डॉक्टर / क्लिनिक (दवा स्टॉक)',
    doEn: 'Track your dispensary stock and expiry, so medicines don’t go to waste',
    doHi: 'क्लिनिक की दवाओं का स्टॉक और एक्सपायरी संभालें',
  },
  {
    id: 'vet',
    shopType: 'vet',
    icon: '🐄',
    en: 'Vet medical store',
    hi: 'पशु चिकित्सा स्टोर',
    doEn: 'Expiry and returns for vet medicines, weather-based demand for animal medicines',
    doHi: 'पशु दवाओं की एक्सपायरी, वापसी और मौसम के अनुसार माँग',
  },
  {
    id: 'kirana',
    shopType: 'kirana',
    icon: '🛒',
    en: 'Kirana / General store',
    hi: 'किराना / जनरल स्टोर',
    doEn: 'Find dead stock, avoid running out of best sellers, check your profit on each item',
    doHi: 'रुका माल पहचानें, ज़्यादा बिकने वाला माल खत्म न हो, हर सामान का मुनाफ़ा देखें',
  },
  {
    id: 'vendor',
    shopType: 'vendor',
    icon: '🥬',
    en: 'Vegetable & fruit vendor',
    hi: 'सब्ज़ी और फल विक्रेता',
    doEn: 'Record daily spoilage, buy the right amount from the mandi, track what you pay',
    doHi: 'रोज़ की खराबी लिखें, मंडी से सही मात्रा खरीदें, खरीद भाव देखें',
  },
  {
    id: 'farmer',
    comingSoon: true,
    icon: '🌾',
    en: 'Farmer',
    hi: 'किसान',
    doEn: 'Coming soon: sell directly to vendors and shops near you, see daily prices',
    doHi: 'जल्द आ रहा है: सीधे विक्रेताओं और दुकानों को बेचें, रोज़ के भाव देखें',
  },
  {
    id: 'customer',
    comingSoon: true,
    icon: '🙋',
    en: 'Customer',
    hi: 'ग्राहक',
    doEn: 'Coming soon: compare prices at nearby shops and order from your regular shop',
    doHi: 'जल्द आ रहा है: आस-पास की दुकानों के भाव देखें, अपनी दुकान से ऑर्डर करें',
  },
];

// What the app does for each business, shown before sign-up.
export const BENEFITS = {
  pharmacy: [
    ['⏰', 'Expiry alerts 90/60/30 days ahead', '90/60/30 दिन पहले एक्सपायरी अलर्ट'],
    ['↩️', 'Return list for each supplier before the return window closes', 'वापसी समय खत्म होने से पहले सप्लायर-वार वापसी सूची'],
    ['📉', 'Business Health: where you lose money and how to fix it', 'बिज़नेस हेल्थ: कहाँ नुकसान हो रहा है और कैसे ठीक करें'],
    ['🛒', 'Buy suggestions from your sales, weather and season', 'बिक्री, मौसम और सीज़न से खरीद सुझाव'],
  ],
  vet: [
    ['⏰', 'Expiry alerts and supplier return lists', 'एक्सपायरी अलर्ट और वापसी सूची'],
    ['🌧️', 'Weather-based demand for animal medicines', 'मौसम के अनुसार पशु दवाओं की माँग'],
    ['📉', 'Business Health: where you lose money and how to fix it', 'बिज़नेस हेल्थ: कहाँ नुकसान हो रहा है और कैसे ठीक करें'],
    ['🛒', 'Buy suggestions from your own sales', 'आपकी बिक्री से खरीद सुझाव'],
  ],
  kirana: [
    ['📦', 'Dead stock: items not sold in 60+ days', 'रुका माल: 60+ दिन से नहीं बिका'],
    ['🚫', 'Items that ran out and customers you turned away', 'खत्म हुआ माल और लौटे ग्राहक'],
    ['📉', 'Business Health: profit, losses and what to fix first', 'बिज़नेस हेल्थ: मुनाफ़ा, नुकसान और पहले क्या ठीक करें'],
    ['🛒', 'Buy suggestions so you don’t over-buy', 'खरीद सुझाव ताकि ज़्यादा माल न खरीदें'],
  ],
  vendor: [
    ['🗑️', 'Record spoiled stock in 2 taps every evening', 'हर शाम 2 टैप में खराब माल लिखें'],
    ['📉', 'See how much spoilage costs you each week', 'हर हफ़्ते खराबी से कितना नुकसान हुआ'],
    ['🛒', 'How much to buy from the mandi tomorrow', 'कल मंडी से कितना खरीदें'],
    ['₹', 'See when your mandi prices rise, and weather tips', 'मंडी में आपका खरीद भाव कब बढ़ा, और मौसम सुझाव'],
  ],
};

// Screens each business type can open, in menu order.
const NAV = {
  pharmacy: ['home', 'health', 'voice', 'bill', 'barcode', 'stock', 'expiry', 'forecast', 'weather', 'settings'],
  vet: ['home', 'health', 'voice', 'bill', 'barcode', 'stock', 'expiry', 'forecast', 'weather', 'settings'],
  kirana: ['home', 'health', 'voice', 'bill', 'barcode', 'stock', 'wastage', 'expiry', 'forecast', 'prices', 'weather', 'settings'],
  vendor: ['home', 'health', 'voice', 'wastage', 'stock', 'forecast', 'prices', 'weather', 'settings'],
};

// Bottom tab bar (max 5) per business type.
const TABS = {
  pharmacy: ['home', 'stock', 'voice', 'expiry', 'health'],
  vet: ['home', 'stock', 'voice', 'expiry', 'health'],
  kirana: ['home', 'stock', 'voice', 'forecast', 'health'],
  vendor: ['home', 'wastage', 'voice', 'prices', 'health'],
};

export const SCREEN_LABELS = {
  home: ['🏠', 'Home', 'होम'],
  health: ['📉', 'Business Health', 'बिज़नेस हेल्थ'],
  voice: ['🎙️', 'Add / sell by voice', 'बोलकर जोड़ें/बेचें'],
  bill: ['📄', 'Scan purchase bill', 'खरीद बिल स्कैन'],
  barcode: ['▥', 'Barcode & quick sale', 'बारकोड और बिक्री'],
  stock: ['📦', 'Stock', 'स्टॉक'],
  wastage: ['🗑️', 'Wastage / spoilage', 'खराब माल'],
  expiry: ['⏰', 'Expiry & returns', 'एक्सपायरी और वापसी'],
  forecast: ['🛒', 'Buy suggestions', 'खरीद सुझाव'],
  prices: ['₹', 'Prices I pay', 'भाव (मेरी खरीद)'],
  weather: ['🌦️', 'Weather & demand', 'मौसम और माँग'],
  settings: ['⚙️', 'Settings & my data', 'सेटिंग्स और डेटा'],
};

export function navFor(shopType) {
  return NAV[shopType] || NAV.pharmacy;
}

export function tabsFor(shopType) {
  return TABS[shopType] || TABS.pharmacy;
}

export function label(lang, screen) {
  const l = SCREEN_LABELS[screen];
  return l ? (lang === 'hi' ? l[2] : l[1]) : screen;
}

// What an item is called in each business ("medicine" vs "item" vs "vegetable").
export function itemWord(shopType, lang) {
  if (shopType === 'pharmacy' || shopType === 'vet') return lang === 'hi' ? 'दवा' : 'medicine';
  if (shopType === 'vendor') return lang === 'hi' ? 'सब्ज़ी/फल' : 'vegetable/fruit';
  return lang === 'hi' ? 'सामान' : 'item';
}
