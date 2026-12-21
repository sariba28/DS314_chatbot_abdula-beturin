"""Sample accessibility directory (FICTIONAL demonstration records).

Replace with locally verified establishments before public use. The same data
feeds the web directory (/api/places) and the chatbot's find_places tool.
"""

PLACES = [
 {"name":"Sample Community Health Center","category":"Healthcare","address":"Demo address — replace with verified address","features":["Step-free entrance","Priority seating","Accessible restroom"],"notes":"Fictional demonstration record. Contact the venue to confirm current conditions."},
 {"name":"Sample Public Library","category":"Education","address":"Demo address — replace with verified address","features":["Ramp access","Wide entrance","Ground-floor service desk"],"notes":"Fictional demonstration record. Confirm routes and facilities before visiting."},
 {"name":"Sample City Service Office","category":"Government","address":"Demo address — replace with verified address","features":["Priority service lane","Ramp access"],"notes":"Fictional demonstration record. Assistance availability may vary."},
 {"name":"Sample Community Shopping Center","category":"Shopping","address":"Demo address — replace with verified address","features":["Elevator","Accessible parking","Wheelchair-accessible restroom"],"notes":"Fictional demonstration record. Confirm elevators and facilities are operational."},
]


def search_places(q="", category="", feature="", features_any=None, location=""):
    """Filter PLACES. `feature` is one substring; `features_any` is a list where
    any match is enough. Free text searches name, category, address and features
    (not the notes, which repeat the same demo sentences in every record)."""
    q, category, feature = q.strip().lower(), category.strip().lower(), feature.strip().lower()
    location = location.strip().lower()
    result = []
    for p in PLACES:
        text = " ".join([p["name"], p["category"], p["address"], " ".join(p["features"])]).lower()
        if q and q not in text:
            continue
        if category and category != p["category"].lower():
            continue
        if feature and not any(feature in f.lower() for f in p["features"]):
            continue
        if features_any and not any(a.lower() in f.lower() for a in features_any for f in p["features"]):
            continue
        if location and location not in p["address"].lower():
            continue
        result.append(p)
    return result
