"""AccessAble's workflow: guardrails -> memory -> decide -> retrieve or call a tool -> answer.

Two modes share the same tools, knowledge base, memory and guardrails:
  * LLM mode (LLM_API_KEY, LLM_BASE_URL, LLM_MODEL set): the model decides which tool to call
    in a loop of at most MAX_STEPS rounds, then writes the answer.
  * Offline mode (default, and the fallback if the LLM call fails): a deterministic router makes
    the same decisions with rules, and answers are assembled from retrieved text and tool results.
Every reply carries a `trace` that lists the steps taken, which the interface can show.
"""
import json
import logging
import re

from . import guardrails as G
from . import llm as LLM
from . import tools as T
from .knowledge import get_kb, is_domain_question
from .memory import MEMORY, is_statement_only
from .prompts import SYSTEM_PROMPT

log = logging.getLogger("accessable.agent")
MAX_STEPS = 4

# ---- Parsing helpers (offline router) -----------------------------------------------
UNIT_NORM = {"mm": "mm", "millimeter": "mm", "millimeters": "mm", "millimetre": "mm", "millimetres": "mm",
             "cm": "cm", "centimeter": "cm", "centimeters": "cm", "centimetre": "cm", "centimetres": "cm",
             "m": "m", "meter": "m", "meters": "m", "metre": "m", "metres": "m",
             "inch": "in", "inches": "in", "ft": "ft", "feet": "ft", "foot": "ft"}
MEASURE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(millimet(?:er|re)s?|mm|centimet(?:er|re)s?|cm|met(?:er|re)s?|m|inch(?:es)?|ft|feet|foot)\b", re.I)
RATIO_RE = re.compile(r"\b1\s*:\s*(\d+(?:\.\d+)?)\b")
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)", re.I)
RAMP_RE = re.compile(r"\bramps?\b", re.I)
DOOR_RE = re.compile(r"\b(doors?|doorways?)\b", re.I)
CHECKLIST_RE = re.compile(r"\b(checklist|prepare for (?:a|my|the) visit|plan (?:a|my|the) visit|questions to ask (?:the )?(?:venue|place|establishment|staff|manager))\b", re.I)
PLACE_NOUN = re.compile(r"\b(places?|librar(?:y|ies)|hospitals?|clinics?|health ?centers?|offices?|shopping|malls?|government|schools?|establishments?|venues?|directory|listings?)\b", re.I)
PLACE_VERB = re.compile(r"\b(find|search|look(?:ing)? for|show me|list|which|any|are there|is there|nearby|near me|recommend)\b", re.I)
FOLLOWUP_RE = re.compile(r"^\s*(and|also|what about|how about|what of|then|so)\b|\b(it|that|this|those|these|them|there|same)\b", re.I)
RECALL_RE = re.compile(r"\b(what do you (?:know|remember)|what did i (?:tell|say)|do you remember|what have i told)\b", re.I)
FORGET_RE = re.compile(r"\b(forget (?:everything|what i said|my details)|clear (?:my )?(?:memory|chat)|start over)\b", re.I)
GREETING_RE = re.compile(r"^\s*(hello|hi|hey|good (?:morning|afternoon|evening)|kumusta|musta)\b[\s!.,?]*(?:accessable)?[\s!.?]*$", re.I)
THANKS_RE = re.compile(r"^\s*(thanks|thank you|salamat|ok thanks|great,? thanks)[\s!.]*$", re.I)

CATEGORY_WORDS = [("Healthcare", r"hospital|clinic|health"), ("Education", r"librar|school|universit|college"),
                  ("Government", r"government|city hall|office|service office"), ("Shopping", r"shopping|mall|market")]
FEATURE_WORDS = [("ramp", r"\bramps?\b"), ("elevator", r"\b(elevators?|lifts?)\b"), ("parking", r"\bpark(?:ing)?\b"),
                 ("restroom", r"\b(restrooms?|toilets?)\b"), ("step-free", r"step[- ]?free"), ("priority", r"\bpriority\b")]
NEED_FEATURES = {"wheelchair": ["ramp", "step-free", "elevator", "restroom"], "walking aid": ["ramp", "step-free", "elevator"],
                 "elderly": ["priority", "step-free", "elevator"]}
CATEGORY_VENUE = {"Healthcare": "hospital", "Education": "school", "Government": "government",
                  "Shopping": "mall", "Transport": "transport"}
