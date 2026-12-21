"""The chatbot's tools. Each tool is a plain function returning a JSON-safe dict,
plus an OpenAI-style schema so an LLM can choose and call it.

Limits quoted here come from the 2024 Revised IRR of BP 344 (NCDA). The tools
never certify a place: they compare numbers the user measured with the written
minimums and say so.
"""
from .directory import search_places
from .knowledge import get_kb

UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}
DISCLAIMER = "This compares your numbers with the written minimums only; it is not an inspection or certification."


def _to_mm(value, unit):
    unit = (unit or "").lower()
    if unit not in UNIT_MM:
        raise ValueError("unit must be one of mm, cm, m, in, ft")
    value = float(value)
    if value < 0:
        raise ValueError("measurements cannot be negative")
    return value * UNIT_MM[unit]


def _fmt_mm(mm):
    return f"{mm / 1000:.2f} m" if mm >= 1000 else f"{mm:.0f} mm"


# --- Tool 1: ramp checker -----------------------------------------------------
def check_ramp(rise=None, length=None, unit="cm", ratio=None, percent=None, clear_width=None,
               rise_unit=None, length_unit=None, width_unit=None):
    """Check a ramp's gradient (and optionally clear width) against the 2024 IRR.
    Give rise + length (horizontal), or a stated ratio (the N in 1:N), or a percent.
    `unit` is the default unit; rise_unit / length_unit / width_unit override it per value."""
    try:
        if rise is not None and length is not None:
            rise_mm, run_mm = _to_mm(rise, rise_unit or unit), _to_mm(length, length_unit or unit)
            if run_mm == 0:
                return {"ok": False, "error": "The ramp length cannot be zero."}
            slope = rise_mm / run_mm
        elif ratio is not None:
            if float(ratio) <= 0:
                return {"ok": False, "error": "The ratio must be greater than zero (for example 1:12 or 1:20)."}
            slope, rise_mm, run_mm = 1 / float(ratio), None, None
        elif percent is not None:
            if float(percent) <= 0:
                return {"ok": False, "error": "The percent slope must be greater than zero."}
            slope, rise_mm, run_mm = float(percent) / 100, None, None
        else:
            return {"ok": False, "error": "I need the ramp's rise (height) and length, or a stated slope such as 1:12 or 5%."}
        width_mm = _to_mm(clear_width, width_unit or unit) if clear_width is not None else None
    except (TypeError, ValueError) as e:
        return {"ok": False, "error": f"I could not read those measurements ({e})."}

    if slope == 0:
        return {"ok": False, "error": "A rise of zero means the surface is level, not a ramp."}
    n = 1 / slope
    notes = []
    if slope <= 1 / 20:
        verdict, msg = "within_standard", "meets the 1:20 gradient standard"
    elif slope <= 1 / 15:
        if run_mm is not None and run_mm <= 10500 and rise_mm <= 700:
            verdict, msg = "within_1_15_row", ("is steeper than 1:20 but falls inside the 1:15 row of the IRR ramp table "
                                              "(maximum length 10.50 m and maximum rise 700 mm)")
        elif run_mm is None:
            verdict, msg = "needs_length_check", ("is between 1:20 and 1:15; that is only allowed by the IRR table if the ramp is no longer than "
                                                  "10.50 m and rises no more than 700 mm, which I cannot check without your measurements")
        else:
            verdict, msg = "exceeds_1_15_row", ("is steeper than 1:20 and is outside the 1:15 row of the IRR ramp table "
                                                "(maximum length 10.50 m and maximum rise 700 mm)")
    else:
        verdict, msg = "steeper_than_limit", "is steeper than the 1:15 limit in the IRR ramp table"
    if rise_mm is not None and rise_mm > 170:
        notes.append("Because the change in level is more than 170 mm, handrails are required on both sides (at 700 mm and 900 mm).")
    if run_mm is not None and run_mm > 15000 and slope <= 1 / 20:
        notes.append("A landing is needed at 15 m intervals on a 1:20 ramp.")
    if width_mm is not None:
        if width_mm < 1200:
            notes.append(f"The clear width of {_fmt_mm(width_mm)} is below the 1,200 mm minimum.")
        else:
            notes.append(f"The clear width of {_fmt_mm(width_mm)} meets the 1,200 mm minimum.")
    notes.append("Not checked: landings, edges, tactile strips and surface. Older sources quote 1:12; the 2024 revised IRR is the current reference.")
    return {"ok": True, "gradient_ratio": f"1:{n:.1f}".replace(".0", ""), "gradient_percent": round(slope * 100, 1),
            "verdict": verdict, "message": f"A gradient of 1:{n:.1f} ({slope * 100:.1f}%) {msg}.".replace(".0 (", " ("),
            "notes": notes, "disclaimer": DISCLAIMER, "source": "2024 Revised IRR of BP 344, A.1 Accessible Ramps"}


