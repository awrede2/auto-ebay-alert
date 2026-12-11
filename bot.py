import os
import re
import json
import logging
import requests
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
log = logging.getLogger(__name__)

# ── Environment variables ─────────────────────────────────────────────────────
EBAY_CLIENT_ID     = os.environ["EBAY_CLIENT_ID"]
EBAY_CLIENT_SECRET = os.environ["EBAY_CLIENT_SECRET"]
RESEND_API_KEY     = os.environ["SENDGRID_API_KEY"]
ALERT_FROM_EMAIL   = os.environ["ALERT_FROM_EMAIL"]
ALERT_TO_EMAIL     = os.environ["ALERT_TO_EMAIL"]
RUN_MODE           = os.environ.get("RUN_MODE", "specific")
BOT_VERSION        = "2026-11-06-k"  # shown in the log so you can confirm what's deployed

# ── Global settings ───────────────────────────────────────────────────────────
DISCOUNT_THRESHOLD = 0.35
MIN_SOLD_SAMPLES   = 3
TRIM_PCT           = 0.10
COOLDOWN_HOURS     = 1500
MAX_VERIFY_PER_RUN = 15   # cap on item-specifics lookups per run (1 API call each)
SEEN_FILE_SPECIFIC = "seen_listings.json"
SEEN_FILE_BROAD    = "seen_broad.json"

# ── Known brands/sets by sport ────────────────────────────────────────────────
SPORT_BRANDS = {
    "Basketball": [
        "Topps Chrome", "Bowman Chrome", "Panini Prizm", "Panini Select",
        "Panini Mosaic", "Panini Hoops", "Panini Contenders", "Panini Optic",
        "Panini National Treasures", "Panini Immaculate", "Panini",
        "Fleer Ultra", "Fleer", "Topps", "Upper Deck", "Bowman",
        "SkyBox", "Stadium Club", "Hoops",
    ],
    "Baseball": [
        "Topps Chrome", "Bowman Chrome", "Topps Heritage", "Topps Finest",
        "Topps Allen Ginter", "Topps Gypsy Queen", "Topps Stadium Club",
        "Topps", "Bowman", "Fleer", "Donruss", "Upper Deck", "Score",
    ],
    "Football": [
        "Panini Prizm", "Panini Select", "Panini Mosaic", "Panini Contenders",
        "Panini Optic", "Panini National Treasures", "Panini Immaculate",
        "Panini", "Topps Chrome", "Topps", "Bowman", "Upper Deck",
        "Fleer", "Donruss", "Score",
    ],
    "Pokemon": [
        "Base Set Unlimited", "Shadowless Base Set", "Base Set 2",
        "Base Set", "Jungle", "Fossil", "Team Rocket", "Gym Heroes",
        "Gym Challenge", "Neo Genesis", "Neo Discovery", "Neo Revelation",
        "Neo Destiny", "Legendary Collection", "Expedition", "Aquapolis",
        "Skyridge", "Hidden Fates", "Shining Fates", "Champion's Path",
        "Evolving Skies", "Brilliant Stars", "Silver Tempest", "Crown Zenith",
    ],
}

# ── Shared exclude keywords ───────────────────────────────────────────────────
POKEMON_EXCLUDES = [
    "replica", "fake", "reproduction", "topps", "Beckett", "burger king",
    "2000", "Portuguese", "Spanish", "French", "German", "Italian",
    "Japanese", "Korean", "Chinese", "Foreign", "Reprint", "Boxing",
    "lot", "bundle", "collection", "x2", "x3", "set of", "Base 2",
    "AGS", "Erika's", "/130",
    "sticker", "flipz", "artbox",
]
W551_EXCLUDES  = ["Boxing", "Movie", "Reprint", "lot", "bundle"]
SPORTS_EXCLUDES = [
    "replica", "fake", "reproduction", "lot", "bundle", "collection",
    "x2", "x3", "set of", "reprint", "damaged", "restored", "trimmed",
]
LOT_KEYWORDS = [
    "lot", "bundle", "collection", "x2", "x3", "set of",
    "reprint", "damaged", "restored", "trimmed",
]

