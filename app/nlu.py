"""Language, emergency and intent detection using transparent rules.

Emergency detection is deliberately over-sensitive: a false alarm costs a
phone call, a missed emergency can cost a life. A clinician must review and
extend these lists before real patients use the system.
"""
import re

EMERGENCY_PATTERNS = [
    r"chest (pain|pressure|tightness)", r"(pain|pressure|tightness) (in|on) (my |the )?chest", r"heart attack",
    r"(can ?not|can'?t|cant|unable to|difficulty|trouble|hard to) breath", r"short(ness)? of breath",
    r"not breathing", r"choking", r"unconscious", r"not responding", r"passed out", r"faint(ed|ing)",
    r"seizure", r"convulsion", r"stroke", r"face (is )?droop", r"(heavy|severe|uncontrolled|a lot of) bleeding",
    r"bleeding (heavily|a lot|won'?t stop|not stopping)", r"suicid", r"kill (myself|my self)", r"want to die",
    r"end my life", r"overdose", r"poison", r"allergic reaction", r"(throat|tongue) (is )?swell",
    r"seene? (mein|me) dard", r"sa?ans (nahi|nai)", r"behosh", r"khoon (nahi|nai) ruk",
    r"سينه? ?درد", r"سینے میں درد", r"سانس نہیں",
    r"ألم (في )?(ال)?صدر", r"الم (في )?(ال)?صدر", r"صدري يعورني", r"يعورني صدري", r"نوبة قلبية", r"جلطة",
    r"(ما|مو) ?(أقدر|اقدر|قادر) ?أ?تنفس", r"ضيق (في )?(ال)?تنفس", r"صعوبة (في )?(ال)?تنفس",
    r"مغمى", r"فاقد الوعي", r"أغمي", r"اغمي", r"تشنج", r"نزيف", r"انتحار", r"أقتل نفسي", r"اقتل نفسي",
    r"أبي أموت", r"ابي اموت", r"تسمم", r"جرعة زائدة",
]
def normalize(text):
    """Ignore Arabic vowel marks and hamza spelling differences."""
    text = re.sub(r"[\u064B-\u065F\u0640]", "", text)
    return text.translate(str.maketrans("أإآ", "ااا")).replace("’", "'")


EMERGENCY = re.compile(normalize("|".join(EMERGENCY_PATTERNS)), re.IGNORECASE)

HUMAN = re.compile(
    r"receptionist|\bhuman\b|\bagent\b|real person|speak (to|with) (someone|a person|staff)|"
    r"talk (to|with) (someone|a person|staff)|insaan se|موظف|الاستقبال|أكلم|اكلم|انسان|إنسان", re.IGNORECASE)
BOOK = re.compile(
    r"\bbook|appointment|schedule|reserve|see a doctor|appoint|doctor se|"
    r"موعد|احجز|أحجز|حجز", re.IGNORECASE)
GREETING = re.compile(
    r"^\s*(hi|hello|hey|salam|salaam|assalam.*|good (morning|evening)|مرحبا|السلام.*|هلا|اهلا|أهلا)\W*$",
    re.IGNORECASE)
RESET = re.compile(r"^\s*(menu|restart|reset|stop|cancel|back|إلغاء|الغاء|القائمة)\s*$", re.IGNORECASE)


def detect_language(text, previous="en"):
    if re.search(r"[\u0600-\u06FF]", text):
        return "ar"
    if re.search(r"[A-Za-z]{2,}", text):
        return "en"
    return previous


def is_emergency(text):
    return bool(EMERGENCY.search(normalize(text)))


def match_keywords(text, keywords):
    lowered = text.lower()
    for word in keywords:
        if re.search(r"[\u0600-\u06FF]", word):
            # Short Arabic words must stand alone; longer ones may carry prefixes.
            pattern = word if len(word) > 3 else rf"(?<!\w)(ال)?{word}(?!\w)"
        else:
            pattern = rf"\b{re.escape(word)}"
        if re.search(pattern, lowered):
            return True
    return False


def detect_specialty(text, specialties):
    for specialty in specialties:
        if match_keywords(text, specialty["keywords"]):
            return specialty["id"]
    return None


def detect_faq(text, faqs):
    for faq in faqs:
        if match_keywords(text, faq["keywords"]):
            return faq
    return None