NEED_TIPS = {
    "wheelchair": "Because you mentioned using a wheelchair: check for a step-free route, door clear width (900 mm minimum) and restroom turning space (1,800 x 1,800 mm).",
    "walking aid": "Because you mentioned a walking aid: look for seating along the route, handrails and slip-resistant floors.",
    "visual": "Because you mentioned visual needs: ask about tactile paths, Braille or raised-letter signs and voice-announcing elevators.",
    "hearing": "Because you mentioned hearing needs: ask about assistive listening systems, visual queue displays and visual alarms.",
    "elderly": "Because you mentioned an older adult: look for priority seating, rest benches and short walking distances.",
    "sensory": "Because you mentioned sensory needs: ask about quiet hours or a sensory room.",
}
TOPIC_NEED = {"toilets": ["wheelchair"], "doors": ["wheelchair"], "entrances": ["wheelchair", "walking aid"],
              "ramp-standard": ["wheelchair"], "elevators": ["wheelchair", "visual"], "parking": ["wheelchair"],
              "visual-disability": ["visual"], "hearing-disability": ["hearing"], "waiting-rest": ["elderly"],
              "sensory-cognitive": ["sensory"], "signage-tactile": ["visual"]}


def _norm_unit(u):
    return UNIT_NORM.get(u.lower(), u.lower())


def parse_measurements(text):
    """Find numbers with units and label each as rise, length, width or None."""
    found = []
    for m in MEASURE_RE.finditer(text):
        after = text[m.end(): m.end() + 24].lower()
        before = text[max(0, m.start() - 24): m.start()].lower()
        label = None
        # Words right after the number decide first ("6 m length"); words before it are a fallback.
        if re.match(r"\s*(?:of )?(?:rise|high|tall|height|elevation)", after):
            label = "rise"
        elif re.match(r"\s*(?:of )?(?:long|length|run)", after):
            label = "length"
        elif re.match(r"\s*(?:of )?(?:wide|width|clear)", after):
            label = "width"
        elif re.search(r"(?:rise|rises|height|elevation)\D{0,8}$", before):
            label = "rise"
        elif re.search(r"(?:length|run|long|over|across|along|spanning)\D{0,4}$", before):
            label = "length"
        elif re.search(r"(?:width|wide)\D{0,8}$", before):
            label = "width"
        found.append({"value": float(m.group(1)), "unit": _norm_unit(m.group(2)), "label": label})
    return found


def _mm(item):
    return item["value"] * T.UNIT_MM[item["unit"]]


def ramp_args_from_text(text):
    """Return (args, assumptions) for check_ramp, or (None, []) if the text lacks enough numbers."""
    assumptions = []
    ratio = RATIO_RE.search(text)
    meas = parse_measurements(text)
    rise = next((x for x in meas if x["label"] == "rise"), None)
    length = next((x for x in meas if x["label"] == "length"), None)
    width = next((x for x in meas if x["label"] == "width"), None)
    rest = [x for x in meas if x["label"] is None]
    if rise and not length and rest:
        length = rest.pop(0)
    elif length and not rise and rest:
        rise = rest.pop(0)
    elif not rise and not length and len(rest) >= 2:
        a, b = sorted(rest[:2], key=_mm)
        rise, length = a, b
        assumptions.append(f"I assumed {a['value']:g} {a['unit']} is the rise (height) and {b['value']:g} {b['unit']} is the length.")
    args = {}
    if rise and length:
        args.update(rise=rise["value"], rise_unit=rise["unit"], length=length["value"], length_unit=length["unit"])
    elif ratio:
        args["ratio"] = float(ratio.group(1))
    elif PERCENT_RE.search(text):
        args["percent"] = float(PERCENT_RE.search(text).group(1))
    if width:
        args.update(clear_width=width["value"], width_unit=width["unit"])
    if not any(k in args for k in ("rise", "ratio", "percent")):
        return None, []
    return args, assumptions


def door_args_from_text(text):
    meas = parse_measurements(text)
    if not meas:
        return None
    pick = next((x for x in meas if x["label"] == "width"), meas[0])
    return {"clear_width": pick["value"], "unit": pick["unit"]}


def detect_category(text):
    for cat, pattern in CATEGORY_WORDS:
        if re.search(pattern, text, re.I):
            return cat
    return ""


def detect_feature(text):
    for feat, pattern in FEATURE_WORDS:
        if re.search(pattern, text, re.I):
            return feat
    return ""


def detect_location(text):
    m = re.search(r"\b(?:in|near|around|at)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)", text)
    if m and m.group(1).lower() not in {"the", "sample", "i", "it"}:
        return m.group(1)
    return ""


def needs_in_text(text):
    from .memory import extract_profile_updates
    return extract_profile_updates(text)["needs"]