# ── Layer 1 specific alerts ───────────────────────────────────────────────────
SPECIFIC_ALERTS = [
    {"keywords": "1999 Charizard 4 PSA 9",   "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 1500, "max_price": 2500, "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 1500, "max_price": 2990, "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Charizard 4 PSA 8",   "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 600,  "max_price": 1100, "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 600,  "max_price": 1250, "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Charizard 4 PSA 7.5", "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 500,  "max_price": 800,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 500,  "max_price": 1000, "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Charizard 4 PSA 7",   "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 500,  "max_price": 600,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 500,  "max_price": 698,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Blastoise 2 PSA 7",   "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 100,  "max_price": 165,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 100,  "max_price": 210,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Blastoise 2 PSA 8",   "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 100,  "max_price": 300,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 100,  "max_price": 400,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Blastoise 2 PSA 9",   "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 300,  "max_price": 850,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 300,  "max_price": 990,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Venusaur 15 PSA 7",    "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 75,   "max_price": 150,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 75,   "max_price": 200,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Venusaur 15 PSA 8",    "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 100,  "max_price": 248,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 100,  "max_price": 300,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1999 Venusaur 15 PSA 9",    "condition": "any", "exclude_keywords": POKEMON_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 350,  "max_price": 500,  "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 350,  "max_price": 600,  "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1986 Michael Jordan Fleer 57 PSA 3", "condition": "any", "exclude_keywords": SPORTS_EXCLUDES,
     "tiers": [{"label": "Steal",         "min_price": 3000, "max_price": 4000, "buying_options": ["BUY_IT_NOW"]},
               {"label": "Worth an offer","min_price": 3000, "max_price": 4400, "buying_options": ["BEST_OFFER"]}]},
    {"keywords": "1921 w551 PSA 8",   "condition": "any", "exclude_keywords": W551_EXCLUDES,
     "tiers": [{"label": "w551 Match", "min_price": 0, "max_price": 999999, "buying_options": ["BUY_IT_NOW","BEST_OFFER"]}]},
    {"keywords": "1921 w551 PSA 9",   "condition": "any", "exclude_keywords": W551_EXCLUDES,
     "tiers": [{"label": "w551 Match", "min_price": 0, "max_price": 999999, "buying_options": ["BUY_IT_NOW","BEST_OFFER"]}]},
    {"keywords": "1921 w551 uncut",   "condition": "any", "exclude_keywords": W551_EXCLUDES,
     "tiers": [{"label": "w551 Match", "min_price": 0, "max_price": 89999,  "buying_options": ["BUY_IT_NOW","BEST_OFFER"]}]},
]

# Require the card's name in the title. eBay's keyword search also matches item
# specifics, so a "Charizard" search returns Charmander, Ditto, etc. Without
# this, a Charmander at the right price would fire a "Charizard" alert.
# Listings that omit the name entirely will be skipped (counted as wrong_card).
_NAME_RULES = {
    "Charizard": ["Charizard"],
    "Blastoise": ["Blastoise"],
    "Venusaur":  ["Venusaur"],
    "Michael Jordan": ["Jordan"],
}
# The name alone still lets other sets through (Blaine's Charizard, M Charizard
# EX, ...). For the 1999 Base Set cards the title must also carry a set marker:
# "Base Set", PSA's label wording "Pokemon Game", the card number (4/102 ...),
# or the year 1999 (Base Set's year; the look-alike Charizards are 2000+).
_SET_MARKERS = {
    "Charizard": ["base set", "pokemon game", "4/102", "1999"],
    "Blastoise": ["base set", "pokemon game", "2/102", "1999"],
    "Venusaur":  ["base set", "pokemon game", "15/102", "1999"],
}
for _alert in SPECIFIC_ALERTS:
    for _needle, _required in _NAME_RULES.items():
        if _needle in _alert["keywords"]:
            _alert.setdefault("must_contain", _required)
    for _needle, _markers in _SET_MARKERS.items():
        if _needle in _alert["keywords"]:
            _alert.setdefault("must_contain_any", _markers)

