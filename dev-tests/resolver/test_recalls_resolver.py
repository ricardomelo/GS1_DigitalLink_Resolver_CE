"""
Records switched off and recalls in the data entry API and the resolver (Documentation/adr/0078-records-switched-off-
and-recalls.md, first delivery): a record's switchedOff (an instant) and recall ({"since": an instant}) kept, refused in
any other form, a recall only on the key's record or a batch's and only with a notice (a gs1:recallStatus link without
an end), a record with qualifiers allowed without a default link, the revision; and the resolver — a record switched
off keeping its safety-critical links only (the walk-up, 404 noLink with dt off and the page that says the product is
no longer offered, the linkset and the item's page), a recall's notice answering a plain scan and gs1:recallStatus of
everything it covers (a batch's own link, the strict mode, the most specific recall first, the language), the item's
page showing it first, and the request log's dt off and rc. No Docker, no MongoDB: the real data entry application
writes into a dictionary (as test_link_dates.py), then the real web server resolves from it through Flask's test
client; the request log and the portal's settings are in mongomock.

  pip install -r data_entry_server/src/requirements.txt -r web_server/src/requirements.txt mongomock jsonschema
  python dev-tests/resolver/test_recalls_resolver.py
"""
import copy
import importlib
import json
import os
import re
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
revision = sys.modules["revision"]
API = data_entry_app.test_client()
AUTH = {"Authorization": f"Bearer {TOKEN}"}

SINCE = "2026-12-01T09:00:00Z"
OFF_AT = "2026-11-30T12:00:00Z"


def link(linktype, href, lang="en", **extra):
    out = {"linktype": linktype, "href": href, "title": linktype, "type": "text/html", "hreflang": [lang]}
    out.update(extra)
    return out


def new(anchor, links, default="gs1:pip", qualifiers=None, **state):
    entry = {"anchor": anchor, "itemDescription": "Item", "defaultLinktype": default, "links": links, **state}
    if qualifiers:
        entry["qualifiers"] = qualifiers
    return API.post("/api/new", json=entry, headers=AUTH)


def stored(anchor, qualifiers=None):
    body = API.get("/api" + anchor, headers=AUTH).get_json() or {}
    return next((e for e in body.get("data") or [] if (e.get("qualifiers") or []) == (qualifiers or [])), None)


def put(anchor, body):
    return API.put("/api" + anchor, headers=AUTH, json=body)


def error(r):
    return (r.get_json() or {}).get("error", "")


# ---------------------------------------------------------------- switchedOff kept and checked
A = "/01/09506000134437"
r = new(A, [link("gs1:pip", "https://a.example.com/p"), link("gs1:epil", "https://a.example.com/leaflet")],
        switchedOff=OFF_AT)
entry = stored(A) or {}
check("POST /new keeps switchedOff as given; GET gives it back", r.status_code in (200, 201)
      and entry.get("switchedOff") == OFF_AT, (r.status_code, entry))
check("…in the stored record, beside its qualifiers (not in a link)",
      STORE["01_09506000134437"]["data"][0].get("switchedOff") == OFF_AT
      and "switchedOff" not in json.dumps(STORE["01_09506000134437"]["data"][0]["linkset"]))
for bad, why in (("2026-11-30", "a date without a time"), ("2026-11-30T12:00:00+01:00", "an offset other than Z"),
                 ("yes", "a word")):
    r = new("/01/09506000134444", [link("gs1:pip", "https://b.example.com/p")], switchedOff=bad)
    check(f"switchedOff {why} refused: 400 naming the field", r.status_code == 400 and "switchedOff" in error(r)
          and "01_09506000134444" not in STORE, (r.status_code, error(r)))
r = new("/01/09506000134444", [link("gs1:pip", "https://b.example.com/p")], switchedOff=True)
check("…true refused by the body's check: 400 (a text or null)", r.status_code == 400
      and "switchedOff must be a text" in error(r), error(r))
r = new("/01/09506000134444", [link("gs1:pip", "https://b.example.com/p")], switchedOff=None)
check("null means on: 201, nothing stored", r.status_code in (200, 201)
      and "switchedOff" not in STORE["01_09506000134444"]["data"][0], (r.status_code, error(r)))
