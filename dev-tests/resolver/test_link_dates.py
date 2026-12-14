"""
Validity dates on links in the data entry API and the resolver (Documentation/adr/0077-link-validity-dates.md, first
delivery): validFrom and validUntil kept as instants in UTC (YYYY-MM-DDTHH:MM:SSZ), refused in any other form, out of
order, or overlapping another link of the same type, languages and context; validFrom part of a link's identity (the
merge of a PUT, removeLinks, a DELETE of links); and the resolver setting aside a link outside its dates — the next
version answering, the default link replaced, the walk-up, the strict mode, the choice, the linkset and the item's page
without it and without any date, 404 noLink with the page that says the content is no longer available — and the request
log's field dt. No Docker, no MongoDB: the real data entry application writes into a dictionary (as
test_mock_parity.py), then the real web server resolves from it through Flask's test client; the request log and the
portal's settings are in mongomock.

  pip install -r data_entry_server/src/requirements.txt -r web_server/src/requirements.txt mongomock jsonschema
  python dev-tests/resolver/test_link_dates.py
"""
import copy
import importlib
import json
import os
import sys
import types

import jsonschema
import mongomock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", "..")))
SCHEMA = json.load(open(os.path.join(HERE, "linkset-schema.json")))
TOKEN = "tok"
os.environ.update(SESSION_TOKEN=TOKEN, MONGO_URI="mongodb://unused", FQDN="id.example.org")
os.environ.pop("PORTAL_DB_NAME", None)
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


# ---------------------------------------------------------------- the real data entry API on a dictionary
fake_mongo = types.ModuleType("mongo_db_init")
fake_mongo.mongo = None
fake_mongo.init_mongo = lambda app: None
sys.modules["mongo_db_init"] = fake_mongo
STORE = {}
db = types.ModuleType("data_entry_db")
db.read_document = lambda document_id: ({"response_status": 200, "data": copy.deepcopy(STORE[document_id])}
                                        if document_id in STORE else {"response_status": 404, "error": "not found"})
db.create_document = lambda doc: ({"response_status": 409, "error": "exists"} if doc["_id"] in STORE else
                                  (STORE.__setitem__(doc["_id"], copy.deepcopy(doc)), {"response_status": 201})[1])


def stored_write(doc, expected):
    if STORE.get(doc["_id"]) != expected:
        return {"response_status": 409, "error": "changed"}
    if doc["data"]:
        STORE[doc["_id"]] = copy.deepcopy(doc)
    else:
        STORE.pop(doc["_id"])
    return {"response_status": 200}


db.write_document_if_unchanged = stored_write
db.read_all_documents = lambda: {"response_status": 200, "data": copy.deepcopy(list(STORE.values()))}
db.read_index = lambda: {"response_status": 200, "data": list(STORE)}
db.delete_document = lambda document_id: (STORE.pop(document_id, None), {"response_status": 200})[1]
sys.modules["data_entry_db"] = db

DATA_ENTRY_SRC = os.path.join(REPO, "data_entry_server", "src")
sys.path.insert(0, DATA_ENTRY_SRC)
data_entry_app = importlib.import_module("__init__").create_app()
data_entry_logic = sys.modules["data_entry_logic"]
API = data_entry_app.test_client()
AUTH = {"Authorization": f"Bearer {TOKEN}"}

ENDED_AT = "2020-01-01T00:00:00Z"        # long past
LATER = "2099-01-01T00:00:00Z"           # far ahead


def link(linktype, href, lang="en", **dates):
    out = {"linktype": linktype, "href": href, "title": linktype, "type": "text/html", "hreflang": [lang]}
    out.update(dates)
    return out


def new(anchor, links, default="gs1:pip", qualifiers=None):
    entry = {"anchor": anchor, "itemDescription": "Item", "defaultLinktype": default, "links": links}
    if qualifiers:
        entry["qualifiers"] = qualifiers
    return API.post("/api/new", json=entry, headers=AUTH)


def stored_links(anchor, qualifiers=None):
    body = API.get("/api" + anchor, headers=AUTH).get_json() or {}
    for entry in body.get("data") or []:
        if (entry.get("qualifiers") or []) == (qualifiers or []):
            return entry["links"]
    return None


