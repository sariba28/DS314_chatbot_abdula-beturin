"""Conversation-level memory (in process, per browser session, expires after 2 hours).

Remembers: recent turns, needs the user states about themselves or the person
they are accompanying, a preferred place category, and the last topics discussed.
Nothing is written to disk or shared across sessions.
"""
import re
import time
from collections import deque

TTL_SECONDS = 2 * 60 * 60
MAX_SESSIONS = 500
MAX_TURNS = 12

NEED_PATTERNS = [
    ("wheelchair", r"\b(wheelchairs?|wheel chair|mobility scooter|power chair)\b"),
    ("walking aid", r"\b(crutch(?:es)?|walker|cane|walking stick|prosthe\w+|limited mobility|trouble walking|difficulty walking)\b"),
    ("visual", r"\b(blind|low vision|visually impaired|visual impairment|partially sighted|screen reader|guide dog)\b"),
    ("hearing", r"\b(deaf|hard of hearing|hearing (?:loss|impair\w+|aid)|sign language)\b"),
    ("elderly", r"\b(elderly|senior citizens?|older adults?|aging parent)\b"),
    ("sensory", r"\b(autis\w+|sensory sensitiv\w+|overstimulat\w+|noise sensitiv\w+)\b"),
]
# A need is only remembered when the person says it about themselves or someone they accompany
# ("I use a wheelchair", "my lola uses a walker"), not when they merely ask about a topic.
RELATIVES = r"(?:mom|mother|father|dad|lola|lolo|grandmother|grandfather|friend|son|daughter|child|brother|sister|husband|wife|aunt|uncle|partner|parent|parents)"
SELF_RE = re.compile(r"\b(?:i(?:'m| am| use| have| need| rely on| depend on)|im|we (?:use|have|need)|my (?:\w+ ){0,2}(?:uses?|is|has|needs|relies)|" + RELATIVES + r"\b[^.?!]{0,20}\b(?:uses?|is|has|needs))\b", re.I)
CATEGORY_RE = re.compile(r"\b(?:looking for|need|want|going to|visiting|find)\b[^.?!]{0,30}\b(hospital|clinic|health ?center|librar(?:y|ies)|school|government|city hall|office|shopping|mall|market|transport|terminal)\b", re.I)
CATEGORY_MAP = {"hospital": "Healthcare", "clinic": "Healthcare", "health": "Healthcare", "healthcenter": "Healthcare",
                "library": "Education", "libraries": "Education", "school": "Education",
                "government": "Government", "city hall": "Government", "office": "Government",
                "shopping": "Shopping", "mall": "Shopping", "market": "Shopping",
                "transport": "Transport", "terminal": "Transport"}
QUESTION_WORDS = re.compile(r"\b(what|how|where|which|who|when|why|can|could|is|are|do|does|should|find|show|tell|list|check|calculate|help|search|give|make|build|create|prepare|plan|checklist)\b", re.I)


def extract_profile_updates(text):
    """Return {'needs': [...], 'category': str|None} found in one message."""
    needs = []
    # Only treat need words as personal if the sentence talks about "I/my/someone I know".
    if SELF_RE.search(text):
        for name, pattern in NEED_PATTERNS:
            if re.search(pattern, text, re.I):
                needs.append(name)
    category = None
    m = CATEGORY_RE.search(text)
    if m:
        key = re.sub(r"\s+", "", m.group(1).lower()) if "health" in m.group(1).lower() else m.group(1).lower()
        category = CATEGORY_MAP.get(key) or CATEGORY_MAP.get(m.group(1).lower())
    return {"needs": needs, "category": category}


def is_statement_only(text):
    """True for sentences like 'I use a wheelchair.' that share information but ask nothing."""
    return "?" not in text and not QUESTION_WORDS.search(text)


class ConversationMemory:
    def __init__(self):
        self._sessions = {}

    def _clean(self):
        now = time.time()
        for sid in [s for s, v in self._sessions.items() if now - v["updated"] > TTL_SECONDS]:
            del self._sessions[sid]
        while len(self._sessions) > MAX_SESSIONS:
            oldest = min(self._sessions, key=lambda s: self._sessions[s]["updated"])
            del self._sessions[oldest]

    def get(self, sid):
        self._clean()
        if sid not in self._sessions:
            self._sessions[sid] = {"turns": deque(maxlen=MAX_TURNS), "needs": [], "category": None,
                                   "topics": deque(maxlen=3), "updated": time.time()}
        s = self._sessions[sid]
        s["updated"] = time.time()
        return s

    def update_profile(self, sid, text):
        """Store anything new the user disclosed. Returns what was newly remembered."""
        s = self.get(sid)
        found = extract_profile_updates(text)
        new = []
        for need in found["needs"]:
            if need not in s["needs"]:
                s["needs"].append(need)
                new.append(need)
        if found["category"] and found["category"] != s["category"]:
            s["category"] = found["category"]
            new.append("looking for " + found["category"].lower() + " places")
        return new

    def add_turn(self, sid, role, content):
        self.get(sid)["turns"].append({"role": role, "content": content})

    def add_topic(self, sid, title):
        s = self.get(sid)
        if title and (not s["topics"] or s["topics"][-1] != title):
            s["topics"].append(title)

    def profile(self, sid):
        s = self.get(sid)
        return {"needs": list(s["needs"]), "category": s["category"], "topics": list(s["topics"])}

    def history(self, sid):
        return list(self.get(sid)["turns"])

    def clear(self, sid):
        self._sessions.pop(sid, None)


MEMORY = ConversationMemory()