on_revision = revision.of(stored("/01/09506000134444"))
check("the revision of a record without the attributes is what it was before ADR 0078",
      on_revision == revision.of({k: v for k, v in stored("/01/09506000134444").items()
                                  if k not in ("switchedOff", "recall")}) and len(on_revision) == 20)
r = put("/01/09506000134444", {"switchedOff": OFF_AT})
check("a PUT switches a record off; its revision changes", r.status_code == 200
      and stored("/01/09506000134444").get("switchedOff") == OFF_AT and r.get_json().get("revision") != on_revision,
      (r.status_code, error(r)))
r = put("/01/09506000134444", {"itemDescription": "Renamed"})
check("…a PUT that does not name it leaves it as stored", r.status_code == 200
      and stored("/01/09506000134444").get("switchedOff") == OFF_AT)
r = new("/01/09506000134444", [link("gs1:pip", "https://b.example.com/p2")])
check("…a POST of the record that does not name it leaves it too",
      r.status_code in (200, 201) and stored("/01/09506000134444").get("switchedOff") == OFF_AT, error(r))
r = put("/01/09506000134444", {"switchedOff": None})
check("…a PUT with null switches it on again, its links all there; the revision is the one of a record on",
      r.status_code == 200 and "switchedOff" not in stored("/01/09506000134444")
      and len(stored("/01/09506000134444")["links"]) == 1
      and r.get_json().get("revision") == revision.of(stored("/01/09506000134444")), (r.status_code, error(r)))
r = new("/01/09506000134444", [link("gs1:pip", "https://b.example.com/p2")], switchedOff=OFF_AT)
check("…a POST of the record that exists, naming it, switches it off", r.status_code in (200, 201)
      and stored("/01/09506000134444").get("switchedOff") == OFF_AT, (r.status_code, error(r)))
put("/01/09506000134444", {"switchedOff": None})
r = put("/01/09506000134444", {"switchedOff": "soon"})
check("…a PUT with a value of another form: 400", r.status_code == 400 and "switchedOff" in error(r), error(r))
summary = API.get("/api/summary", headers=AUTH).get_json()["data"]
line = next(l for l in summary if l["anchor"] == A)
check("the summary gives a record's switchedOff (the records list's filter)", line.get("switchedOff") == OFF_AT, line)
check("…and nothing for a record that is on",
      "switchedOff" not in next(l for l in summary if l["anchor"] == "/01/09506000134444"))

# ---------------------------------------------------------------- recall kept and checked
R = "/01/09506000134451"
NOTICE = link("gs1:recallStatus", "https://r.example.com/recall-notice", validFrom=SINCE)
r = new(R, [link("gs1:pip", "https://r.example.com/product"), NOTICE,
            link("gs1:recallStatus", "https://r.example.com/no-recall", validUntil=SINCE),
            link("gs1:recallStatus", "https://r.example.com/rappel", lang="fr"),
            link("gs1:epil", "https://r.example.com/leaflet")], recall={"since": SINCE})
check("a product's recall kept with its notice (a gs1:recallStatus link without an end)",
      r.status_code in (200, 201) and (stored(R) or {}).get("recall") == {"since": SINCE}, (r.status_code, error(r)))
for state, why in (({"since": "2026-12-01"}, "a since without a time"), ({"since": SINCE, "reason": "x"},
                                                                         "another field"),
                   ({}, "no since")):
    r = new("/01/09506000134468", [link("gs1:pip", "https://c.example.com/p"),
                                   link("gs1:recallStatus", "https://c.example.com/n")], recall=state)
    check(f"recall with {why}: 400", r.status_code == 400 and "recall" in error(r)
          and "01_09506000134468" not in STORE, (r.status_code, error(r)))
r = new("/01/09506000134468", [link("gs1:pip", "https://c.example.com/p")], recall="2026-12-01T09:00:00Z")
check("…a recall that is not an object: 400 from the body's check", r.status_code == 400
      and "recall must be an object" in error(r), error(r))