# --- Tool 2: door clearance checker -----------------------------------------------
def check_door_width(clear_width, unit="cm"):
    """Compare a door's measured clear width with the 2024 IRR minimum (900 mm)."""
    try:
        width_mm = _to_mm(clear_width, unit)
    except (TypeError, ValueError) as e:
        return {"ok": False, "error": f"I could not read that measurement ({e})."}
    if width_mm == 0:
        return {"ok": False, "error": "A clear width of zero is not a usable opening."}
    if width_mm >= 900:
        verdict, msg = "meets_minimum", f"A clear width of {_fmt_mm(width_mm)} meets the 900 mm minimum for doors."
    else:
        verdict, msg = "below_minimum", (f"A clear width of {_fmt_mm(width_mm)} is {900 - width_mm:.0f} mm below the 900 mm minimum for doors.")
    notes = ["Measure the clear opening with the door open at 90 degrees, from the face of the door to the jamb or stop.",
             "Not checked: the 1,800 x 1,800 mm level space beside the door, threshold height (max 12 mm), handle type and opening force.",
             "Older sources quote an 800 mm minimum; the 2024 revised IRR uses 900 mm."]
    return {"ok": True, "verdict": verdict, "message": msg, "notes": notes, "disclaimer": DISCLAIMER,
            "source": "2024 Revised IRR of BP 344, C.2 Doors"}


# --- Tool 3: directory lookup ---------------------------------------------------------
def find_places(query="", category="", feature="", features_any=None, location=""):
    """Search the directory of real places in Cagayan de Oro. Accessibility features are listed
    only after on-site verification, so most listings currently have none recorded."""
    places = search_places(q=query, category=category, feature=feature,
                           features_any=features_any, location=location)
    note = ("These are real places, but their accessibility features have not been verified yet unless a listing shows them. "
            "Contact the venue and confirm details before visiting.")
    wanted = feature or (", ".join(features_any) if features_any else "")
    if not places:
        where = f" for '{location}'" if location else ""
        if wanted and not location:
            others = search_places(q=query, category=category, location=location)
            if others:
                return {"ok": True, "count": 0, "places": [], "listed_without_feature": len(others), "places_without_feature": others,
                        "message": (f"{len(others)} place{'s' if len(others) != 1 else ''} match your other filters, but none has a verified "
                                    f"'{wanted}' feature recorded. Features are only listed after someone has checked them on site."),
                        "disclaimer": note}
        return {"ok": True, "count": 0, "places": [],
                "message": f"No directory listings matched{where}. The directory currently covers four places in Cagayan de Oro.",
                "disclaimer": note}
    return {"ok": True, "count": len(places), "places": places,
            "message": f"{len(places)} listing{'s' if len(places) != 1 else ''} found.", "disclaimer": note}