# ── Layer 2 player searches ───────────────────────────────────────────────────
PLAYER_SEARCHES = [
    # Basketball
    {"player": "Michael Jordan",          "sport": "Basketball", "max_price": 1000, "min_grade": 7},
    {"player": "Kobe Bryant",             "sport": "Basketball", "max_price": 1000, "min_grade": 7},
    {"player": "LeBron James",            "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Magic Johnson",           "sport": "Basketball", "max_price": 1000, "min_grade": 7},
    {"player": "Larry Bird",              "sport": "Basketball", "max_price": 1000, "min_grade": 7},
    {"player": "Shaquille O'Neal",        "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Charles Barkley",         "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Hakeem Olajuwon",         "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Kevin Durant",            "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Stephen Curry",           "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Giannis Antetokounmpo",   "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Luka Doncic",             "sport": "Basketball", "max_price": 1000, "min_grade": 8},
    {"player": "Shai Gilgeous-Alexander", "sport": "Basketball", "max_price": 1000, "min_grade": 9},
    {"player": "Nikola Jokic",            "sport": "Basketball", "max_price": 1000, "min_grade": 9},
    {"player": "Victor Wembanyama",       "sport": "Basketball", "max_price": 1000, "min_grade": 9},
    # Baseball
    {"player": "Mickey Mantle",           "sport": "Baseball",   "max_price": 1000, "min_grade": 1},
    {"player": "Babe Ruth",               "sport": "Baseball",   "max_price": 1000, "min_grade": 1},
    {"player": "Hank Aaron",              "sport": "Baseball",   "max_price": 1000, "min_grade": 1},
    {"player": "Willie Mays",             "sport": "Baseball",   "max_price": 1000, "min_grade": 1},
    {"player": "Roberto Clemente",        "sport": "Baseball",   "max_price": 1000, "min_grade": 1},
    {"player": "Cal Ripken Jr",           "sport": "Baseball",   "max_price": 1000, "min_grade": 8},
    {"player": "Ken Griffey Jr",          "sport": "Baseball",   "max_price": 1000, "min_grade": 8},
    {"player": "Derek Jeter",             "sport": "Baseball",   "max_price": 1000, "min_grade": 8},
    {"player": "Mike Trout",              "sport": "Baseball",   "max_price": 1000, "min_grade": 9},
    {"player": "Ronald Acuna",            "sport": "Baseball",   "max_price": 1000, "min_grade": 9},
    {"player": "Shohei Ohtani",           "sport": "Baseball",   "max_price": 1000, "min_grade": 9},
    {"player": "Juan Soto",               "sport": "Baseball",   "max_price": 1000, "min_grade": 9},
    # Football
    {"player": "Patrick Mahomes",         "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Joe Burrow",              "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Justin Herbert",          "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Lamar Jackson",           "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Josh Allen",              "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Justin Jefferson",        "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Jayden Daniels",          "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Drake Maye",              "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Tom Brady",               "sport": "Football",   "max_price": 1000, "min_grade": 8},
    {"player": "Bo Nix",                  "sport": "Football",   "max_price": 1000, "min_grade": 9},
    {"player": "Caleb Williams",          "sport": "Football",   "max_price": 1000, "min_grade": 9},
    # Pokemon
    {"player": "Charizard",               "sport": "Pokemon",    "max_price": 500,  "min_grade": 7},
    {"player": "Blastoise",               "sport": "Pokemon",    "max_price": 500,  "min_grade": 7},
    {"player": "Venusaur",                "sport": "Pokemon",    "max_price": 500,  "min_grade": 7},
    {"player": "Pikachu",                 "sport": "Pokemon",    "max_price": 300,  "min_grade": 8},
    {"player": "Mewtwo",                  "sport": "Pokemon",    "max_price": 500,  "min_grade": 7},
    {"player": "Gengar",                  "sport": "Pokemon",    "max_price": 300,  "min_grade": 8},
    {"player": "Lugia",                   "sport": "Pokemon",    "max_price": 500,  "min_grade": 8},
    {"player": "Ho-Oh",                   "sport": "Pokemon",    "max_price": 500,  "min_grade": 8},
    {"player": "Rayquaza",                "sport": "Pokemon",    "max_price": 300,  "min_grade": 8},
    {"player": "Umbreon",                 "sport": "Pokemon",    "max_price": 300,  "min_grade": 8},
    {"player": "Espeon",                  "sport": "Pokemon",    "max_price": 300,  "min_grade": 8},
]

# ── eBay OAuth ────────────────────────────────────────────────────────────────
def get_ebay_token():
    resp = requests.post(
        "https://api.ebay.com/identity/v1/oauth2/token",
        auth=(EBAY_CLIENT_ID, EBAY_CLIENT_SECRET),
        data={"grant_type": "client_credentials",
              "scope": "https://api.ebay.com/oauth/api_scope"},
    )
    resp.raise_for_status()
    return resp.json()["access_token"]

# ── Seen / cooldown ───────────────────────────────────────────────────────────
def load_seen(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_seen(seen, path):
    with open(path, "w") as f:
        json.dump(seen, f, indent=2)

def is_on_cooldown(seen, item_id):
    if item_id not in seen:
        return False
    alerted_at = datetime.fromisoformat(seen[item_id])
    if alerted_at.tzinfo is None:
        alerted_at = alerted_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) < alerted_at + timedelta(hours=COOLDOWN_HOURS)

def mark_seen(seen, item_id):
    seen[item_id] = datetime.now(timezone.utc).isoformat()

# ── Grade extraction ──────────────────────────────────────────────────────────
PSA_GRADE_PATTERN = re.compile(r'\bPSA\s*(10|[1-9](?:\.5)?)\b', re.IGNORECASE)

def extract_grade_from_keywords(keywords):
    m = PSA_GRADE_PATTERN.search(keywords)
    return m.group(1).strip() if m else None

def extract_grade_from_title(title):
    matches = PSA_GRADE_PATTERN.findall(title)
    if len(matches) == 1:
        return matches[0].strip()
    return None  # none or multiple grades — skip