r = new("/01/09506000134468", [link("gs1:pip", "https://c.example.com/p")], recall={"since": SINCE})
check("a recall without a notice: 400", r.status_code == 400 and "gs1:recallStatus" in error(r), error(r))
r = new("/01/09506000134468", [link("gs1:pip", "https://c.example.com/p"),
                               link("gs1:recallStatus", "https://c.example.com/n", validUntil="2099-01-01T00:00:00Z")],
        recall={"since": SINCE})
check("…whose only notice has an end: 400", r.status_code == 400 and "without validUntil" in error(r), error(r))
r = new("/01/09506000134468", [link("gs1:pip", "https://c.example.com/p"),
                               link("gs1:recallstatus", "https://c.example.com/n")], recall={"since": SINCE})
check("…the notice's link type recognised in any case", r.status_code in (200, 201), (r.status_code, error(r)))
r = new("/01/09506000134468", [link("gs1:recallStatus", "https://c.example.com/unit")], qualifiers=[{"21": "S1"}],
        recall={"since": SINCE})
check("a recall on a serial number's record: 400 (a product or a batch)", r.status_code == 400
      and "batch" in error(r), error(r))
r = new("/01/09506000134468", [link("gs1:recallStatus", "https://c.example.com/v")], qualifiers=[{"22": "V1"}],
        recall={"since": SINCE})
check("…on a variant's record: 400", r.status_code == 400 and "batch" in error(r), error(r))
r = new("/01/09506000134468", [link("gs1:recallStatus", "https://c.example.com/lot-notice")],
        qualifiers=[{"10": "LOT9"}], recall={"since": SINCE})
batch = stored("/01/09506000134468", [{"10": "LOT9"}]) or {}
check("a batch's record with its notice only (no link of the default type) and its recall: accepted",
      r.status_code in (200, 201) and batch.get("recall") == {"since": SINCE} and len(batch.get("links") or []) == 1,
      (r.status_code, error(r), batch))
lot9 = next(e for e in STORE["01_09506000134468"]["data"] if e.get("qualifiers"))
check("…stored without a gs1:defaultLink", "https://gs1.org/voc/defaultLink" not in lot9["linkset"][0], lot9)
r = new("/01/09506000134475", [link("gs1:recallStatus", "https://d.example.com/n")])
check("the key's own record still needs a link of the default link type: 400", r.status_code == 400
      and "default link type" in error(r), error(r))
C = "/01/09506000134468"           # its notice the only gs1:recallStatus link without an end
r = put(C, {"links": [link("gs1:recallstatus", "https://c.example.com/n", validUntil="2027-01-01T00:00:00Z")]})
check("while the recall lasts, a PUT giving the notice an end: 400, the record unchanged", r.status_code == 400
      and "without validUntil" in error(r) and not any(l.get("validUntil") for l in stored(C)["links"]), error(r))
r = put(C, {"removeLinks": [{"linktype": "gs1:recallstatus", "hreflang": ["en"]}]})
check("…removing the notice: 400", r.status_code == 400 and "recall" in error(r), error(r))
r = API.delete("/api" + C, headers=AUTH, json={"links": [{"linktype": "gs1:recallstatus", "hreflang": ["en"]}]})
check("…a DELETE of the notice: refused, the notice kept", r.status_code == 400
      and any(l["href"] == "https://c.example.com/n" for l in stored(C)["links"]), (r.status_code, error(r)))
r = put(R, {"links": [{**NOTICE, "validUntil": "2027-01-01T00:00:00Z"}]})
check("…another open notice (in French) is enough: the English one may end", r.status_code == 200, error(r))
r = put(R, {"links": [{**NOTICE, "validUntil": None}]})
check("…(its end removed again)", r.status_code == 200 and not any(
    l.get("validUntil") == "2027-01-01T00:00:00Z" for l in stored(R)["links"]), error(r))
line = next(l for l in API.get("/api/summary", headers=AUTH).get_json()["data"] if l["anchor"] == R)
check("the summary gives a record's recall", line.get("recall") == {"since": SINCE}, line)
check("state_problem is the data entry API's own rule",
      data_entry_logic.state_problem({"recall": {"since": SINCE}, "links": [link("gs1:recallStatus", "x")]}) is None
      and data_entry_logic.state_problem({"recall": {"since": SINCE}, "qualifiers": [{"10": "L"}, {"21": "S"}],
                                          "links": [link("gs1:recallStatus", "x")]}) is not None
      and data_entry_logic.state_problem({"switchedOff": "2026-02-30T00:00:00Z"}) is not None)

