"""Rule-based entity extraction for policy clauses.

Contextual, not naive keyword matching - a bare টাকা/taka regex pulls
noise from budget allocation tables, not actual policy rules. Every
pattern here requires the number to sit near specific trigger words
that indicate it's stating a rule, not a disbursement figure.

Different ministries use genuinely different vocabulary and clause
structure, confirmed against real text from each:
  - Social Welfare: age thresholds, income limits, benefit amounts
  - Agriculture: required documents for dealer/producer registration
  - Disaster Management: district-level relief allocation amounts

Age extraction goes one step further: after matching a number near
বয়স/বছর, it checks for eligibility markers ("বা তদুর্ধ", "বয়সের পুরুষ")
vs narrative markers ("বছর বয়স্ক <name>", "বলেন") and adjusts confidence
accordingly. This distinguishes a policy rule from a biographical
mention of someone's age.

Returns tuples of (value, confidence). Feeds directly into the
confidence-gated fallback layer - low-confidence extractions must never
be presented as a confirmed fact.
"""

import re

from ..shared import to_ascii_digits, BN_DIGIT, BN_WORD


# ============================================================
# AGE  (Social Welfare)
# ============================================================
AGE_PATTERN = re.compile(
    r"বয়স[^\d]{0,15}(\d{1,3})[^\d]{0,10}বছর"
    r"|(\d{1,3})[^\d]{0,10}বছর[^\d]{0,15}বয়স"
    r"|\bage\b[^\d]{0,15}(\d{1,3})[^\w]{0,10}years?"
)

ELIGIBILITY_MARKERS = [
    "বা তদুর্ধ", "বা তদূর্ধ্ব", "বা তার বেশি", "বা তার উর্ধে",
    "বছরের উর্ধে", "বছরের ঊর্ধ্বে",
    "সর্বনিম্ন", "নির্ধারিত বয়সের", "বয়সের পুরুষ", "বয়সের মহিলা",
    "or above", "or older", "minimum age",
]

NARRATIVE_MARKERS = [
    "বছর বয়স্ক ", "বছর বয়সী ",
    "বলেন", "প্রবন্ধে",
    "case study", "case Study", "কেস স্টাডি",
]


def extract_age(text: str) -> tuple[str | None, float]:
    """Confidence tiers:
      0.95  eligibility marker present, no narrative marker
      0.75  both markers present (policy summary in a report)
      0.60  neither marker (ambiguous)
      0.30  narrative marker only (biographical mention)
    """
    text_ascii = to_ascii_digits(text)
    m = AGE_PATTERN.search(text_ascii)
    if not m:
        return None, 0.0
    value = next(g for g in m.groups() if g)
    if not (1 <= int(value) <= 120):
        return None, 0.0

    has_eligibility = any(mk in text for mk in ELIGIBILITY_MARKERS)
    has_narrative = any(mk in text for mk in NARRATIVE_MARKERS)

    if has_eligibility and not has_narrative:
        return value, 0.95
    if has_eligibility and has_narrative:
        return value, 0.75
    if has_narrative and not has_eligibility:
        return value, 0.30
    return value, 0.60


# ============================================================
# INCOME LIMIT  (Social Welfare)
# ============================================================
# Requires the amount to sit near a limit/ceiling word. Gap widened to
# 30 chars to bridge parenthetical word-form explanations, e.g.
# "৩৬,০০০ (ছত্রিশ হাজার) টাকা".
INCOME_PATTERN = re.compile(
    r"(?:অনূর্ধ্ব|আয়সীমা|আয়[^\d]{0,10}(?:অনূর্ধ্ব|সীমা))"
    r"[^\d]{0,15}([\d,]{3,})[^\d]{0,30}টাকা"
    r"|income[^\d]{0,20}(?:limit|ceiling|not exceed(?:ing)?)"
    r"[^\d]{0,15}([\d,]{3,})"
)


def extract_income_limit(text: str) -> tuple[str | None, float]:
    text = to_ascii_digits(text)
    m = INCOME_PATTERN.search(text)
    if not m:
        return None, 0.0
    value = next(g for g in m.groups() if g)
    if not value.replace(",", "").isdigit():
        return None, 0.0
    return value, 0.80