# ---- Result and reply assembly ------------------------------------------------------------
def make_result(reply, action, mode="offline", tools=None, sources=None, used_memory=False, trace=None):
    return {"reply": G.scrub_output(reply), "action": action, "mode": mode, "tools_used": tools or [],
            "sources": sources or [], "used_memory": used_memory, "trace": trace or []}


def source_info(hit):
    return {"id": hit["id"], "title": hit["title"], "source": hit["source"], "type": hit["type"]}


def personalise(hits, profile):
    """One short memory-based tip, if the topic fits a need the user told us about."""
    for h in hits:
        for need in TOPIC_NEED.get(h["id"], []):
            if need in profile["needs"]:
                return NEED_TIPS[need]
    return ""


def compose_knowledge(hits, profile):
    parts = ["Here is what I found in my accessibility knowledge base:"]
    for h in hits:
        tag = h["source"] if h["type"] == "real-paraphrased" else h["source"] + " [synthetic guidance, not an official standard]"
        parts.append(f"{h['title']}\n{h['text']}\n(Source: {tag})")
    tip = personalise(hits, profile)
    if tip:
        parts.append(tip)
    parts.append("General information only. Confirm details with the venue or the local building official.")
    return "\n\n".join(parts)


def compose_ramp(result, assumptions):
    lines = [result["message"]] + assumptions + result["notes"] + [result["disclaimer"]]
    return "\n".join(lines)


def compose_door(result):
    return "\n".join([result["message"]] + result["notes"] + [result["disclaimer"]])


def compose_places(result, memory_note):
    lines = []
    if memory_note:
        lines.append(memory_note)
    lines.append(result["message"])
    if result.get("places_without_feature"):
        lines.append("Places in the directory (accessibility features not yet verified):")
    for p in result["places"] or result.get("places_without_feature", []):
        feats = ", ".join(p["features"]) if p["features"] else "accessibility features not yet verified"
        lines.append(f"- {p['name']} ({p['category']}), {p['address']}: {feats}")
    lines.append(result["disclaimer"])
    return "\n".join(lines)


def compose_checklist(result):
    lines = [result["message"]]
    lines += [f"{i}. {item}" for i, item in enumerate(result["items"], 1)]
    lines.append(result["disclaimer"])
    return "\n".join(lines)


def fallback_reply(text):
    if is_domain_question(text):
        return ("I don't have enough information in my knowledge base to answer that, and I don't want to guess. "
                "For specifics, please contact the venue, the local building official, or the National Council on Disability Affairs (NCDA). "
                "I can help with ramps, doors, restrooms, parking, elevators, signs, and planning a visit.")
    return ("That's outside what I can help with. I'm AccessAble, an accessibility information assistant. "
            "Ask me about ramps, doors, restrooms, parking, elevators, signage, or planning an accessible visit, "
            "or try the ramp and door checkers with your measurements.")