# ---------------------------------------------------------------- the records the resolver reads
OFF = "/01/09506000134482"         # a product switched off with safety links, and a batch of it
new(OFF, [link("gs1:pip", "https://off.example.com/product"), link("gs1:promotion", "https://off.example.com/promo"),
          link("gs1:epil", "https://off.example.com/leaflet"), link("gs1:recallstatus", "https://off.example.com/rs")],
    switchedOff=OFF_AT)
new(OFF, [link("gs1:pip", "https://off.example.com/lot-page"), link("gs1:epil", "https://off.example.com/lot-leaflet")],
    qualifiers=[{"10": "L1"}])
ON = "/01/09506000134499"          # a product on, with a batch switched off
new(ON, [link("gs1:pip", "https://on.example.com/product"), link("gs1:smpc", "https://on.example.com/smpc")])
new(ON, [link("gs1:pip", "https://on.example.com/lot-page"), link("gs1:smpc", "https://on.example.com/lot-smpc"),
         link("gs1:certificationInfo", "https://on.example.com/lot-cert")], qualifiers=[{"10": "L2"}],
    switchedOff=OFF_AT)
BARE = "/01/09506000134505"        # switched off, no safety link at all
new(BARE, [link("gs1:pip", "https://bare.example.com/p")], switchedOff=OFF_AT)
SAFE = "/01/09506000134512"        # switched off, its default link type a safety-critical one
new(SAFE, [link("gs1:epil", "https://safe.example.com/leaflet"), link("gs1:pip", "https://safe.example.com/p")],
    default="gs1:epil", switchedOff=OFF_AT)
new(R, [link("gs1:pip", "https://r.example.com/lot1-page"),
        link("gs1:recallStatus", "https://r.example.com/lot1-not-recalled")], qualifiers=[{"10": "LOT1"}])
B = "/01/09506000134529"           # a batch recalled (its record the notice only), the product not
new(B, [link("gs1:pip", "https://b.example.com/product"), link("gs1:recallStatus", "https://b.example.com/fine")])
new(B, [link("gs1:recallStatus", "https://b.example.com/lot2-notice")], qualifiers=[{"10": "LOT2"}],
    recall={"since": SINCE})
BOTH = "/01/09506000134536"        # a product and one of its batches recalled
new(BOTH, [link("gs1:pip", "https://both.example.com/product"),
           link("gs1:recallStatus", "https://both.example.com/product-notice")], recall={"since": SINCE})
new(BOTH, [link("gs1:pip", "https://both.example.com/lot3-page"),
           link("gs1:recallStatus", "https://both.example.com/lot3-notice")], qualifiers=[{"10": "LOT3"}],
    recall={"since": SINCE})
OFFREC = "/01/09506000134543"      # switched off and recalled
new(OFFREC, [link("gs1:pip", "https://offrec.example.com/p"), link("gs1:recallStatus", "https://offrec.example.com/n")],
    switchedOff=OFF_AT, recall={"since": SINCE})
check("the records for the resolver were written by the data entry API",
      all(k in STORE for k in ("01_09506000134482", "01_09506000134499", "01_09506000134505", "01_09506000134512",
                               "01_09506000134529", "01_09506000134536", "01_09506000134543")), sorted(STORE))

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
HTML = "text/html,application/xhtml+xml"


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


def page_of(path, lang="en-GB"):
    r, _ = ask(path, accept=HTML, **{"Accept-Language": lang})
    return r.status_code, r.get_data(as_text=True)


# ---------------------------------------------------------------- a record switched off
r, e = ask(OFF)
check("a plain scan of a key switched off: 404, no Location (its default link set aside)", where(r) == (404, None, None),
      where(r))
check("…the request log: noLink with dt off", e.get("o") == "noLink" and e.get("dt") == "off", e)
status, page = page_of(OFF)
check("…a browser receives the page saying the product is no longer offered", status == 404
      and "Product no longer offered" in page and "no longer offers this product" in page, page[:400])
check("…with the links kept for safety (the leaflet, the recall status) and not the others",
      "off.example.com/leaflet" in page and "off.example.com/rs" in page
      and "off.example.com/product" not in page and "promo" not in page, page[:600])