def error(r):
    return (r.get_json() or {}).get("error", "")


# ---------------------------------------------------------------- the dates kept and checked
A = "/01/09506000134352"
r = new(A, [link("gs1:pip", "https://ex.example.com/p"),
            link("gs1:promotion", "https://ex.example.com/campaign", validFrom="2026-12-01T03:00:00Z",
                 validUntil="2027-01-01T03:00:00Z")])
links = stored_links(A)
promo = next((l for l in links or [] if l["linktype"] == "gs1:promotion"), {})
check("POST /new keeps validFrom and validUntil as given; GET gives them back",
      r.status_code in (200, 201) and promo.get("validFrom") == "2026-12-01T03:00:00Z"
      and promo.get("validUntil") == "2027-01-01T03:00:00Z", (r.status_code, links))
pip = next((l for l in links or [] if l["linktype"] == "gs1:pip"), {})
check("…a link without them is stored without them (current always, as before)",
      "validFrom" not in pip and "validUntil" not in pip, pip)
stored = STORE["01_09506000134352"]["data"][0]["linkset"][0]["https://gs1.org/voc/promotion"][0]
check("…in the stored linkset entry", stored.get("validUntil") == "2027-01-01T03:00:00Z", stored)

for bad, why in (("2027-01-01", "a date without a time"), ("2027-01-01T03:00:00+01:00", "an offset other than Z"),
                 ("2027-02-30T00:00:00Z", "a day that does not exist"), ("2027-01-01T03:00:00.5Z", "a fraction"),
                 ("2027-01-01 03:00:00Z", "a space for the T"), ("", "an empty text")):
    r = new("/01/09506000134369", [link("gs1:pip", "https://ex.example.com/p", validUntil=bad)])
    check(f"validUntil {why} refused: 400 naming the field", r.status_code == 400 and "links[0].validUntil" in error(r)
          and "09506000134369" not in str(STORE.keys()), (r.status_code, error(r)))
r = new("/01/09506000134369", [link("gs1:pip", "https://ex.example.com/p", validFrom=20270101)])
check("…a number refused by the body's check: 400", r.status_code == 400 and "validFrom" in error(r), error(r))
r = new("/01/09506000134369", [link("gs1:pip", "https://ex.example.com/p", validFrom=None, validUntil=None)])
check("null dates mean none: 201, nothing stored for them",
      r.status_code in (200, 201) and not any(f in (stored_links("/01/09506000134369") or [{}])[0]
                                              for f in ("validFrom", "validUntil")), (r.status_code, error(r)))
r = new("/01/09506000134376", [link("gs1:pip", "https://ex.example.com/p", validFrom="2027-01-01T00:00:00Z",
                                    validUntil="2027-01-01T00:00:00Z")])
check("a start not before the end refused: 400", r.status_code == 400 and "before its validUntil" in error(r),
      (r.status_code, error(r)))
r = new("/01/09506000134376", [link("gs1:pip", "https://ex.example.com/p"),
                               link("gs1:epil", "https://ex.example.com/v1", validUntil="2027-04-01T00:00:00Z"),
                               link("gs1:epil", "https://ex.example.com/v2", validFrom="2027-03-31T00:00:00Z")])
check("two versions of one type, language and context that overlap refused: 400 naming both",
      r.status_code == 400 and "links[1] and links[2]" in error(r) and "overlap" in error(r), (r.status_code, error(r)))
r = new("/01/09506000134376", [link("gs1:pip", "https://ex.example.com/p"),
                               link("gs1:epil", "https://ex.example.com/v1"),
                               link("gs1:epil", "https://ex.example.com/v2", validFrom="2027-03-31T00:00:00Z")])
check("…an undated link and a dated one of the same identity overlap: 400", r.status_code == 400, (r.status_code, error(r)))
r = new("/01/09506000134376", [link("gs1:pip", "https://ex.example.com/p"),
                               link("gs1:epil", "https://ex.example.com/v1", validUntil="2027-04-01T00:00:00Z"),
                               link("gs1:epil", "https://ex.example.com/v2", validFrom="2027-04-01T00:00:00Z"),
                               link("gs1:epil", "https://ex.example.com/fr", lang="fr", validFrom="2027-03-01T00:00:00Z")])