def grade_matches_title(title, required_grade):
    if required_grade is None:
        return True
    title_lower = title.lower()
    required_lower = required_grade.lower()
    if f"psa {required_lower}" not in title_lower and f"psa{required_lower}" not in title_lower:
        return False
    all_grades = PSA_GRADE_PATTERN.findall(title)
    for g in all_grades:
        if g.strip().lower() != required_lower:
            return False
    return True

# ── Set extractor ─────────────────────────────────────────────────────────────
YEAR_PATTERN = re.compile(r'\b(19\d{2}|20\d{2})\b')

def extract_set(title, sport):
    """Extract set identifier from listing title."""
    title_lower = title.lower()
    brands = SPORT_BRANDS.get(sport, [])

    if sport == "Pokemon":
        for brand in sorted(brands, key=len, reverse=True):
            if brand.lower() in title_lower:
                return brand
        return None
    else:
        year_match = YEAR_PATTERN.search(title)
        year = year_match.group(1) if year_match else None
        matched_brand = None
        for brand in sorted(brands, key=len, reverse=True):
            if brand.lower() in title_lower:
                matched_brand = brand
                break
        if year and matched_brand:
            return f"{year} {matched_brand}"
        elif matched_brand:
            return matched_brand
        elif year:
            return year
        return None

# ── Filters ───────────────────────────────────────────────────────────────────
import unicodedata
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u2060\u00ad\ufeff"), None)

def normalize_title(title):
    """Strip zero-width/soft-hyphen characters and fold compatibility forms."""
    return unicodedata.normalize("NFKC", title).translate(_INVISIBLE)

def excluded_by(title, exclude_keywords):
    """
    Return the first exclude keyword found in the title, else None.
    Matches from the START of a word, so "lot" catches "lot"/"lots" but not
    "slot"/"pilot", and "AGS" catches "AGS 10" but not "bags"/"tags".
    """
    title_lower = normalize_title(title).lower()
    for kw in (exclude_keywords or []):
        if re.search(r"\b" + re.escape(kw.lower()), title_lower):
            return kw
    return None

def missing_required(title, required):
    """Return the first required word missing from the title, else None."""
    t = normalize_title(title).lower()
    for word in (required or []):
        if not re.search(r"\b" + re.escape(word.lower()), t):
            return word
    return None

def has_any_marker(title, markers):
    """True if no markers are required, or at least one appears in the title."""
    if not markers:
        return True
    t = normalize_title(title).lower()
    return any(re.search(r"\b" + re.escape(m.lower()), t) for m in markers)

def title_passes(title, exclude_keywords):
    return excluded_by(title, exclude_keywords) is None

# ── Seller trust settings ─────────────────────────────────────────────────────
# Hard floors: below these the listing is dropped (cards under HIGH_VALUE_PRICE)
HARD_MIN_FEEDBACK_PCT   = 90
HARD_MIN_FEEDBACK_COUNT = 5
# Soft thresholds: below these (but above the hard floors) you still get the
# alert, with a warning line in the email
SOFT_MIN_FEEDBACK_PCT   = 95
SOFT_MIN_FEEDBACK_COUNT = 15
# Cards at or above this price keep strict rules: no soft zone, no missing data
HIGH_VALUE_PRICE        = 1000
# Sellers eBay marks as Top Rated skip the feedback checks entirely
TRUST_TOP_RATED         = True

def seller_check(item):
    """
    Returns (passes, note).
      passes=False -> drop the listing
      note         -> warning text to put in the alert (or None)
    """
    seller = item.get("seller", {})
    pct_raw = seller.get("feedbackPercentage")
    count_raw = seller.get("feedbackScore", 0)
    try:
        price = float(item.get("price", {}).get("value", 0))
    except (TypeError, ValueError):
        price = 0.0

    if TRUST_TOP_RATED and item.get("topRatedBuyingExperience") is True:
        return True, None

    try:
        count = int(count_raw)
    except (TypeError, ValueError):
        count = 0

    high_value = price >= HIGH_VALUE_PRICE

    # Missing feedback percentage
    if pct_raw is None:
        if high_value:
            return False, None
        return True, "⚠ eBay returned no feedback % for this seller"

    try:
        pct = float(pct_raw)
    except ValueError:
        return False, None

    # Expensive cards: strict, no soft zone
    if high_value:
        if pct >= SOFT_MIN_FEEDBACK_PCT and count >= SOFT_MIN_FEEDBACK_COUNT:
            return True, None
        return False, None

    # Everything else: hard floors, then soft warnings
    if pct < HARD_MIN_FEEDBACK_PCT or count < HARD_MIN_FEEDBACK_COUNT:
        return False, None

    warnings = []
    if pct < SOFT_MIN_FEEDBACK_PCT:
        warnings.append(f"feedback {pct:.1f}%")
    if count < SOFT_MIN_FEEDBACK_COUNT:
        warnings.append(f"only {count} feedback")
    if warnings:
        return True, "⚠ Lower-trust seller: " + ", ".join(warnings)
    return True, None