status, page = page_of(OFF, "pt-BR")
check("…in the reader's language (pt-BR)", "Produto não é mais oferecido" in page, page[:300])
r, e = ask(OFF + "?linkType=gs1:epil")
check("the leaflet of a record switched off answers: 307, exact, no dt",
      where(r) == (307, "https://off.example.com/leaflet", "exact") and "dt" not in e, (where(r), e))
r, e = ask(OFF + "?linkType=gs1:recallStatus")
check("…its recall status too (stored as gs1:recallstatus, any case)", where(r)[:2] == (307, "https://off.example.com/rs"),
      where(r))
r, e = ask(OFF + "?linkType=gs1:promotion")
check("another link type of it: 404 noLink, dt off", where(r)[0] == 404 and e.get("o") == "noLink"
      and e.get("dt") == "off", (where(r), e))
PORTAL["settings"].insert_one({"_id": forwarding.SETTING_FALLBACK,
                               "value": {"enabled": True, "url": "https://last.example.org"}})
forwarding.FORWARDING.forget()
r, _ = ask(OFF)
check("…still a key this resolver knows: not sent to the resolver of last resort", r.status_code == 404
      and "last.example.org" not in r.headers.get("Location", ""), (r.status_code, r.headers.get("Location")))
PORTAL["settings"].delete_many({})
forwarding.FORWARDING.forget()
r, e = ask(OFF, accept="application/linkset+json")
body = r.get_json() or {}
text = json.dumps(body)
check("its linkset lists the links kept only, and says nothing of the switch",
      r.status_code == 200 and "off.example.com/leaflet" in text and "off.example.com/product" not in text
      and "promo" not in text and "switchedOff" not in text and OFF_AT not in text, text[:400])
try:
    jsonschema.validate(body, SCHEMA)
    valid = True
except jsonschema.ValidationError as exc:
    valid = str(exc)[:200]
check("…and validates against GS1's linkset schema", valid is True, valid)
status, page = page_of(OFF + "?linkType=all")
check("the item's page says the product is no longer offered, above the links kept",
      status == 200 and "No longer offered" in page and page.find("No longer offered") < page.find("off.example.com")
      if "off.example.com" in page else False, page[:600])
r, e = ask(OFF + "/10/L1")
check("a batch of a product switched off answers with its own default link (switching off is one record's)",
      where(r) == (307, "https://off.example.com/lot-page", "exact"), where(r))
r, e = ask(ON + "/10/L2")
check("a batch switched off: a plain scan walks up to the product's default link, walk-up, dt off",
      where(r) == (307, "https://on.example.com/product", "walk-up") and e.get("dt") == "off", (where(r), e))
r, e = ask(ON + "/10/L2?linkType=gs1:smpc")
check("…its own safety-critical link answers, exact", where(r) == (307, "https://on.example.com/lot-smpc", "exact"),
      where(r))
r, e = ask(ON + "/10/L2?linkType=gs1:certificationInfo")
check("…its other links do not: 404, dt off", where(r)[0] == 404 and e.get("dt") == "off", (where(r), e))
status, page = page_of(ON + "/10/L2?linkType=all")
check("…its item's page: the notice, the batch's smpc, not its certificate", status == 200 and "No longer offered" in page
      and "lot-smpc" in page and "lot-cert" not in page and "lot-page" not in page, page[:500])
status, page = page_of(ON + "?linkType=all")
check("…the product's own page has no such notice", status == 200 and "No longer offered" not in page)
r, e = ask(BARE)
check("a record switched off without any safety link: 404 noLink, dt off", where(r)[0] == 404
      and e.get("o") == "noLink" and e.get("dt") == "off", (where(r), e))
status, page = page_of(BARE)
check("…the browser's page says no longer offered, with no list of links", status == 404
      and "Product no longer offered" in page and "bare.example.com" not in page, page[:400])
r, e = ask(BARE, accept="application/linkset+json")
check("…its linkset: 404 noLink, dt off", r.status_code == 404 and e.get("o") == "noLink" and e.get("dt") == "off",
      (r.status_code, e))