check("versions that meet (one ends when the next starts) and another language: accepted",
      r.status_code in (200, 201) and len(stored_links("/01/09506000134376") or []) == 4, (r.status_code, error(r)))
check("the overlap is the data entry API's own rule (validity_problem)",
      data_entry_logic.validity_problem([link("gs1:x", "https://a", validFrom="2027-01-01T00:00:00Z"),
                                         link("gs1:x", "https://b", validUntil="2027-01-02T00:00:00Z")]) is not None
      and data_entry_logic.validity_problem([link("gs1:x", "https://a", validFrom="2027-01-02T00:00:00Z"),
                                             link("gs1:x", "https://b", validUntil="2027-01-02T00:00:00Z")]) is None
      and data_entry_logic.validity_problem([link("gs1:x", "https://a"), link("gs1:x", "https://b")]) is None)

# ---------------------------------------------------------------- validFrom in the identity: merge, removeLinks, DELETE
B = "/01/09506000134376"
before = API.get("/api" + B, headers=AUTH).get_json()["data"][0]
r = API.put("/api" + B, headers=AUTH, json={"links": [
    link("gs1:epil", "https://ex.example.com/v2-corrected", validFrom="2027-04-01T00:00:00Z",
         validUntil="2028-01-01T00:00:00Z")]})
epil = sorted((l for l in stored_links(B) if l["linktype"] == "gs1:epil" and l["hreflang"] == ["en"]),
              key=lambda l: l.get("validFrom") or "")
check("a PUT with a version's start updates that version (its target, a new end), the other kept",
      r.status_code == 200 and [l["href"] for l in epil] == ["https://ex.example.com/v1", "https://ex.example.com/v2-corrected"]
      and epil[1].get("validUntil") == "2028-01-01T00:00:00Z", (r.status_code, error(r), epil))
check("…the record's revision changed with the dates",
      r.get_json().get("revision") and r.get_json()["revision"] != data_entry_logic.revision.of(before))
r = API.put("/api" + B, headers=AUTH, json={"links": [
    link("gs1:epil", "https://ex.example.com/v3", validFrom="2027-12-01T00:00:00Z")]})
check("a PUT adding a version that overlaps another: 400, the record unchanged",
      r.status_code == 400 and "overlap" in error(r) and len(stored_links(B)) == 4, (r.status_code, error(r)))
r = API.put("/api" + B, headers=AUTH, json={"links": [
    link("gs1:epil", "https://ex.example.com/v3", validFrom="2028-01-01T00:00:00Z")],
    "removeLinks": [{"linktype": "gs1:epil", "hreflang": ["en"], "validFrom": "2027-04-01T00:00:00Z"}]})
hrefs = sorted(l["href"] for l in stored_links(B) if l["linktype"] == "gs1:epil")
check("removeLinks naming a version's validFrom removes that version only, in the same write as the next",
      r.status_code == 200 and r.get_json().get("removedLinks") == 1
      and hrefs == ["https://ex.example.com/fr", "https://ex.example.com/v1", "https://ex.example.com/v3"],
      (r.status_code, error(r), hrefs))
r = API.put("/api" + B, headers=AUTH, json={"removeLinks": [{"linktype": "gs1:epil", "hreflang": ["en"]}]})
hrefs = sorted(l["href"] for l in stored_links(B) if l["linktype"] == "gs1:epil")
check("…removeLinks without validFrom names the link without one (v1, which only has an end), the dated v3 kept",
      r.status_code == 200 and r.get_json().get("removedLinks") == 1
      and hrefs == ["https://ex.example.com/fr", "https://ex.example.com/v3"], (r.status_code, r.get_json(), hrefs))
r = API.put("/api" + B, headers=AUTH, json={"removeLinks": [{"linktype": "gs1:epil", "validFrom": 5}]})
check("…a validFrom that is not a text: 400", r.status_code == 400, (r.status_code, error(r)))
r = API.delete("/api" + B, headers=AUTH, json={"links": [{"linktype": "gs1:epil", "validFrom": 5}]})
check("…in a DELETE of links too: 400 from the body's check (a text or null)",
      r.status_code == 400 and "validFrom must be a text" in error(r), (r.status_code, error(r)))