# --- Tool 4: visit checklist ----------------------------------------------------------
BASE_ITEMS = [
    "Ask for a step-free route from the drop-off point or accessible parking to the room or service you need.",
    "Ask whether every elevator on that route is working today (and whether there is a backup).",
    "Ask for the clear width of the doors you will pass (2024 IRR minimum: 900 mm).",
    "Ask where the accessible restroom is and whether it has grab bars and room to turn (1,800 x 1,800 mm).",
    "Write down the date and the name of the person you spoke to, because conditions change.",
]
NEED_ITEMS = {
    "wheelchair": ["Ask about ramp gradient and width (2024 IRR: 1:20 standard, 1,200 mm minimum width).",
                   "Ask for counters with a lowered section (750 mm) and aisles at least 1,500 mm wide."],
    "walking aid": ["Ask about seating and rest areas along the route (benches at most 30 m apart).",
                    "Ask about handrails on stairs and ramps (at 900 mm and 700 mm) and slip-resistant floors."],
    "visual": ["Ask about tactile paths, Braille or raised-letter signs, and whether staff can offer guided assistance.",
               "Ask whether elevators announce floors by voice and whether menus or forms are available in large print."],
    "hearing": ["Ask whether there is an assistive listening system or a visual queue/ticket display at counters.",
                "Ask how staff communicate with deaf or hard-of-hearing visitors (writing, text, interpreter) and whether alarms are visual as well as audible."],
    "elderly": ["Ask about priority seating (2024 IRR: at least 5% of waiting seats) and priority lanes.",
                "Ask how far the walk is from the entrance to where you need to be."],
    "sensory": ["Ask when the venue is quietest and whether there is a quiet or sensory room.",
                "Ask about bright lighting, loud announcements and crowding."],
}
VENUE_ITEMS = {
    "restaurant": ["Ask whether there is an accessible table with knee space (10% of fixed tables should be accessible) and a clear 900 mm route to it."],
    "hospital": ["Ask where the accessible drop-off is, whether wheelchairs can be borrowed, and if hearing or interpreter support is available for consultations."],
    "school": ["Ask about elevators or ramps to classrooms on upper floors and the nearest accessible restroom to your classroom."],
    "mall": ["Ask where accessible parking is (4,000 x 5,000 mm slots nearest the entrance) and which elevators serve the floors you need."],
    "hotel": ["Ask for an accessible room (2% of rooms should be) and check bathroom turning space, bed height (max 500 mm) and visual/vibrating alarms."],
    "government": ["Ask whether there is a priority lane and whether the service you need is on the ground floor."],
    "transport": ["Ask about level boarding or ramps to the vehicle and the width of fare gates (at least 900 mm)."],
}
VENUE_ALIASES = {"restaurant": ["restaurant", "cafe", "eatery", "food court", "dining"],
                 "hospital": ["hospital", "clinic", "health center", "health centre", "doctor"],
                 "school": ["school", "university", "college", "library", "campus"],
                 "mall": ["mall", "shopping", "market", "store", "supermarket"],
                 "hotel": ["hotel", "resort", "dorm", "lodging", "apartelle"],
                 "government": ["government", "city hall", "office", "barangay", "municipal"],
                 "transport": ["terminal", "station", "airport", "bus", "port", "train"]}


def detect_venue_type(text):
    t = (text or "").lower()
    for venue, words in VENUE_ALIASES.items():
        if any(w in t for w in words):
            return venue
    return None


def build_visit_checklist(needs=None, venue_type=None):
    """Build a list of questions to ask a venue, tailored to stated needs and venue type."""
    needs = [n for n in (needs or []) if n in NEED_ITEMS]
    venue = (venue_type or "").lower() or None
    if venue and venue not in VENUE_ITEMS:
        venue = detect_venue_type(venue)
    items = list(BASE_ITEMS)
    for n in needs:
        items += NEED_ITEMS[n]
    if venue:
        items += VENUE_ITEMS[venue]
    return {"ok": True, "needs": needs, "venue_type": venue, "items": items,
            "message": f"Checklist with {len(items)} items" + (f" for {', '.join(needs)}" if needs else "") +
                       (f" at a {venue}" if venue else "") + ".",
            "disclaimer": "General guidance written by the AccessAble team. Confirm everything with the venue."}