r, e = ask(SAFE)
check("a record switched off whose default link type is safety-critical: a plain scan goes on opening it",
      where(r)[:2] == (307, "https://safe.example.com/leaflet") and "dt" not in e, (where(r), e))
item, aside = web_logic.switched_off_item(STORE["01_09506000134482"]["data"][0]["linkset"][0], "gs1:pip")
check("switched_off_item: the safety-critical types kept in any case, the default link and the others set aside",
      sorted(k.rsplit("/", 1)[-1] for k in item if k.startswith("http")) == ["epil", "recallstatus"]
      and aside == {"https://gs1.org/voc/pip": "off", "https://gs1.org/voc/promotion": "off"}, (sorted(item), aside))
check("…off outranks ended, which outranks scheduled",
      web_logic._worse("ended", "off") == "off" and web_logic._worse("off", "scheduled") == "off"
      and web_logic._worse("scheduled", "ended") == "ended" and web_logic._worse(None, "scheduled") == "scheduled")

# ---------------------------------------------------------------- a product's recall
EN = {"Accept-Language": "en"}
r, e = ask(R)
check("a product recalled, its notice in English and in French, scanned without a language: a choice of the two (300)",
      r.status_code == 300 and e.get("o") == "choice" and e.get("rc") == "product", (r.status_code, e))
r, e = ask(R, **EN)
check("a product recalled: a plain scan opens the notice, exact", where(r) == (307, "https://r.example.com/recall-notice",
                                                                               "exact"), where(r))
check("…the request log: redirect, rc product, the product's level", e.get("o") == "redirect" and e.get("rc") == "product"
      and e.get("lvl") == "", e)
r, e = ask(R, **{"Accept-Language": "fr"})
check("…in the reader's language when the notice has one (fr)", where(r)[:2] == (307, "https://r.example.com/rappel"),
      where(r))
r, e = ask(R + "/10/LOT1", **EN)
check("a batch of it with its own record and default link: the product's notice, walk-up, rc product",
      where(r) == (307, "https://r.example.com/recall-notice", "walk-up") and e.get("rc") == "product"
      and e.get("lvl") == "", (where(r), e))
check("…Resolution-Anchor names the recalled record", r.headers.get("Resolution-Anchor", "").endswith(R),
      r.headers.get("Resolution-Anchor"))
r, e = ask(R + "/10/LOT1?linkType=gs1:recallStatus", **EN)
check("a request for the batch's recall status: the product's notice, not the batch's own 'not recalled' page",
      where(r)[:2] == (307, "https://r.example.com/recall-notice") and e.get("rc") == "product", (where(r), e))
r, e = ask(R + "/10/LOT1?linkType=gs1:recallstatus", **EN)
check("…asked in lower case too", where(r)[:2] == (307, "https://r.example.com/recall-notice"), where(r))
PORTAL["tenants"].insert_one({"_id": "t", "prefixes": ["950600"], resolution.TENANT_FIELD: True})
resolution.STRICT.forget()
r, e = ask(R + "/10/LOT1?linkType=gs1:recallStatus", **EN)
check("…the strict mode on: the recall is never withheld", where(r)[:2] == (307, "https://r.example.com/recall-notice")
      and e.get("o") == "redirect", (where(r), e))
r, e = ask(R + "/10/LOT1/21/S9", **EN)
check("…a serial of the batch: the notice", where(r)[:2] == (307, "https://r.example.com/recall-notice"), where(r))
PORTAL["tenants"].delete_many({})
resolution.STRICT.forget()
r, e = ask(R + "/10/LOT1?linkType=gs1:pip")
check("any other link type answers as usual (the batch's page), no rc",
      where(r) == (307, "https://r.example.com/lot1-page", "exact") and "rc" not in e, (where(r), e))
r, e = ask(R + "?linkType=gs1:epil")
check("…the leaflet as usual", where(r)[:2] == (307, "https://r.example.com/leaflet") and "rc" not in e, (where(r), e))
r, e = ask(R, accept="application/linkset+json")
text = r.get_data(as_text=True)
check("the linkset lists the notice and says nothing of the recall", r.status_code == 200 and "recall-notice" in text
      and '"recall"' not in text and SINCE not in text and "rc" not in e, (text[:300], e))