r = API.delete("/api" + B, headers=AUTH, json={"links": [{"linktype": "gs1:epil", "hreflang": ["en"],
                                                         "validFrom": "2028-01-01T00:00:00Z"}]})
hrefs = sorted(l["href"] for l in stored_links(B) if l["linktype"] == "gs1:epil")
check("a DELETE of links naming validFrom removes that version only",
      r.status_code == 200 and hrefs == ["https://ex.example.com/fr"], (r.status_code, hrefs))

# ---------------------------------------------------------------- the records the resolver reads
G = "/01/09506000134383"          # the key's record and a batch
new(G, [link("gs1:pip", "https://g.example.com/product"),
        link("gs1:promotion", "https://g.example.com/summer", validUntil=ENDED_AT),
        link("gs1:epil", "https://g.example.com/leaflet-v1", validUntil="2026-01-01T00:00:00Z"),
        link("gs1:epil", "https://g.example.com/leaflet-v2", validFrom="2026-01-01T00:00:00Z"),
        link("gs1:recipeInfo", "https://g.example.com/recipes", validFrom=LATER),
        link("gs1:smpc", "https://g.example.com/smpc-en"), link("gs1:smpc", "https://g.example.com/smpc-fr", lang="fr"),
        link("gs1:smpc", "https://g.example.com/smpc-de", lang="de", validUntil=ENDED_AT),
        link("gs1:recallStatus", "https://g.example.com/no-recall"),
        link("gs1:whatsInTheBox", "https://g.example.com/box-fr", lang="fr", validFrom=LATER),
        link("gs1:whatsInTheBox", "https://g.example.com/box-en", validUntil=ENDED_AT)])
new(G, [link("gs1:pip", "https://g.example.com/lot1-page", validUntil=ENDED_AT),
        link("gs1:recallStatus", "https://g.example.com/lot1-recall", validUntil=ENDED_AT),
        link("gs1:epil", "https://g.example.com/lot1-leaflet", validUntil=ENDED_AT),
        link("gs1:certificationInfo", "https://g.example.com/lot1-cert")],
    default="gs1:pip", qualifiers=[{"10": "LOT1"}])
D = "/01/09506000134390"          # the default link replaced
new(D, [link("gs1:pip", "https://d.example.com/old", validUntil=ENDED_AT),
        link("gs1:pip", "https://d.example.com/soon", lang="fr", validFrom=LATER),
        link("gs1:pip", "https://d.example.com/now", lang="pt")])
M = "/01/09506000134406"          # every link ended
new(M, [link("gs1:pip", "https://m.example.com/gone", validUntil=ENDED_AT)])
check("the records for the resolver were written by the data entry API",
      all(k in STORE for k in ("01_09506000134383", "01_09506000134390", "01_09506000134406")), list(STORE))
batch_record = next((e for e in STORE["01_09506000134383"]["data"] if e.get("qualifiers")), {})
check("…the batch's record with its own default link, ended", batch_record != {}, STORE["01_09506000134383"])

# ---------------------------------------------------------------- the real web server on the same dictionary
for name, module in list(sys.modules.items()):
    if name == "__init__" or getattr(module, "__file__", "") and os.path.abspath(module.__file__).startswith(DATA_ENTRY_SRC):
        sys.modules.pop(name)
sys.path.remove(DATA_ENTRY_SRC)
sys.path.insert(0, os.path.join(REPO, "web_server", "src"))
web_db = types.ModuleType("web_db")
web_db.read_document = lambda anchor: (
    {"response_status": 200, "data": copy.deepcopy(STORE[anchor.replace("/", "_").lstrip("_")])}
    if anchor.replace("/", "_").lstrip("_") in STORE else {"response_status": 404, "error": "nf"})
sys.modules["web_db"] = web_db
import web_logic  # noqa: E402
import request_log  # noqa: E402
import domains  # noqa: E402
import forwarding  # noqa: E402
import resolution  # noqa: E402