# --- Tool 5 (for the LLM path): knowledge-base search ------------------------------------
def search_knowledge(query):
    hits = get_kb().relevant(query or "", k=3)
    if not hits:
        return {"ok": True, "found": False, "message": "No relevant passage in the knowledge base. Say you do not have enough information.", "passages": []}
    return {"ok": True, "found": True, "passages": [{"id": h["id"], "title": h["title"], "source": h["source"],
                                                       "type": h["type"], "text": h["text"]} for h in hits]}


TOOLS = {"check_ramp": check_ramp, "check_door_width": check_door_width, "find_places": find_places,
         "build_visit_checklist": build_visit_checklist, "search_knowledge": search_knowledge}

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "check_ramp",
        "description": "Check a ramp's slope (and optionally clear width) against the 2024 BP 344 IRR. Use when the user gives ramp measurements or a slope.",
        "parameters": {"type": "object", "properties": {
            "rise": {"type": "number", "description": "Vertical height of the ramp"},
            "length": {"type": "number", "description": "Horizontal length of the ramp"},
            "unit": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"], "description": "Unit for rise, length and clear_width"},
            "ratio": {"type": "number", "description": "N in a stated slope 1:N"},
            "percent": {"type": "number", "description": "A stated slope in percent"},
            "clear_width": {"type": "number", "description": "Clear width of the ramp"},
            "rise_unit": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"], "description": "Overrides unit for rise"},
            "length_unit": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"], "description": "Overrides unit for length"},
            "width_unit": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"], "description": "Overrides unit for clear_width"}}}}},
    {"type": "function", "function": {
        "name": "check_door_width",
        "description": "Compare a measured door clear width with the 2024 BP 344 IRR minimum.",
        "parameters": {"type": "object", "properties": {
            "clear_width": {"type": "number"}, "unit": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"]}},
            "required": ["clear_width", "unit"]}}},
    {"type": "function", "function": {
        "name": "find_places",
        "description": "Search the directory of real places in Cagayan de Oro by text, category or verified feature. Features are listed only after on-site verification.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"},
            "category": {"type": "string", "enum": ["", "Healthcare", "Education", "Government", "Shopping"]},
            "feature": {"type": "string", "description": "Substring of a feature such as ramp, elevator, parking, restroom, step-free"},
            "location": {"type": "string", "description": "City or area the user asked about"}}}}},
    {"type": "function", "function": {
        "name": "build_visit_checklist",
        "description": "Build a list of questions to ask a venue before visiting, tailored to the user's needs and the venue type.",
        "parameters": {"type": "object", "properties": {
            "needs": {"type": "array", "items": {"type": "string", "enum": ["wheelchair", "walking aid", "visual", "hearing", "elderly", "sensory"]}},
            "venue_type": {"type": "string", "enum": ["restaurant", "hospital", "school", "mall", "hotel", "government", "transport"]}}}}},
    {"type": "function", "function": {
        "name": "search_knowledge",
        "description": "Search the accessibility knowledge base (2024 BP 344 IRR summaries and guidance). Use for any factual accessibility question before answering.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
]


def run_tool(name, args):
    """Call a tool by name with model- or user-supplied arguments. Never raises."""
    fn = TOOLS.get(name)
    if fn is None:
        return {"ok": False, "error": f"Unknown tool '{name}'."}
    if not isinstance(args, dict):
        return {"ok": False, "error": "Tool arguments must be an object."}
    try:
        return fn(**args)
    except TypeError as e:
        return {"ok": False, "error": f"Invalid arguments for {name}: {e}"}
    except Exception as e:  # a tool must never crash the chat
        return {"ok": False, "error": f"{name} failed: {type(e).__name__}"}
