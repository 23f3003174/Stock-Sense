"""Product categories by what an item is used for, not by its dosage form.

Weather and seasonal demand depend on what a medicine treats: rain raises fever and
diarrhoea, cold weather raises coughs, poor air raises allergies. A dosage-form
category like "Tablets" lumps paracetamol together with antacids and antibiotics, so
a rain alert would boost all of them. The dosage form is already stored in `unit`
(strip, bottle, tube, sachet, vial...).
"""

from __future__ import annotations

import json
import re
import sqlite3

GENERAL = "General"

# Categories offered per shop type (shown in the app's category pickers).
CATEGORIES_BY_SHOP_TYPE: dict[str, list[str]] = {
    "pharmacy": [
        "Fever & Pain",
        "Cough & Cold",
        "Allergy",
        "Antibiotics",
        "Stomach & Digestion",
        "ORS & Electrolytes",
        "Antifungal & Skin",
        "Mosquito Repellents",
        "Muscle & Joint Pain",
        "Vitamins & Supplements",
        "Diabetes & BP",
        GENERAL,
    ],
    "vet": [
        "Vet Medicines",
        "Vet Supplements",
        "ORS & Electrolytes",
        GENERAL,
    ],
    "kirana": [
        "Grains",
        "Pulses",
        "Edible Oil",
        "Dairy",
        "Snacks & Packaged Food",
        "Beverages",
        "Household",
        GENERAL,
    ],
    "vendor": [
        "Leafy Vegetables",
        "Vegetables",
        "Fruits",
        GENERAL,
    ],
}

# Keyword rules, checked in order; the first match wins. Matching is on whole words
# of the lower-cased product name, so "ors" does not match "doors".
_KEYWORD_RULES: list[tuple[str, list[str]]] = [
    # Checked first so "cold drink" is not read as a cough & cold medicine.
    ("Beverages", ["cold drink", "soft drink"]),
    ("Vet Medicines", ["vet", "veterinary", "ivermectin", "albendazole bolus", "fenbendazole", "cattle", "livestock", "poultry"]),
    ("ORS & Electrolytes", ["ors", "electral", "electrolyte", "electrolytes", "glucon d", "glucon-d", "enerzal", "oral rehydration"]),
    ("Mosquito Repellents", ["repellent", "mosquito", "odomos", "good knight", "goodknight", "all out", "mortein"]),
    ("Cough & Cold", ["cough", "cold", "benadryl", "ascoril", "grilinctus", "honitus", "sinarest", "vicks", "chericof", "corex", "alex", "nasivion", "otrivin"]),
    ("Allergy", ["cetirizine", "levocetirizine", "allegra", "fexofenadine", "montair", "montelukast", "avil", "okacet", "anti allergic", "antihistamine"]),
    ("Antibiotics", ["azithral", "azithromycin", "azee", "amoxicillin", "amoxycillin", "augmentin", "mox", "ciprofloxacin", "cipro", "ofloxacin", "doxycycline", "cefixime", "taxim"]),
    ("Fever & Pain", ["paracetamol", "dolo", "crocin", "calpol", "pacimol", "ibuprofen", "brufen", "combiflam", "nimesulide", "aspirin", "saridon", "disprin"]),
    ("Stomach & Digestion", ["pan", "pantoprazole", "omeprazole", "rabeprazole", "rantac", "ranitidine", "digene", "gelusil", "eno", "meftal", "cyclopam", "loperamide", "eldoper", "antacid", "isabgol"]),
    ("Antifungal & Skin", ["clotrimazole", "candid", "fungal", "antifungal", "itraconazole", "terbinafine", "ring guard", "luliconazole", "fluconazole"]),
    ("Muscle & Joint Pain", ["volini", "moov", "iodex", "diclofenac gel", "relispray", "pain relief gel", "zandu balm"]),
    ("Vitamins & Supplements", ["zincovit", "becosules", "vitamin", "multivitamin", "calcium", "shelcal", "supradyn", "revital", "limcee", "neurobion"]),
    ("Diabetes & BP", ["metformin", "glycomet", "glimepiride", "amlodipine", "telmisartan", "losartan", "insulin"]),
    ("Grains", ["atta", "rice", "wheat", "maida", "suji", "rava", "poha", "besan", "bajra", "jowar"]),
    ("Pulses", ["dal", "daal", "moong", "masoor", "chana", "rajma", "urad", "toor", "arhar"]),
    ("Edible Oil", ["oil", "ghee", "vanaspati"]),
    ("Dairy", ["milk", "curd", "dahi", "paneer", "butter", "cheese"]),
    ("Beverages", ["tea", "chai", "coffee", "juice", "cold drink", "soda"]),
    ("Leafy Vegetables", ["palak", "spinach", "methi", "dhaniya", "coriander", "sarson", "lettuce", "saag", "bathua", "pudina", "mint", "hara dhaniya"]),
    ("Fruits", ["banana", "apple", "mango", "orange", "papaya", "grapes", "guava", "kela", "seb", "aam", "santra", "papita", "angoor", "amrood", "anar", "pomegranate", "tarbooz", "watermelon", "kharbooja", "chiku"]),
    ("Vegetables", ["onion", "potato", "tomato", "cauliflower", "cabbage", "brinjal", "chilli", "bhindi", "carrot", "tamatar", "pyaz", "pyaaz", "aloo", "aaloo", "gobhi", "gobi", "baingan", "mirch", "gajar", "lauki", "tinda", "karela", "kheera", "cucumber", "shimla mirch", "capsicum", "adrak", "ginger", "lahsun", "garlic", "nimbu", "lemon", "matar", "peas", "mooli", "radish", "kaddu", "pumpkin", "turai", "arbi", "shakarkandi", "beans"]),
]