status, page = page_of(R + "?linkType=all")
banner = page.find("This product has been recalled")
check("the item's page shows the recall first: a banner naming the product, above every link", status == 200
      and banner >= 0 and banner < page.find('class="item-links"'), page[:800])
m = re.search(r'class="recall-banner".*?href="([^"]+)"', page, re.S)
check("…with the notice's button inside it (a click on gs1:recallStatus)",
      bool(m) and "t=recallStatus" in m.group(1).replace("&amp;", "&"), m.group(1) if m else page[:600])
status, page = page_of(R + "/10/LOT1?linkType=all", "pt-BR")
check("…for a batch of it too, in the reader's language", "Este produto foi objeto de recall" in page, page[:400])

# ---------------------------------------------------------------- a batch's recall
r, e = ask(B + "/10/LOT2")
check("a batch recalled (its record holding the notice only): a plain scan opens it, exact, rc batch",
      where(r) == (307, "https://b.example.com/lot2-notice", "exact") and e.get("rc") == "batch", (where(r), e))
r, e = ask(B + "/10/LOT2/21/S1")
check("…a serial number of that batch: the notice, walk-up", where(r) == (307, "https://b.example.com/lot2-notice",
                                                                          "walk-up"), where(r))
r, e = ask(B + "/10/LOT8")
check("another batch of the product: the product's default link, no rc",
      where(r)[:2] == (307, "https://b.example.com/product") and "rc" not in e, (where(r), e))
r, e = ask(B + "/10/LOT8?linkType=gs1:recallStatus")
check("…its recall status: the product's ('fine')", where(r)[:2] == (307, "https://b.example.com/fine"), where(r))
r, e = ask(B)
check("the product itself: its default link", where(r)[:2] == (307, "https://b.example.com/product") and "rc" not in e,
      (where(r), e))
r, e = ask(B + "/10/LOT2?linkType=gs1:pip")
check("the recalled batch asked for its product page: the product's (its record has none), walk-up",
      where(r) == (307, "https://b.example.com/product", "walk-up") and "rc" not in e, (where(r), e))
status, page = page_of(B + "/10/LOT2?linkType=all")
check("the batch's item's page: the banner names the batch", "This batch has been recalled" in page, page[:400])
r, e = ask(BOTH + "/10/LOT3")
check("a product and its batch both recalled: the batch's notice answers (the most specific recall), rc batch",
      where(r)[:2] == (307, "https://both.example.com/lot3-notice") and e.get("rc") == "batch", (where(r), e))
r, e = ask(BOTH + "/10/LOT4")
check("…another batch: the product's notice, rc product",
      where(r)[:2] == (307, "https://both.example.com/product-notice") and e.get("rc") == "product", (where(r), e))
r, e = ask(OFFREC)
check("a record switched off and recalled: a plain scan opens the notice", where(r)[:2] == (307, "https://offrec.example.com/n")
      and e.get("rc") == "product", (where(r), e))

# ---------------------------------------------------------------- a recall ended
del STORE["01_09506000134451"]["data"][0]["recall"]
r, e = ask(R)
check("the recall ended: a plain scan opens the default link again, no rc",
      where(r)[:2] == (307, "https://r.example.com/product") and "rc" not in e, (where(r), e))
r, e = ask(R + "/10/LOT1?linkType=gs1:recallStatus")
check("…the batch's own recall status answers again", where(r)[:2] == (307, "https://r.example.com/lot1-not-recalled"),
      where(r))
r, e = ask(R + "?linkType=gs1:recallStatus", **EN)
check("…the product's notice stays its recall status", where(r)[:2] == (307, "https://r.example.com/recall-notice"),
      where(r))
web_logic.now_instant = lambda: "2026-11-30T00:00:00Z"
STORE["01_09506000134451"]["data"][0]["recall"] = {"since": SINCE}
r, e = ask(R)
check("a recall whose notice has not yet started: the plain scan is answered as without it (the default link)",
      where(r)[:2] == (307, "https://r.example.com/product") and "rc" not in e, (where(r), e))

check("the request log knows the three values of dt and the two of rc",
      request_log.DATES == ("off", "ended", "scheduled") and request_log.RECALLS == ("product", "batch"))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