# eBay's API labels Buy It Now listings "FIXED_PRICE". The configs use the
# friendlier name BUY_IT_NOW, so translate before comparing.
BUYING_OPTION_ALIASES = {"BUY_IT_NOW": "FIXED_PRICE"}

def match_tier(item, tiers):
    price = float(item.get("price", {}).get("value", 9999999))
    buying_options = set(item.get("buyingOptions", []))
    for tier in tiers:
        if price < float(tier.get("min_price", 0)):
            continue
        if price > float(tier["max_price"]):
            continue
        wanted = {BUYING_OPTION_ALIASES.get(o, o)
                  for o in tier.get("buying_options", ["BUY_IT_NOW"])}
        if wanted & buying_options:
            return tier
    return None

# ── eBay search ───────────────────────────────────────────────────────────────
CONDITION_MAP = {
    "new": "NEW", "like_new": "LIKE_NEW",
    "used": "USED_EXCELLENT,USED_GOOD,USED_ACCEPTABLE", "any": None,
}

def search_active(token, keywords, max_price, condition="any"):
    cond = CONDITION_MAP.get(condition)
    filters = [f"buyingOptions:{{FIXED_PRICE|BEST_OFFER}}",
               f"price:[..{max_price}]", "priceCurrency:USD"]
    if cond:
        filters.append(f"conditions:{{{cond}}}")
    for attempt in range(3):
        try:
            resp = requests.get(
                "https://api.ebay.com/buy/browse/v1/item_summary/search",
                params={"q": keywords, "filter": ",".join(filters),
                        "sort": "newlyListed", "limit": "50"},
                headers={"Authorization": f"Bearer {token}",
                         "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"},
                timeout=15,
            )
            if resp.status_code == 429:
                wait = 10 * (attempt + 1)
                log.warning("  Rate limited, waiting %ds before retry %d...", wait, attempt + 1)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json().get("itemSummaries", [])
        except Exception:
            if attempt == 2:
                raise
            time.sleep(10)
    return []

# ── Market price from sold listings ───────────────────────────────────────────
# ── PriceCharting market price ────────────────────────────────────────────────
# Grade field mapping: PriceCharting returns prices in cents under these keys
PC_GRADE_FIELDS = {
    "1":  "grade-1-price",
    "2":  "grade-2-price",
    "3":  "grade-3-price",
    "4":  "grade-4-price",
    "5":  "grade-5-price",
    "6":  "grade-6-price",
    "7":  "grade-7-price",
    "8":  "grade-8-price",
    "9":  "grade-9-price",
    "9.5":"grade-9-5-price",
    "10": "grade-10-price",
}

PC_ID_CACHE_FILE = "pc_id_cache.json"

def load_pc_cache():
    try:
        with open(PC_ID_CACHE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_pc_cache(cache):
    with open(PC_ID_CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)

PC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.pricecharting.com/",
}

def search_pricecharting_id(player, card_set, pc_cache):
    """Search PriceCharting for a card and return its product ID. Uses cache."""
    cache_key = f"{player}|{card_set or 'any'}"
    if cache_key in pc_cache:
        return pc_cache[cache_key]

    query = f"{player} {card_set}" if card_set else player
    try:
        resp = requests.get(
            "https://www.pricecharting.com/api/products",
            params={"q": query, "format": "json"},
            headers=PC_HEADERS,
            timeout=15,
        )
        if resp.status_code != 200:
            log.warning("    PriceCharting search failed: %d", resp.status_code)
            return None

        products = resp.json().get("products", [])
        if not products:
            log.info("    No PriceCharting results for '%s'", query)
            return None

        # Pick the best match — product whose name contains the player name
        player_lower = player.lower().split()[0]
        for product in products[:5]:
            name = str(product.get("product-name", "")).lower()
            if player_lower in name:
                pc_id = product.get("id")
                if pc_id:
                    log.info("    PriceCharting match: '%s' (id: %s)", product.get("product-name"), pc_id)
                    pc_cache[cache_key] = pc_id
                    save_pc_cache(pc_cache)
                    return pc_id

        log.info("    No PriceCharting match for '%s'", query)
        return None

    except Exception as e:
        log.warning("    PriceCharting search error: %s", e)
        return None