# ============================================================
# BENEFIT AMOUNT  (Social Welfare)
# ============================================================
AMOUNT_PATTERN = re.compile(
    r"(?:মাসিক|প্রতি\s?মাসে)?[^\d]{0,10}(?:ন্যুনতম|সর্বোচ্চ)?[^\d]{0,10}"
    r"([\d,]{2,})[^\d]{0,25}টাকা[^\d]{0,20}"
    r"(?:ভাতা|সহায়তা|প্রদেয়|পাবে|প্রদান)"
    r"|(?:ভাতা|সহায়তা|প্রদেয়|পাবে)[^\d]{0,20}([\d,]{2,})[^\d]{0,25}টাকা"
)


def extract_benefit_amount(text: str) -> tuple[str | None, float]:
    text = to_ascii_digits(text)
    m = AMOUNT_PATTERN.search(text)
    if not m:
        return None, 0.0
    value = next(g for g in m.groups() if g)
    if not value.replace(",", "").isdigit():
        return None, 0.0
    return value, 0.75


# ============================================================
# REQUIRED DOCUMENTS  (Agriculture)
# ============================================================
DOCUMENT_LIST_PATTERN = re.compile(
    r"ট্রেড লাইসেন্স|টি,?\s?আই,?\s?এন|TIN Certificate|মূল্য সংযোজন কর|"
    r"VAT Registration|ব্যাংকের সনদপত্র|আর্থিক স্বচ্ছলতা"
)


def extract_document_requirements(text: str) -> tuple[list[str] | None, float]:
    matches = DOCUMENT_LIST_PATTERN.findall(text)
    if not matches:
        return None, 0.0
    seen: list[str] = []
    for m in matches:
        if m not in seen:
            seen.append(m)
    return seen, 0.70


# ============================================================
# DISTRICT ALLOCATION  (Disaster Management)
# ============================================================
DISTRICT_ALLOCATION_PATTERN = re.compile(
    r"([\u0980-\u09FF]{2,15})\s+([\d,]{3,})\s*/?-?\s*\([^)]{0,20}\)?\s*টাকা"
)

BD_DISTRICTS = {
    "ঢাকা", "চট্টগ্রাম", "রংপুর", "রাজশাহী", "খুলনা", "বরিশাল",
    "সিলেট", "ময়মনসিংহ", "কুমিল্লা", "নোয়াখালী", "ফেনী", "দিনাজপুর",
    "নীলফামারী", "গাইবান্ধা", "কুড়িগ্রাম", "লালমনিরহাট", "পঞ্চগড়",
    "ঠাকুরগাঁও", "বগুড়া", "জয়পুরহাট", "নওগাঁ", "নাটোর", "সিরাজগঞ্জ",
    "চাঁপাইনবাবগঞ্জ", "পাবনা", "কুষ্টিয়া", "মেহেরপুর", "চুয়াডাঙ্গা",
    "ঝিনাইদহ", "যশোর", "মাগুরা", "নড়াইল", "বাগেরহাট", "সাতক্ষীরা",
    "পটুয়াখালী", "বরগুনা", "ভোলা", "পিরোজপুর", "ঝালকাঠি",
    "টাঙ্গাইল", "জামালপুর", "শেরপুর", "নেত্রকোনা", "কিশোরগঞ্জ",
    "মানিকগঞ্জ", "মুন্সিগঞ্জ", "নরসিংদী", "গাজীপুর", "রাজবাড়ী",
    "ফরিদপুর", "গোপালগঞ্জ", "মাদারীপুর", "শরীয়তপুর", "সুনামগঞ্জ",
    "হবিগঞ্জ", "মৌলভীবাজার", "ব্রাহ্মণবাড়িয়া", "চাঁদপুর", "লক্ষ্মীপুর",
    "কক্সবাজার", "বান্দরবান", "রাঙ্গামাটি", "খাগড়াছড়ি", "নারায়ণগঞ্জ",
    "বিনাইদহ",  # OCR variant of ঝিনাইদহ
}