web_logic._call_gs1_toolkit = lambda s: "X" not in s
EVENTS = mongomock.MongoClient()["resolver_log"]["requests"]
request_log.WRITER.collection = lambda: EVENTS
PORTAL = mongomock.MongoClient()["resolver_portal"]
domains.MAP.database = lambda: PORTAL
forwarding.FORWARDING.database = lambda: PORTAL
resolution.STRICT.database = lambda: PORTAL
web_server_app = importlib.import_module("__init__").create_app()
client = web_server_app.test_client()


def ask(path, accept="*/*", **headers):
    """One request; returns (response, the event it produced)."""
    request_log.WRITER.flush()
    EVENTS.delete_many({})
    response = client.get("/api" + path, headers={"Accept": accept, "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS "
                                                  "18_0 like Mac OS X) Mobile/15E148", **headers})
    request_log.WRITER.flush()
    found = list(EVENTS.find({}, {"_id": 0}))
    return response, (found[0] if len(found) == 1 else {})


def where(r):
    location = r.headers.get("Location")
    return r.status_code, location.split("?")[0] if location else None, r.headers.get("Resolution-Match")


def hrefs_of(body):
    return sorted(l.get("href") for item in (body or {}).get("linkset", []) for k, v in item.items()
                  if k.startswith("http") for l in v)


HTML = "text/html,application/xhtml+xml"

# ---------------------------------------------------------------- link_state and the clock
check("link_state: no dates → current; ended at its validUntil; current from its validFrom; scheduled before it",
      web_logic.link_state({}, "2027-01-01T00:00:00Z") is None
      and web_logic.link_state({"validUntil": "2027-01-01T00:00:00Z"}, "2027-01-01T00:00:00Z") == "ended"
      and web_logic.link_state({"validUntil": "2027-01-01T00:00:00Z"}, "2026-12-31T23:59:59Z") is None
      and web_logic.link_state({"validFrom": "2027-01-01T00:00:00Z"}, "2027-01-01T00:00:00Z") is None
      and web_logic.link_state({"validFrom": "2027-01-01T00:00:00Z"}, "2026-12-31T23:59:59Z") == "scheduled")
check("…the resolver's clock in the stored form, in UTC",
      len(web_logic.now_instant()) == 20 and web_logic.now_instant().endswith("Z")
      and data_entry_logic._instant(web_logic.now_instant()))

# ---------------------------------------------------------------- a link outside its dates does not exist
r, e = ask(G + "?linkType=gs1:epil")
check("the leaflet's ended version set aside, the current one answers: 307 to v2, exact",
      where(r) == (307, "https://g.example.com/leaflet-v2", "exact"), where(r))
check("…a version replaced at the same level sets no dt (the plan working)", e.get("o") == "redirect" and "dt" not in e, e)
r, e = ask(G + "?linkType=gs1:promotion")
check("an ended campaign: 404, no Location, never 410", where(r) == (404, None, None), where(r))
check("…the request log: noLink with dt ended", e.get("o") == "noLink" and e.get("dt") == "ended", e)
r, _ = ask(G + "?linkType=gs1:promotion", accept=HTML, **{"Accept-Language": "en-GB"})
page = r.get_data(as_text=True)
check("…a browser receives the page that says the content is no longer available, without a date",
      r.status_code == 404 and "Information no longer available" in page and "no longer available for this product" in page
      and "2020" not in page and "summer" not in page, page[:300])
r, _ = ask(G + "?linkType=gs1:promotion", accept=HTML, **{"Accept-Language": "pt-BR"})
check("…in the reader's language (pt-BR)", "não está mais disponível" in r.get_data(as_text=True))
r, e = ask(G + "?linkType=gs1:recipeInfo")
check("a link scheduled for later: 404 noLink, dt scheduled", where(r)[0] == 404 and e.get("o") == "noLink"
      and e.get("dt") == "scheduled", (where(r), e))
r, e = ask(G + "?linkType=gs1:whatsInTheBox")
check("one version ended and another not yet started: 404, dt ended (ended outranks scheduled)",
      where(r)[0] == 404 and e.get("dt") == "ended", (where(r), e))