def get_market_price(token, player, grade, card_set, max_price, pc_cache):
    """
    Get market price from PriceCharting for a specific player + grade + set.
    Falls back to None if not found.
    """
    pc_id = search_pricecharting_id(player, card_set, pc_cache)
    if not pc_id:
        return None

    try:
        resp = requests.get(
            "https://www.pricecharting.com/api/product",
            params={"id": pc_id},
            headers=PC_HEADERS,
            timeout=15,
        )
        if resp.status_code != 200:
            log.warning("    PriceCharting product fetch failed: %d", resp.status_code)
            return None

        data = resp.json()

        # Get grade-specific price field
        grade_str = str(grade).replace(".0", "")
        field = PC_GRADE_FIELDS.get(grade_str)
        if not field:
            log.warning("    No PriceCharting field for grade %s", grade_str)
            return None

        price_cents = data.get(field)
        if price_cents is None or price_cents == 0:
            log.info("    No PriceCharting price for grade %s", grade_str)
            return None

        market_price = price_cents / 100.0
        log.info("    PriceCharting market price: $%.2f (PSA %s)", market_price, grade_str)
        return market_price

    except Exception as e:
        log.warning("    PriceCharting product error: %s", e)
        return None

# ── Email ─────────────────────────────────────────────────────────────────────
def send_alert(subject, body):
    resp = requests.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {RESEND_API_KEY}",
                 "Content-Type": "application/json"},
        json={"from": ALERT_FROM_EMAIL, "to": [ALERT_TO_EMAIL],
              "subject": subject, "text": body},
        timeout=15,
    )
    if resp.status_code == 200:
        log.info("Email sent: %s", subject)
    else:
        log.error("Email failed: %s %s", resp.status_code, resp.text)

def listing_age_text(item):
    """How old the listing was when we found it, from eBay's creation date (or None)."""
    raw = item.get("itemCreationDate") or item.get("itemOriginDate")
    if not raw:
        return None
    try:
        created = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    mins = max(0.0, (datetime.now(timezone.utc) - created).total_seconds() / 60)
    if mins < 90:
        return f"{mins:.0f} min ago"
    if mins < 60 * 48:
        return f"{mins / 60:.1f} hours ago"
    return f"{mins / 1440:.1f} days ago"

def verify_base_set(token, item_id, set_markers):
    """
    For listings whose TITLE names the card but not the set, check the seller's
    item specifics (eBay's separate "Set" / "Card Number" fields).
    Returns (verified, summary). Verified only if the Set starts with "Base Set"
    (but not "Base Set 2"), or, with no Set field, the Card Number matches.
    """
    try:
        resp = requests.get(
            "https://api.ebay.com/buy/browse/v1/item/" + urllib.parse.quote(item_id, safe=""),
            headers={"Authorization": f"Bearer {token}",
                     "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"},
            timeout=15,
        )
        if resp.status_code != 200:
            return False, f"specifics unavailable, HTTP {resp.status_code}"
        aspects = resp.json().get("localizedAspects") or []
    except Exception as e:
        return False, f"specifics unavailable, {type(e).__name__}"

    pairs = [(str(a.get("name", "")), str(a.get("value", ""))) for a in aspects]
    shown = ("set", "card number", "card name", "year manufactured")
    summary = "; ".join(f"{n}={v}" for n, v in pairs if n.lower() in shown) or "no set info"

    for n, v in pairs:
        if n.lower() == "set":
            sv = v.lower().strip()
            ok = sv.startswith("base set") and not sv.startswith("base set 2")
            return ok, summary

    number_markers = [m for m in (set_markers or []) if "/" in m]
    for n, v in pairs:
        if n.lower() == "card number" and any(m in v.lower() for m in number_markers):
            return True, summary
    return False, summary

def build_specific_alert(item, tier, alert_cfg, seller_note=None, listing_note=None):
    title  = item.get("title", "Unknown")
    price  = item.get("price", {}).get("value", "?")
    url    = item.get("itemWebUrl", "")
    opts   = ", ".join(item.get("buyingOptions", []))
    seller = item.get("seller", {})
    age = listing_age_text(item)
    prefix = "🔎 Possible mislisting — " if listing_note else ""
    subject = f"{prefix}eBay Alert [{tier['label']}] ${price} — {title[:50]}"
    body = (f"Alert: {tier['label']}\nSearch: {alert_cfg['keywords']}\n\n"
            f"{listing_note + chr(10) + chr(10) if listing_note else ''}"
            f"Title: {title}\nPrice: ${price}\nBuying options: {opts}\n"
            f"{'Listed: ' + age + chr(10) if age else ''}"
            f"Seller: {seller.get('feedbackPercentage','?')}% "
            f"({seller.get('feedbackScore','?')} feedback)\n"
            f"{seller_note + chr(10) if seller_note else ''}\nView listing:\n{url}")
    return subject, body