def extract_district_allocations(
    text: str,
) -> tuple[list[tuple[str, str]] | None, float]:
    """Only accepts matches where the captured 'district' is a real
    Bangladesh district name. Without this whitelist, the pattern
    captures any Bengali 2-15 char word before amount+টাকা, producing
    false positives on procedural words (বাবদ, মর্মে, অতিরিক্ত) and
    dates (জুন, অর্থবছর).
    """
    text = to_ascii_digits(text)
    matches = DISTRICT_ALLOCATION_PATTERN.findall(text)
    if not matches:
        return None, 0.0
    cleaned: list[tuple[str, str]] = []
    for district, amount in matches:
        district = district.strip()
        if district not in BD_DISTRICTS:
            continue
        amount_clean = amount.replace(",", "")
        if amount_clean.isdigit() and len(amount_clean) >= 3:
            cleaned.append((district, amount))
    if not cleaned:
        return None, 0.0
    return cleaned, 0.85


# ============================================================
# OFFICE / AUTHORITY
# ============================================================
# Non-greedy patterns and word-count cap prevent long concatenations.
# {0,2} on words prevents concatenating multiple institutions into one.
OFFICE_PATTERNS_HIGH = [
    r"((?:" + BN_WORD + r"\s+){0,2}" + BN_WORD + r"\s*মন্ত্রণালয়)",
    r"((?:" + BN_WORD + r"\s+){0,2}" + BN_WORD + r"\s*অধিদপ্তর)",
    r"((?:উপজেলা|জেলা|বিভাগীয়|শহর)\s+" + BN_WORD +
    r"(?:\s+" + BN_WORD + r")?\s*কার্যালয়)",
    r"(" + BN_WORD + r"(?:\s+" + BN_WORD + r")?\s*কার্যালয়)",
]

OFFICE_PATTERNS_MEDIUM = [
    r"((?:উপজেলা|জেলা|বিভাগীয়)\s+" + BN_WORD + r"\s*কর্মকর্তা)",
    r"(" + BN_WORD + r"\s*নির্বাহী\s*(?:অফিসার|কর্মকর্তা))",
    r"(" + BN_WORD + r"\s*পরিচালক)",
]

OFFICE_BLACKLIST = {
    "সরকার", "কর্মকর্তা", "কর্মচারী", "ব্যক্তি",
    "সদস্য", "সভাপতি", "প্রার্থী",
}

MAX_OFFICE_WORDS = 5


def _clean_office(name: str) -> str | None:
    name = re.sub(r"\s+", " ", name).strip()
    if len(name.split()) > MAX_OFFICE_WORDS:
        return None
    return name


def extract_office_authority(text: str) -> tuple[list[str] | None, float]:
    if not text or len(text) < 20:
        return None, 0.0
    found_high: set[str] = set()
    found_medium: set[str] = set()
    for pattern in OFFICE_PATTERNS_HIGH:
        for match in re.finditer(pattern, text):
            cleaned = _clean_office(match.group(1))
            if not cleaned or cleaned in OFFICE_BLACKLIST or len(cleaned) < 5:
                continue
            found_high.add(cleaned)
    if not found_high:
        for pattern in OFFICE_PATTERNS_MEDIUM:
            for match in re.finditer(pattern, text):
                cleaned = _clean_office(match.group(1))
                if not cleaned or cleaned in OFFICE_BLACKLIST or len(cleaned) < 5:
                    continue
                found_medium.add(cleaned)
    if found_high:
        return sorted(found_high), 0.90
    if found_medium:
        return sorted(found_medium), 0.70
    return None, 0.0


# ============================================================
# DEADLINE / DATE
# ============================================================
BENGALI_MONTHS = [
    "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
    "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর",
    "বৈশাখ", "জ্যৈষ্ঠ", "আষাঢ়", "শ্রাবণ", "ভাদ্র", "আশ্বিন",
    "কার্তিক", "অগ্রহায়ণ", "পৌষ", "মাঘ", "ফাল্গুন", "চৈত্র",
]
_MONTH_ALT = "|".join(BENGALI_MONTHS)