r, _ = ask(G + "?linkType=gs1:recipeInfo", accept=HTML, **{"Accept-Language": "en-GB"})
check("…its page is not the one for ended content", r.status_code == 404
      and "no longer available" not in r.get_data(as_text=True))
r, e = ask(G + "?linkType=gs1:pip")
check("a link without dates answers as before, no dt", where(r)[:2] == (307, "https://g.example.com/product")
      and "dt" not in e, (where(r), e))
r, e = ask(G + "?linkType=gs1:smpc")
body = r.get_json() or {}
check("a choice (300) offers only the current links: en and fr, not the ended de",
      r.status_code == 300 and hrefs_of(body) == ["https://g.example.com/smpc-en", "https://g.example.com/smpc-fr"],
      (r.status_code, body))
r, e = ask(G + "?linkType=gs1:smpc", **{"Accept-Language": "de"})
check("…asked in German, the ended de link never answers: a choice of the current ones", r.status_code in (300, 307)
      and r.headers.get("Location", "").find("smpc-de") < 0 and "smpc-de" not in r.get_data(as_text=True), r.status_code)

# ---------------------------------------------------------------- the walk-up and the strict mode
r, e = ask(G + "/10/LOT1?linkType=gs1:epil")
check("a batch whose leaflet ended walks up to the key's current leaflet: 307, walk-up",
      where(r) == (307, "https://g.example.com/leaflet-v2", "walk-up"), where(r))
check("…dt ended: the batch would have answered", e.get("o") == "redirect" and e.get("dt") == "ended", e)
r, e = ask(G + "/10/LOT1?linkType=gs1:certificationInfo")
check("…the batch's current link answers it, exact, no dt",
      where(r) == (307, "https://g.example.com/lot1-cert", "exact") and "dt" not in e, (where(r), e))
r, e = ask(G + "/10/LOT1")
check("a plain scan of the batch whose default link ended walks up to the key's default, dt ended",
      where(r) == (307, "https://g.example.com/product", "walk-up") and e.get("dt") == "ended", (where(r), e))
PORTAL["tenants"].insert_one({"_id": "g", "prefixes": ["950600"], resolution.TENANT_FIELD: True})
resolution.STRICT.forget()
r, e = ask(G + "/10/LOT1?linkType=gs1:recallStatus")
check("the strict mode: the batch's recall link ended, the key's withheld: 404 withheld, dt ended",
      where(r) == (404, None, "withheld") and e.get("o") == "withheld" and e.get("dt") == "ended", (where(r), e))
PORTAL["tenants"].delete_many({})
resolution.STRICT.forget()
r, e = ask(G + "/10/LOT1?linkType=gs1:recallStatus")
check("…off: the walk-up to the key's recall link, dt ended",
      where(r) == (307, "https://g.example.com/no-recall", "walk-up") and e.get("dt") == "ended", (where(r), e))

# ---------------------------------------------------------------- the default link replaced
r, e = ask(D)
check("the default link ended (the first of the default type): the first current link of that type takes its place",
      where(r)[:2] == (307, "https://d.example.com/now"), where(r))
check("…no dt: the level answered", "dt" not in e, e)
r, e = ask(D, **{"Accept-Language": "fr"})
check("…asked in French, the scheduled fr version never answers", where(r)[:2] == (307, "https://d.example.com/now"),
      where(r))
r, e = ask(D + "?linkType=gs1:pip", **{"Accept-Language": "en"})
check("…asked the type in English, the ended en version never answers", where(r)[:2] == (307, "https://d.example.com/now"),
      where(r))
item, aside = web_logic.current_item(STORE["01_09506000134390"]["data"][0]["linkset"][0], "gs1:pip",
                                     web_logic.now_instant())
check("current_item: gs1:defaultLink rewritten to the current link's target and title, the ended and scheduled ones gone",
      item.get("https://gs1.org/voc/defaultLink") == {"href": "https://d.example.com/now", "title": "gs1:pip"}
      and [l["href"] for l in item["https://gs1.org/voc/pip"]] == ["https://d.example.com/now"] and aside == {},
      (item, aside))