def build_broad_alert(item, player, sport, price, market_price, discount_pct, card_set, seller_note=None):
    title  = item.get("title", "Unknown")
    url    = item.get("itemWebUrl", "")
    opts   = ", ".join(item.get("buyingOptions", []))
    seller = item.get("seller", {})
    subject = f"🔥 {sport} {discount_pct:.0f}% Below Market — ${price:.2f} {player}"
    body = (f"UNDERVALUED CARD — {sport}\n"
            f"Player: {player}\nSet: {card_set or 'Unknown'}\n\n"
            f"Title: {title}\n"
            f"Listed price:   ${price:.2f}\n"
            f"Market average: ${market_price:.2f}\n"
            f"Discount:       {discount_pct:.1f}% below market\n"
            f"Est. profit:    ~${market_price - price:.2f}\n"
            f"Buying options: {opts}\n"
            f"Seller: {seller.get('feedbackPercentage','?')}% "
            f"({seller.get('feedbackScore','?')} feedback)\n"
            f"{seller_note + chr(10) if seller_note else ''}\nView listing:\n{url}")
    return subject, body

# ── Layer 1 ───────────────────────────────────────────────────────────────────
def run_specific(token, seen):
    log.info("=== LAYER 1: Specific searches ===")
    total = 0
    verify_calls = 0
    for alert_cfg in SPECIFIC_ALERTS:
        keywords    = alert_cfg["keywords"]
        condition   = alert_cfg.get("condition", "any")
        exclude_kws = alert_cfg.get("exclude_keywords", [])
        tiers       = alert_cfg.get("tiers", [])
        if not tiers:
            continue
        expected_grade = extract_grade_from_keywords(keywords)
        max_price = max(t["max_price"] for t in tiers)
        log.info("Scanning: '%s' (max $%.2f)", keywords, max_price)
        try:
            items = search_active(token, keywords, max_price, condition)
        except Exception as e:
            log.error("  Search failed: %s", e)
            continue
        log.info("  → %d results", len(items))
        matched = 0
        rej = {"cooldown": 0, "seller": 0, "grade": 0, "wrong_card": 0, "unverified": 0, "exclude": 0,
               "below_min_price": 0, "above_max_price": 0, "buying_option": 0}
        required_words = alert_cfg.get("must_contain")
        set_markers = alert_cfg.get("must_contain_any")
        shown_wrong = 0
        shown_unver = 0
        warned = 0
        shown_excl = 0
        near = None  # cheapest listing that passed every filter except price tier
        min_tier_price = min(float(t.get("min_price", 0)) for t in tiers)
        max_tier_price = max(float(t["max_price"]) for t in tiers)
        for item in items:
            item_id = item.get("itemId", "")
            if is_on_cooldown(seen, item_id):
                rej["cooldown"] += 1
                continue
            seller_ok, seller_note = seller_check(item)
            if not seller_ok:
                rej["seller"] += 1
                continue
            title = item.get("title", "")
            if not grade_matches_title(title, expected_grade):
                rej["grade"] += 1
                continue
            if missing_required(title, required_words):
                rej["wrong_card"] += 1
                if shown_wrong < 3:
                    log.info("  · not the target card: %s", title[:70])
                    shown_wrong += 1
                continue
            hit = excluded_by(title, exclude_kws)
            if hit:
                rej["exclude"] += 1
                if shown_excl < 3:
                    log.info("  · excluded by '%s': %s", hit, title[:70])
                    shown_excl += 1
                continue
            # The title names the card but not the set: a possible mislisting.
            ambiguous = not has_any_marker(title, set_markers)
            tier = match_tier(item, tiers)
            if not tier:
                try:
                    p = float(item.get("price", {}).get("value", 0))
                except (TypeError, ValueError):
                    p = 0.0
                if p < min_tier_price:
                    rej["below_min_price"] += 1
                elif p > max_tier_price:
                    rej["above_max_price"] += 1
                else:
                    rej["buying_option"] += 1
                if not ambiguous:  # keep "closest miss" to listings we're sure about
                    if p < min_tier_price:
                        dist = min_tier_price - p
                    elif p > max_tier_price:
                        dist = p - max_tier_price
                    else:
                        dist = 0.0
                    if near is None or (dist, p) < (near[2], near[0]):
                        near = (p, title[:60], dist)
                continue
            listing_note = None
            if ambiguous:
                # Only worth an API call if it would otherwise be an alert.
                if verify_calls >= MAX_VERIFY_PER_RUN:
                    rej["unverified"] += 1
                    continue
                verify_calls += 1
                verified, specifics = verify_base_set(token, item_id, set_markers)
                if not verified:
                    rej["unverified"] += 1
                    if shown_unver < 3:
                        log.info("  · title names no set and specifics don't confirm (%s): %s",
                                 specifics, title[:60])
                        shown_unver += 1
                    continue
                listing_note = ("🔎 Possible mislisting: the title doesn't name the set, "
                                "but the seller's item specifics do — " + specifics)
            if seller_note:
                warned += 1
            mark_seen(seen, item_id)
            matched += 1
            total += 1
            subject, body = build_specific_alert(item, tier, alert_cfg, seller_note, listing_note)
            log.info("  MATCH [%s] $%s (listed %s) — %s", tier["label"],
                     item.get("price", {}).get("value", "?"),
                     listing_age_text(item) or "age unknown", title[:50])
            send_alert(subject, body)
        log.info("  → %d new matches (%d with seller warning)", matched, warned)
        log.info("  → rejected: %s", ", ".join(f"{k}={v}" for k, v in rej.items()))
        if near and matched == 0:
            log.info("  → closest miss: $%.2f (your window $%.0f–$%.0f) — %s",
                     near[0], min_tier_price, max_tier_price, ascii(near[1]))
    return total