DEADLINE_PATTERNS = [
    r"(?:^|\s)(" + BN_DIGIT + r"{1,2}\s+(?:" + _MONTH_ALT + r")\s+"
    + BN_DIGIT + r"{4})\s*(?:তারিখের\s*মধ্যে|পর্যন্ত)",
]

FISCAL_YEAR_PATTERN = (
    r"(" + BN_DIGIT + r"{4}\s*[-–]\s*" + BN_DIGIT + r"{2,4})\s*অর্থবছর"
)

STANDALONE_DATE_PATTERNS = [
    r"(?:^|\s)(" + BN_DIGIT + r"{1,2}\s+(?:" + _MONTH_ALT + r")\s+"
    + BN_DIGIT + r"{4})(?:\s|$|[।,])",
]

RELATIVE_DEADLINE_PATTERN = (
    r"(" + BN_DIGIT + r"{1,3}\s*(?:দিন|কর্মদিবস|মাস|বছর|সপ্তাহ)ের\s*মধ্যে)"
)


def extract_deadline_date(text: str) -> tuple[list[str] | None, float]:
    if not text or len(text) < 15:
        return None, 0.0
    found_high: list[str] = []
    found_fiscal: list[str] = []
    found_standalone: list[str] = []
    found_relative: list[str] = []

    for pattern in DEADLINE_PATTERNS:
        for m in re.finditer(pattern, text):
            d = re.sub(r"\s+", " ", m.group(1)).strip()
            if d not in found_high and len(d) >= 8:
                found_high.append(d)

    for m in re.finditer(FISCAL_YEAR_PATTERN, text):
        fy = re.sub(r"\s+", " ", m.group(1)).strip() + " অর্থবছর"
        if fy not in found_fiscal:
            found_fiscal.append(fy)

    if not found_high:
        for pattern in STANDALONE_DATE_PATTERNS:
            for m in re.finditer(pattern, text):
                d = re.sub(r"\s+", " ", m.group(1)).strip()
                if d not in found_standalone and len(d) >= 8:
                    found_standalone.append(d)

    if not found_high and not found_fiscal and not found_standalone:
        for m in re.finditer(RELATIVE_DEADLINE_PATTERN, text):
            rd = re.sub(r"\s+", " ", m.group(1)).strip()
            if rd not in found_relative:
                found_relative.append(rd)

    if found_high:
        return found_high, 0.90
    if found_fiscal:
        return found_fiscal, 0.80
    if found_standalone:
        return found_standalone, 0.70
    if found_relative:
        return found_relative, 0.50
    return None, 0.0


# ============================================================
# FREQUENCY
# ============================================================
FREQUENCY_PATTERNS_HIGH = [
    r"(প্রতি\s*(?:" + BN_DIGIT + r"+\s*)?(?:মাস|বছর|সপ্তাহ|দিন)"
    r"(?:ে|ের|্ত্র)?)",
    r"(প্রত্যেক\s*(?:মাস|বছর|সপ্তাহ|দিন)(?:ে|ের)?)",
]

FREQUENCY_WORDS = [
    "মাসিক", "বার্ষিক", "সাপ্তাহিক", "ত্রৈমাসিক",
    "ষান্মাসিক", "দৈনিক", "পাক্ষিক",
]

FREQUENCY_NUMERIC_PATTERN = (
    r"((?:বছর|মাস|সপ্তাহ|দিন)ে\s+" + BN_DIGIT + r"+\s*বার)"
)


def extract_frequency(text: str) -> tuple[list[str] | None, float]:
    if not text or len(text) < 15:
        return None, 0.0
    found_high: set[str] = set()
    found_word: set[str] = set()
    found_numeric: set[str] = set()
    for pattern in FREQUENCY_PATTERNS_HIGH:
        for m in re.finditer(pattern, text):
            f = re.sub(r"\s+", " ", m.group(1)).strip()
            if len(f) >= 5:
                found_high.add(f)
    for word in FREQUENCY_WORDS:
        if re.search(r"(?:^|[\s।,])" + word + r"(?:[\s।,]|$)", text):
            found_word.add(word)
    for m in re.finditer(FREQUENCY_NUMERIC_PATTERN, text):
        found_numeric.add(re.sub(r"\s+", " ", m.group(1)).strip())
    if found_high:
        return sorted(found_high), 0.90
    if found_word:
        return sorted(found_word), 0.70
    if found_numeric:
        return sorted(found_numeric), 0.50
    return None, 0.0