# ---------------------------------------------------------------- every link ended
r, e = ask(M)
check("a key whose links all ended: 404 noLink, dt ended — still a key this resolver knows (not unknown)",
      where(r)[0] == 404 and e.get("o") == "noLink" and e.get("dt") == "ended", (where(r), e))
PORTAL["settings"].insert_one({"_id": forwarding.SETTING_FALLBACK,
                               "value": {"enabled": True, "url": "https://last.example.org"}})
forwarding.FORWARDING.forget()
r, _ = ask("/01/09506000134413")
check("(a key nobody registered is sent to the resolver of last resort here)",
      r.status_code == 307 and r.headers.get("Location", "").startswith("https://last.example.org"),
      (r.status_code, r.headers.get("Location")))
r, _ = ask(M)
check("…not sent to the resolver of last resort", r.status_code == 404 and "last.example.org" not in
      r.headers.get("Location", ""), (r.status_code, r.headers.get("Location")))
r, e = ask(M, accept="application/linkset+json")
check("…its linkset: 404 noLink, dt ended (nothing current to list)", r.status_code == 404 and e.get("o") == "noLink"
      and e.get("dt") == "ended", (r.status_code, e))

# ---------------------------------------------------------------- the linkset and the item's page
r, e = ask(G, accept="application/linkset+json")
body = r.get_json() or {}
text = json.dumps(body)
check("the linkset lists the current links only: no ended campaign, no ended version, no scheduled link",
      r.status_code == 200 and all(h not in text for h in ("summer", "leaflet-v1", "recipes", "smpc-de"))
      and "https://g.example.com/leaflet-v2" in text, text[:400])
check("…and carries no dates", "validFrom" not in text and "validUntil" not in text)
try:
    jsonschema.validate(body, SCHEMA)
    valid = True
except jsonschema.ValidationError as exc:
    valid = str(exc)[:200]
check("…and validates against GS1's linkset schema", valid is True, valid)
check("…a linkset request sets no dt", "dt" not in e, e)
r, _ = ask(G + "/10/LOT1", accept="application/linkset+json")
text = r.get_data(as_text=True)
check("the batch's linkset: its current link and the key's, not its ended ones",
      r.status_code == 200 and "lot1-cert" in text and all(h not in text for h in ("lot1-recall", "lot1-leaflet",
                                                                                   "lot1-page")), text[:300])
r, _ = ask(G + "?linkType=all", accept=HTML, **{"Accept-Language": "en-GB"})
page = r.get_data(as_text=True)
check("the item's page lists the current links only, without dates",
      r.status_code == 200 and "leaflet-v2" in page and all(h not in page for h in ("summer", "leaflet-v1", "recipes"))
      and "validUntil" not in page and ENDED_AT not in page, page[:300])
r, _ = ask(G + "?linkType=gs1:promotion", accept=HTML, **{"Accept-Language": "en-GB"})
page = r.get_data(as_text=True)
check("the 404 page's list of what is available leaves out the links set aside",
      "leaflet-v2" in page and "summer" not in page and "recipes" not in page, page[:300])

# ---------------------------------------------------------------- the moment of the change
web_logic.now_instant = lambda: "2025-12-31T23:59:59Z"
r, _ = ask(G + "?linkType=gs1:epil")
check("one second before the switch the current version answers (v1)", where(r)[:2] == (307, "https://g.example.com/leaflet-v1"),
      where(r))
web_logic.now_instant = lambda: "2026-01-01T00:00:00Z"
r, _ = ask(G + "?linkType=gs1:epil")
check("…at the switch the next version answers (v2): no moment with two, none with neither",
      where(r)[:2] == (307, "https://g.example.com/leaflet-v2"), where(r))
web_logic.now_instant = lambda: "2100-01-01T00:00:00Z"
r, e = ask(G + "?linkType=gs1:recipeInfo")
check("a scheduled link answers once its start has come", where(r)[:2] == (307, "https://g.example.com/recipes")
      and "dt" not in e, (where(r), e))

check("the request log knows the two values of dt of the dates (and off, a record switched off: ADR 0078)",
      request_log.DATES == ("off", "ended", "scheduled"))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