# ---- Offline router -------------------------------------------------------------------------
def offline_answer(sid, text, profile, trace):
    kb = get_kb()
    tools_used = []

    if FORGET_RE.search(text):
        MEMORY.clear(sid)
        trace.append("route: clear conversation memory")
        return make_result("Done. I've cleared what I remembered from this conversation.", "memory_cleared", trace=trace)

    if RECALL_RE.search(text):
        trace.append("route: recall memory")
        bits = []
        if profile["needs"]:
            bits.append("you mentioned these needs: " + ", ".join(profile["needs"]))
        if profile["category"]:
            bits.append("you're interested in " + profile["category"].lower() + " places")
        if profile["topics"]:
            bits.append("we talked about: " + "; ".join(profile["topics"]))
        reply = ("So far in this conversation, " + "; ".join(bits) + ".") if bits else \
                "I haven't saved anything about you yet. I only remember what you tell me during this conversation."
        return make_result(reply, "memory_recall", used_memory=bool(bits), trace=trace)

    if GREETING_RE.match(text):
        trace.append("route: greeting")
        return make_result("Hello! I'm AccessAble. Ask me about ramps, doors, restrooms, parking, or planning an accessible visit, "
                           "or give me a ramp or door measurement to check.", "greeting", trace=trace)
    if THANKS_RE.match(text):
        trace.append("route: thanks")
        return make_result("You're welcome! Ask me anything else about accessibility.", "greeting", trace=trace)

    # A sentence that only shares information ("I use a wheelchair.") is remembered, not searched.
    new_needs = [n for n in profile.get("_new", []) if n in NEED_TIPS]
    if new_needs and is_statement_only(text):
        trace.append("route: statement saved to memory")
        return make_result("Thanks, I'll keep that in mind for this conversation: " + ", ".join(new_needs) +
                           ". Ask me about a place or feature and I'll tailor my answer.", "memory_saved",
                           used_memory=True, trace=trace)

    # Tool: ramp checker
    if RAMP_RE.search(text):
        args, assumptions = ramp_args_from_text(text)
        if args:
            trace.append("route: ramp measurements found -> tool check_ramp")
            res = T.run_tool("check_ramp", args)
            tools_used.append({"name": "check_ramp", "args": args, "ok": res.get("ok", False)})
            trace.append("tool result: " + ("ok" if res.get("ok") else "error: " + res.get("error", "")))
            if res.get("ok"):
                return make_result(compose_ramp(res, assumptions), "tool", tools=tools_used, trace=trace)
            return make_result(res["error"] + " Please give the ramp's rise (height) and length, for example "
                               "'30 cm rise over 6 m length'.", "tool_error", tools=tools_used, trace=trace)

    # Tool: door checker
    if DOOR_RE.search(text):
        args = door_args_from_text(text)
        if args:
            trace.append("route: door measurement found -> tool check_door_width")
            res = T.run_tool("check_door_width", args)
            tools_used.append({"name": "check_door_width", "args": args, "ok": res.get("ok", False)})
            trace.append("tool result: " + ("ok" if res.get("ok") else "error: " + res.get("error", "")))
            if res.get("ok"):
                return make_result(compose_door(res), "tool", tools=tools_used, trace=trace)
            return make_result(res["error"], "tool_error", tools=tools_used, trace=trace)

    # Tool: visit checklist
    if CHECKLIST_RE.search(text):
        needs = list(dict.fromkeys(needs_in_text(text) + profile["needs"]))
        venue = T.detect_venue_type(text) or CATEGORY_VENUE.get(profile["category"] or "")
        args = {"needs": needs, "venue_type": venue}
        trace.append("route: checklist request -> tool build_visit_checklist" + (" (using remembered needs)" if profile["needs"] else ""))
        res = T.run_tool("build_visit_checklist", {k: v for k, v in args.items() if v})
        tools_used.append({"name": "build_visit_checklist", "args": args, "ok": res.get("ok", False)})
        return make_result(compose_checklist(res), "tool", tools=tools_used,
                           used_memory=bool(profile["needs"]), trace=trace)

    # Tool: directory finder
    if PLACE_NOUN.search(text) and PLACE_VERB.search(text) and not re.search(r"\b(what|how) (makes?|should|do|does)\b", text, re.I):
        category = detect_category(text) or (profile["category"] or "")
        category_from_memory = bool(category) and not detect_category(text)
        feature = detect_feature(text)
        location = detect_location(text)
        features_any, memory_note = None, ""
        if not feature:
            for need in profile["needs"]:
                if need in NEED_FEATURES:
                    features_any = NEED_FEATURES[need]
                    memory_note = (f"Using what you told me earlier ({need}), I looked for places with a verified: "
                                   + ", ".join(features_any) + ".")
                    break
        if category_from_memory:
            memory_note = (memory_note + " " if memory_note else "") + f"I'm also limiting results to the {category} category you mentioned earlier."
        args = {"category": category, "feature": feature, "location": location, "features_any": features_any}
        trace.append("route: directory request -> tool find_places" + (" (filtered by remembered needs)" if features_any else ""))
        res = T.run_tool("find_places", {k: v for k, v in args.items() if v})
        tools_used.append({"name": "find_places", "args": {k: v for k, v in args.items() if v}, "ok": res.get("ok", False)})
        trace.append(f"tool result: {res.get('count', 0)} place(s)")
        return make_result(compose_places(res, memory_note), "tool", tools=tools_used,
                           used_memory=bool(features_any) or category_from_memory, trace=trace)

    # Knowledge base (RAG)
    hits = kb.relevant(text)
    used_memory = False
    if not hits and (RAMP_RE.search(text) or DOOR_RE.search(text)):
        # A ramp or door question without numbers: retrieve the standard and ask for measurements.
        hits = kb.relevant("ramp width gradient" if RAMP_RE.search(text) else "door width")
        if hits:
            trace.append("route: ramp/door question without measurements -> retrieve")
    if not hits and profile["topics"] and len(text.split()) <= 8 and FOLLOWUP_RE.search(text):
        from .knowledge import tokenize
        own = set(tokenize(text))
        expanded = kb.relevant(profile["topics"][-1] + " " + text)
        hits = [h for h in expanded if own & set(h["matched"])]
        used_memory = bool(hits)
        if hits:
            trace.append("memory: follow-up expanded with earlier topic '" + profile["topics"][-1] + "'")
    if hits:
        trace.append("route: retrieve -> " + ", ".join(f"{h['id']} ({h['score']})" for h in hits))
        MEMORY.add_topic(sid, hits[0]["title"])
        reply = compose_knowledge(hits, profile)
        # A ramp question without numbers: offer the tool.
        action = "retrieve"
        if hits[0]["id"].startswith("ramp") and RAMP_RE.search(text):
            reply += "\n\nIf you tell me the ramp's rise (height) and length, I can check its slope. For example: '30 cm rise over 6 m length'."
            action = "clarify"
            trace.append("decision: ramp question without measurements -> retrieve and ask for numbers")
        used_memory = used_memory or bool(personalise(hits, profile))
        return make_result(reply, action, sources=[source_info(h) for h in hits], used_memory=used_memory, trace=trace)

    in_scope = is_domain_question(text)
    trace.append("route: nothing relevant found -> " + ("not enough information" if in_scope else "out of scope"))
    return make_result(fallback_reply(text), "no_info" if in_scope else "out_of_scope", trace=trace)