# Old dosage-form categories used before this change, and their fallback when the
# product name matches no keyword.
LEGACY_FORM_CATEGORIES: dict[str, str] = {
    "Tablets": GENERAL,
    "Capsules": GENERAL,
    "Syrups": GENERAL,
    "Injections": GENERAL,
    "Topicals": GENERAL,
    "Electrolytes": "ORS & Electrolytes",
    "Repellents": "Mosquito Repellents",
    "Vet": "Vet Medicines",
}

# Default weather rules, keyed to the use-based categories above.
DEFAULT_WEATHER_RULES: list[tuple[str, str, float, list[str], str]] = [
    (
        "pharmacy", "rain_or_humidity", 80.0,
        ["Fever & Pain", "ORS & Electrolytes", "Mosquito Repellents", "Antifungal & Skin"],
        "Heavy rain / high humidity expected: fever, diarrhoea, fungal infections and mosquito-borne illness usually rise. Stock more paracetamol, ORS, antifungals and repellents.",
    ),
    (
        "pharmacy", "temp_drop", 5.0,
        ["Cough & Cold", "Fever & Pain"],
        "Temperature drop of 5°C or more expected: coughs, colds and fever usually rise.",
    ),
    (
        "pharmacy", "heatwave", 40.0,
        ["ORS & Electrolytes"],
        "Heatwave (over 40°C) expected: stock extra ORS, electrolytes and glucose.",
    ),
    (
        "pharmacy", "poor_aqi", 200.0,
        ["Allergy", "Cough & Cold"],
        "Poor air quality expected: antihistamines, cough and cold medicines and masks see higher demand.",
    ),
    (
        "vet", "rain_or_humidity", 80.0,
        ["Vet Medicines", "Vet Supplements"],
        "Monsoon humidity alert: stock monsoon livestock medicines and supplements.",
    ),
    (
        "vet", "heatwave", 40.0,
        ["Vet Supplements", "ORS & Electrolytes"],
        "Heatwave expected: heat-stress supplements and electrolytes for livestock see higher demand.",
    ),
    (
        "kirana", "rain_or_humidity", 80.0,
        ["Grains", "Pulses"],
        "High humidity expected: keep grains and pulses sealed and dry.",
    ),
    (
        "vendor", "rain_or_humidity", 80.0,
        ["Leafy Vegetables"],
        "Rain / high humidity expected: leafy vegetables spoil faster and footfall drops. Buy less.",
    ),
]


def _compile(words: list[str]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alternatives})(?![a-z0-9])")


_COMPILED_RULES = [(cat, _compile(words)) for cat, words in _KEYWORD_RULES]


def classify_product(name: str) -> str:
    """Guess a use-based category from a product name; GENERAL when nothing matches."""
    text = name.lower()
    for category, pattern in _COMPILED_RULES:
        if pattern.search(text):
            return category
    return GENERAL


def resolve_category(name: str, given: str | None) -> str:
    """Category to store for a product: keep a real use-based choice, otherwise classify.

    Blank, GENERAL and old dosage-form values ("Tablets", "Syrups"...) are replaced by
    the name-based guess, falling back to the legacy mapping for that form.
    """
    value = (given or "").strip()
    if value and value != GENERAL and value not in LEGACY_FORM_CATEGORIES:
        return value
    guessed = classify_product(name)
    if guessed != GENERAL:
        return guessed
    return LEGACY_FORM_CATEGORIES.get(value, GENERAL)


_DEFAULT_SHELF_LIFE_DAYS = {
    "Leafy Vegetables": 2,
    "Vegetables": 5,
    "Fruits": 5,
    "Dairy": 3,
    "Grains": 180,
    "Pulses": 180,
    "Edible Oil": 270,
    "Snacks & Packaged Food": 120,
    "Beverages": 180,
}


def default_shelf_life_days(category: str) -> int:
    """Typical shelf life for goods without a printed expiry (fresh produce, loose staples)."""
    return _DEFAULT_SHELF_LIFE_DAYS.get(category, 30)


def insert_default_weather_rules(conn: sqlite3.Connection) -> None:
    conn.executemany(
        "INSERT INTO weather_rules (shop_type, condition, threshold, product_categories, message) VALUES (?, ?, ?, ?, ?)",
        [(st, cond, th, json.dumps(cats), msg) for st, cond, th, cats, msg in DEFAULT_WEATHER_RULES],
    )


def migrate_to_use_based_categories(conn: sqlite3.Connection) -> dict[str, int]:
    """One-time upgrade of an existing database. Safe to run on every start-up.

    - Re-categorises products still on old dosage-form categories.
    - Replaces weather rules that still reference old categories.
    """
    legacy = list(LEGACY_FORM_CATEGORIES)
    placeholders = ",".join("?" * len(legacy))
    rows = conn.execute(
        f"SELECT id, name, category FROM products WHERE category IN ({placeholders})", legacy
    ).fetchall()
    for r in rows:
        conn.execute(
            "UPDATE products SET category = ? WHERE id = ?",
            (resolve_category(r["name"], r["category"]), r["id"]),
        )

    rules_replaced = 0
    existing_rules = conn.execute("SELECT product_categories FROM weather_rules").fetchall()
    uses_legacy = any(
        cat in LEGACY_FORM_CATEGORIES for r in existing_rules for cat in json.loads(r["product_categories"])
    )
    if uses_legacy:
        conn.execute("DELETE FROM weather_rules")
        insert_default_weather_rules(conn)
        rules_replaced = len(DEFAULT_WEATHER_RULES)

    return {"products_recategorised": len(rows), "weather_rules_replaced": rules_replaced}