# ============================================================
# DURATION / PERIOD
# ============================================================
DURATION_PATTERNS_HIGH = [
    r"(" + BN_DIGIT + r"+\s*(?:মাস|বছর|সপ্তাহ|দিন|কর্মদিবস)"
    r"(?:ের|ে)?\s*মেয়াদ(?:ে|ের)?)",
    r"(" + BN_DIGIT + r"+\s*(?:মাস|বছর|সপ্তাহ|দিন|কর্মদিবস)"
    r"(?:ের|ে)?\s*পর্যন্ত)",
    r"(" + BN_DIGIT + r"+\s*(?:মাস|বছর|সপ্তাহ|দিন|কর্মদিবস)ের\s*জন্য)",
]

DURATION_PATTERNS_MEDIUM = [
    r"(?:^|\s)(" + BN_DIGIT + r"{1,3}\s*(?:মাস|বছর|সপ্তাহ|কর্মদিবস))"
    r"(?:\s|$|[।,])",
]


def extract_duration_period(text: str) -> tuple[list[str] | None, float]:
    if not text or len(text) < 15:
        return None, 0.0
    found_high: set[str] = set()
    found_med: set[str] = set()
    for pattern in DURATION_PATTERNS_HIGH:
        for m in re.finditer(pattern, text):
            d = re.sub(r"\s+", " ", m.group(1)).strip()
            if len(d) >= 4:
                found_high.add(d)
    if not found_high:
        for pattern in DURATION_PATTERNS_MEDIUM:
            for m in re.finditer(pattern, text):
                d = re.sub(r"\s+", " ", m.group(1)).strip()
                if len(d) >= 4:
                    found_med.add(d)
    if found_high:
        return sorted(found_high), 0.90
    if found_med:
        return sorted(found_med), 0.70
    return None, 0.0


# ============================================================
# PENALTY / FINE
# ============================================================
BN_NUMBER = r"[০-৯,]+"

FINE_AMOUNT_PATTERNS = [
    r"(" + BN_NUMBER + r"\s*টাকা\s*(?:পর্যন্ত\s*)?জরিমানা)",
    r"(জরিমানা\s*" + BN_NUMBER + r"\s*টাকা)",
]

NAMED_PENALTY_PATTERNS = [
    r"(লাইসেন্স\s*বাতিল)",
    r"(নিবন্ধন\s*বাতিল)",
    r"(অনুমোদন\s*বাতিল)",
    r"(" + BN_DIGIT + r"+\s*(?:মাস|বছর)\s*কারাদণ্ড)",
    r"(কারাদণ্ড\s*" + BN_DIGIT + r"+\s*(?:মাস|বছর))",
    r"(কারাদণ্ড)",
]

PENALTY_WORDS = ["জরিমানা", "শাস্তি", "দণ্ডনীয়", "শাস্তিযোগ্য"]


def extract_penalty_fine(text: str) -> tuple[list[str] | None, float]:
    if not text or len(text) < 15:
        return None, 0.0
    found_amount: set[str] = set()
    found_named: set[str] = set()
    found_generic: set[str] = set()
    for pattern in FINE_AMOUNT_PATTERNS:
        for m in re.finditer(pattern, text):
            found_amount.add(re.sub(r"\s+", " ", m.group(1)).strip())
    if not found_amount:
        for pattern in NAMED_PENALTY_PATTERNS:
            for m in re.finditer(pattern, text):
                p = re.sub(r"\s+", " ", m.group(1)).strip()
                if len(p) >= 4:
                    found_named.add(p)
    if not found_amount and not found_named:
        for word in PENALTY_WORDS:
            if re.search(r"(?:^|[\s।,])" + word + r"(?:[\s।,]|$)", text):
                found_generic.add(word)
    if found_amount:
        return sorted(found_amount), 0.90
    if found_named:
        return sorted(found_named), 0.80
    if found_generic:
        return sorted(found_generic), 0.70
    return None, 0.0