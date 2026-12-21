"""Retrieval for the RAG feature: BM25 ranking over the knowledge-base chunks.

Pure Python (no external packages). The retriever returns a relevance score so
the agent can say "I don't have enough information" instead of guessing.
"""
import json
import math
import os
import re
from collections import Counter

KB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "knowledge_base.json")

STOPWORDS = set("""a an the of to in on for and or is are was were be been being it its this that these those
with as at by from what which who whom how do does did can could should would will shall may might i me my we
you your our us there here any some about into than then so if not no yes please tell give know need want
get got have has had also just very more most much many other such only own same too s t check makes make require required requires requirement requirements must exist exists exist exists""".split())

# Light normalisation so "restroom", "washroom" and "comfort room" meet the same KB words.
SYNONYMS = {
    "restroom": "toilet", "washroom": "toilet", "bathroom": "toilet", "cr": "toilet", "comfort": "toilet",
    "lift": "elevator", "slope": "gradient", "incline": "gradient", "steepness": "gradient",
    "wheelchairs": "wheelchair", "doorway": "door", "entry": "entrance", "wide": "width",
    "senior": "elderly", "seniors": "elderly", "older": "elderly",
    "vision": "visual", "blind": "visual", "sight": "visual", "deaf": "hearing",
    "pwd": "disability", "handicapped": "disability", "disabled": "disability",
}

# Words that show a question is about accessibility even if the KB has no answer.
DOMAIN_WORDS = set("""access accessible accessibility disability disabilities pwd wheelchair ramp elevator toilet
restroom door blind deaf hearing visual elderly senior mobility barrier handrail parking braille tactile
sidewalk walkway entrance stairs inclusive""".split())

MIN_SCORE = 2.0      # below this the best chunk is treated as "not relevant"


def stem(word):
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text):
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in STOPWORDS:
            continue
        w = SYNONYMS.get(w, w)
        w = SYNONYMS.get(stem(w), stem(w))
        out.append(w)
    return out


def is_domain_question(text):
    return any(t in DOMAIN_WORDS or SYNONYMS.get(t) in DOMAIN_WORDS for t in tokenize(text)) or \
        any(w in DOMAIN_WORDS for w in re.findall(r"[a-z]+", text.lower()))


class KnowledgeBase:
    def __init__(self, path=KB_PATH):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.meta = data.get("_meta", {})
        self.chunks = data["chunks"]
        self._docs = []
        for c in self.chunks:
            tokens = tokenize(c["title"]) * 2 + tokenize(c["keywords"]) + tokenize(c["text"])
            self._docs.append(Counter(tokens))
        self._lengths = [sum(d.values()) for d in self._docs]
        self._avg = sum(self._lengths) / len(self._lengths)
        df = Counter()
        for d in self._docs:
            df.update(d.keys())
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query, k=3):
        """Return up to k chunks as dicts with 'score' and 'matched' terms, best first."""
        q_tokens = list(dict.fromkeys(tokenize(query)))
        k1, b = 1.5, 0.75
        scored = []
        for i, doc in enumerate(self._docs):
            score, matched = 0.0, []
            for t in q_tokens:
                tf = doc.get(t, 0)
                if not tf:
                    continue
                norm = tf * (k1 + 1) / (tf + k1 * (1 - b + b * self._lengths[i] / self._avg))
                score += self._idf.get(t, 0) * norm
                matched.append(t)
            if score > 0:
                scored.append({**self.chunks[i], "score": round(score, 3), "matched": matched})
        scored.sort(key=lambda c: c["score"], reverse=True)
        return scored[:k]

    def relevant(self, query, k=2):
        """Chunks that clear the relevance bar (empty list = not enough information)."""
        hits = self.search(query, k=k + 1)
        if not hits or hits[0]["score"] < MIN_SCORE:
            return []
        # Questions with no accessibility vocabulary must match at least two distinct
        # words, so a stray word such as "weather" or "room" does not trigger an answer.
        if not is_domain_question(query) and len(hits[0]["matched"]) < 2:
            return []
        top = hits[0]["score"]
        return [h for h in hits if h["score"] >= max(MIN_SCORE, 0.85 * top)][:k]


_kb = None


def get_kb():
    global _kb
    if _kb is None:
        _kb = KnowledgeBase()
    return _kb
