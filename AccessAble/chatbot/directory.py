"""Accessibility directory of REAL places in Cagayan de Oro.

Names and addresses come from the venues' or city's own pages (see "source").
Accessibility features are left empty until someone verifies them on site; they are
never filled in from assumption. The same data feeds the web directory
(/api/places) and the chatbot's find_places tool.
"""

PLACES = [
 {"name":"Northern Mindanao Medical Center","category":"Healthcare","address":"Capitol Compound, Cagayan de Oro City, Misamis Oriental 9000","features":[],"verified":False,"verified_on":None,
  "source":"https://nmmc.doh.gov.ph/contact-us/","notes":"Real place; address from the hospital's website. Accessibility features have not been verified yet. Contact the venue before visiting."},
 {"name":"Xavier University Libraries","category":"Education","address":"Corrales Avenue, Cagayan de Oro City 9000","features":[],"verified":False,"verified_on":None,
  "source":"https://www.xu.edu.ph/about/contact-us","notes":"Real place; address from the university's website. Accessibility features have not been verified yet. Contact the venue before visiting."},
 {"name":"Cagayan de Oro City Hall","category":"Government","address":"City Hall, Cagayan de Oro City, Misamis Oriental","features":[],"verified":False,"verified_on":None,
  "source":"https://www.cagayandeoro.gov.ph/index.php/news/the-city-hall/the-departments-and-offices.html","notes":"Real place; the city government's website lists its offices at City Hall (street address not confirmed here). Accessibility features have not been verified yet. Contact the venue before visiting."},
 {"name":"Limketkai Center","category":"Shopping","address":"Limketkai Business Park, CM Recto Ave. corner Osme\u00f1a and Florentino Sts., Lapasan, Cagayan de Oro 9000","features":[],"verified":False,"verified_on":None,
  "source":"https://en.wikipedia.org/wiki/Limketkai_Center","notes":"Real place; address from a public reference page. Accessibility features have not been verified yet. Contact the venue before visiting."},
]
# How to add a verified feature after you visit a place (use only what you actually saw):
#   "features": ["Ramp access", "Elevator"], "verified": True, "verified_on": "2026-12-22",
#   and note who checked it in "notes". Features are listed only after someone has checked them on site.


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