# ---- LLM mode ------------------------------------------------------------------------------------
def memory_context(profile):
    bits = []
    if profile["needs"]:
        bits.append("needs mentioned: " + ", ".join(profile["needs"]))
    if profile["category"]:
        bits.append("interested in " + profile["category"].lower() + " places")
    if profile["topics"]:
        bits.append("recent topics: " + "; ".join(profile["topics"]))
    return "\n\nKNOWN ABOUT THIS PERSON (from this conversation only): " + ("; ".join(bits) if bits else "nothing yet")


def llm_answer(sid, text, profile, trace):
    kb = get_kb()
    messages = [{"role": "system", "content": SYSTEM_PROMPT + memory_context(profile)}]
    messages += [t for t in MEMORY.history(sid)[-8:]]
    messages.append({"role": "user", "content": text})
    used, source_ids, reply = [], [], ""
    for step in range(MAX_STEPS):
        msg = LLM.complete(messages, T.TOOL_SCHEMAS)
        calls = msg.get("tool_calls") or []
        if not calls:
            reply = (msg.get("content") or "").strip()
            break
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            result = T.run_tool(name, args)
            used.append({"name": name, "args": args, "ok": result.get("ok", False)})
            trace.append(f"llm step {step + 1}: tool {name} -> " + ("ok" if result.get("ok") else "error"))
            if name == "search_knowledge":
                source_ids += [p["id"] for p in result.get("passages", [])]
            messages.append({"role": "tool", "tool_call_id": call.get("id", name),
                             "content": json.dumps(result)[:6000]})
    else:
        reply = ""
    if not reply:
        raise LLM.LLMError("empty reply")
    by_id = {c["id"]: c for c in kb.chunks}
    sources = [source_info(by_id[i]) for i in dict.fromkeys(source_ids) if i in by_id]
    if sources:
        MEMORY.add_topic(sid, sources[0]["title"])
    return make_result(reply, "llm", mode="llm", tools=used, sources=sources,
                       used_memory=bool(profile["needs"] or profile["category"]), trace=trace)


# ---- Entry point ---------------------------------------------------------------------------------------
def respond(sid, message):
    text = G.sanitize(message)
    if not text:
        return make_result("Please type a question.", "empty")
    trace = []
    guard = G.check_input(text)
    if guard:
        trace.append(f"guardrail: {guard.reason} -> {guard.action}")
        MEMORY.add_turn(sid, "user", "[message blocked by guardrail]")
        MEMORY.add_turn(sid, "assistant", guard.reply)
        res = make_result(guard.reply, guard.action, trace=trace)
        res["memory"] = MEMORY.profile(sid)
        return res
    trace.append("guardrail: passed")
    new = MEMORY.update_profile(sid, text)
    if new:
        trace.append("memory: saved " + ", ".join(new))
    profile = MEMORY.profile(sid)
    profile["_new"] = new

    result = None
    if LLM.enabled():
        try:
            result = llm_answer(sid, text, profile, trace)
        except Exception as e:   # network error, bad response, empty reply...
            log.warning("LLM unavailable (%s); using offline router", type(e).__name__)
            trace.append("llm unavailable -> offline router")
            result = None
    if result is None:
        result = offline_answer(sid, text, profile, trace)
    MEMORY.add_turn(sid, "user", text)
    MEMORY.add_turn(sid, "assistant", result["reply"])
    result["memory"] = MEMORY.profile(sid)
    return result