# ── Layer 2 ───────────────────────────────────────────────────────────────────
def run_broad(token, seen):
    log.info("=== LAYER 2: Broad player searches ===")
    total = 0
    pc_cache = load_pc_cache()
    for cfg in PLAYER_SEARCHES:
        player    = cfg["player"]
        sport     = cfg["sport"]
        max_price = cfg["max_price"]
        min_grade = cfg["min_grade"]

        keywords = f"{player} PSA"
        log.info("Scanning: %s (%s, max $%d, min PSA %d)",
                 player, sport, max_price, min_grade)
        time.sleep(5)  # avoid eBay rate limit
        try:
            items = search_active(token, keywords, max_price)
        except Exception as e:
            log.error("  Search failed: %s", e)
            continue
        log.info("  → %d results", len(items))
        matched = 0
        rej = {"cooldown": 0, "seller": 0, "lot_or_junk": 0, "grade_unclear": 0,
               "below_min_grade": 0, "no_price_comp": 0, "discount_too_small": 0}
        for item in items:
            item_id = item.get("itemId", "")
            if is_on_cooldown(seen, item_id):
                rej["cooldown"] += 1
                continue
            seller_ok, seller_note = seller_check(item)
            if not seller_ok:
                rej["seller"] += 1
                continue
            title = item.get("title", "")
            if not title_passes(title, LOT_KEYWORDS):
                rej["lot_or_junk"] += 1
                continue

            # Extract exactly one grade from title
            grade = extract_grade_from_title(title)
            if grade is None:
                rej["grade_unclear"] += 1
                continue
            try:
                if float(grade) < min_grade:
                    rej["below_min_grade"] += 1
                    continue
            except ValueError:
                rej["grade_unclear"] += 1
                continue

            # Extract set from title
            card_set = extract_set(title, sport)

            price = float(item.get("price", {}).get("value", 0))
            if price <= 0:
                continue

            # Get market price — matched on player + grade + set
            market_price = get_market_price(token, player, grade, card_set, max_price, pc_cache)
            if market_price is None:
                rej["no_price_comp"] += 1
                continue

            discount_pct = ((market_price - price) / market_price) * 100
            if discount_pct < DISCOUNT_THRESHOLD * 100:
                rej["discount_too_small"] += 1
                continue

            mark_seen(seen, item_id)
            matched += 1
            total += 1
            subject, body = build_broad_alert(
                item, player, sport, price, market_price, discount_pct, card_set, seller_note
            )
            log.info("  MATCH! $%.2f vs $%.2f (%.1f%% off) — %s",
                     price, market_price, discount_pct, title[:50])
            send_alert(subject, body)
        log.info("  → %d new matches", matched)
        log.info("  → rejected: %s", ", ".join(f"{k}={v}" for k, v in rej.items()))
    return total

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    log.info("eBay Alert Bot starting — mode: %s — version %s", RUN_MODE, BOT_VERSION)
    token = get_ebay_token()
    log.info("eBay token acquired")
    if RUN_MODE == "specific":
        seen = load_seen(SEEN_FILE_SPECIFIC)
        total = run_specific(token, seen)
        save_seen(seen, SEEN_FILE_SPECIFIC)
    elif RUN_MODE == "broad":
        seen = load_seen(SEEN_FILE_BROAD)
        total = run_broad(token, seen)
        save_seen(seen, SEEN_FILE_BROAD)
        # pc_id_cache is saved inside run_broad as IDs are discovered
    else:
        log.error("Unknown RUN_MODE: %s", RUN_MODE)
        return
    log.info("Done. Total matches: %d", total)

if __name__ == "__main__":
    main()
