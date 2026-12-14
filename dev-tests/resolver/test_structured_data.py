"""
The item's page's structured data in the GS1 Web Vocabulary (Documentation/adr/0080-structured-data-web-vocabulary.md):
a GTIN's page carries, after the linkset's JSON-LD, a second block describing the product (gs1:Product: its address,
GTIN, batch and serial, name, brand) and its brand owner (gs1:Organization from the published details of ADR 0079,
exactly what the block About the brand owner shows); every class and property is checked against the vocabulary's
definitions (dev-tests/resolver/gs1voc-terms.json, written by gen_gs1voc_terms.py from the vocabulary 1.19). No
Docker, no MongoDB: documents are authored with the real data entry code and resolved with the real web server code
through Flask's test client; the portal's branding, tenants and settings are in mongomock.

  pip install -r web_server/src/requirements.txt mongomock
  python dev-tests/resolver/test_structured_data.py
"""
import copy
import importlib
import json
import os
import re
import sys
import types

import mongomock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))

# ---------------------------------------------------------------- stubs and authoring (as test_landing.py)
fake_mongo = types.ModuleType("mongo_db_init")
fake_mongo.mongo = None
fake_mongo.init_mongo = lambda app: None
sys.modules["mongo_db_init"] = fake_mongo
sys.path.insert(0, os.path.join(REPO, "data_entry_server", "src"))
sys.modules["data_entry_db"] = types.ModuleType("data_entry_db")
data_entry = importlib.import_module("data_entry_logic")
DB = {}


def author(doc):
    result = data_entry._author_db_linkset_document(doc)
    assert result["response_status"] == 200, result
    document = result["data"]
    if document["_id"] in DB:
        DB[document["_id"]]["data"].extend(document["data"])
    else:
        DB[document["_id"]] = document


sys.path.pop(0)
sys.modules.pop("data_entry_logic")
sys.path.insert(0, os.path.join(REPO, "web_server", "src"))
web_db = types.ModuleType("web_db")
web_db.read_document = lambda anchor: (
    {"response_status": 200, "data": copy.deepcopy(DB[anchor.replace("/", "_").lstrip("_")])}
    if anchor.replace("/", "_").lstrip("_") in DB else {"response_status": 404, "error": "nf"})
sys.modules["web_db"] = web_db
os.environ["FQDN"] = "id.example.org"
os.environ["MONGO_URI"] = "mongodb://unused"
os.environ.pop("PORTAL_DB_NAME", None)
os.environ.pop("RESOLVER_VERIFIED_BY_GS1_URL", None)
import web_logic  # noqa: E402
import request_log  # noqa: E402
import domains  # noqa: E402
import landing  # noqa: E402
import web_pages  # noqa: E402

web_logic._call_gs1_toolkit = lambda s: True
EVENTS = mongomock.MongoClient()["resolver_log"]["requests"]
request_log.WRITER.collection = lambda: EVENTS
PORTAL = mongomock.MongoClient()["resolver_portal"]
domains.MAP.database = lambda: PORTAL
landing.BRANDS.database = lambda: PORTAL
web_pages.APPEARANCE.database = lambda: PORTAL
from __init__ import create_app  # noqa: E402

client = create_app().test_client()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


VOC = json.load(open(os.path.join(HERE, "gs1voc-terms.json"), encoding="utf-8"))
NAMES = json.load(open(os.path.join(REPO, "web_server", "src", "country_names.json"), encoding="utf-8"))

COFFEE = "/01/07891234500014"            # prefix 7891234 (Acme), brand of 789123450 'Acme Coffee'
TEA = "/01/07891234600011"               # prefix 7891234 only: Acme's brand 'Acme Foods'
PLAIN = "/01/07891234700018"             # Acme, a record without a description
OPER = "/01/09506000134352"              # no organisation: the installation's brand
GLN = "/414/7891234000006"
PAGE = "?linkType=linkset&view=page"


def pip(host, lang="en"):
    return {"linktype": "gs1:pip", "href": f"https://{host}/{lang}", "title": "Product page", "type": "text/html",
            "hreflang": [lang]}


author({"anchor": COFFEE, "itemDescription": "Acme coffee", "defaultLinktype": "gs1:pip",
        "links": [pip("acme.example.com")]})
author({"anchor": COFFEE, "qualifiers": [{"10": "LOT 1/A"}], "itemDescription": "Acme coffee, lot 1",
        "defaultLinktype": "gs1:pip", "links": [pip("acme.example.com", "pt")]})
author({"anchor": TEA, "itemDescription": "Acme tea </script><b>x</b>", "defaultLinktype": "gs1:pip",
        "links": [pip("acme.example.com")]})
author({"anchor": PLAIN, "itemDescription": "", "defaultLinktype": "gs1:pip", "links": [pip("acme.example.com")]})
author({"anchor": OPER, "itemDescription": "Operator item", "defaultLinktype": "gs1:pip",
        "links": [pip("oper.example.com")]})
author({"anchor": GLN, "itemDescription": "Acme plant", "defaultLinktype": "gs1:pip",
        "links": [pip("acme.example.com")]})
PORTAL["tenants"].insert_one({"_id": "t-acme", "name": "Acme", "prefixes": ["7891234"]})
PORTAL["domains"].insert_one({"_id": "id.operator.example", "mode": "direct", "stem": "", "verified": True})
PORTAL["branding"].insert_many([
    {"_id": "7891234", "tenant": "t-acme", "name": "Acme Foods", "colour": "#FFE66D", "accent": "#123456"},
    {"_id": "789123450", "tenant": "t-acme", "name": "Acme Coffee", "colour": "#3B1F0E", "accent": "#C8A27A"},
    {"_id": "*", "name": "The Operator", "colour": "#002C6C", "accent": "#F26334"},
])
DETAILS = {"legalName": "Acme Foods Ltda.", "gln": "7891234000006", "registration": "12.345.678/0001-90",
           "street": "Rua A, 1\nBloco 2", "postalCode": "01000-000", "locality": "São Paulo", "region": "SP",
           "country": "BR", "email": "sac@acme.example", "telephone": "+55 (11) 4000-1234",
           "website": "https://www.acme.example/", "published": False}
PORTAL["tenants"].update_one({"_id": "t-acme"}, {"$set": {"details": DETAILS}})

MOBILE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"
SEEN = []                                   # every product block read, for the vocabulary's check


def blocks(path, host=None, language="en-GB"):
    """The page's JSON-LD blocks, parsed, and the page."""
    headers = {"Accept": "text/html", "User-Agent": MOBILE, "Accept-Language": language}
    if host:
        headers["X-Forwarded-Host"] = host
    landing.BRANDS.forget()
    r = client.get("/api" + path, headers=headers)
    html = r.get_data(as_text=True)
    raw = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    found = [json.loads(text) for text in raw]
    SEEN.extend(b for b in found if b.get("@type") == "gs1:Product")
    return found, html, r


def product(path, **kwargs):
    found, html, r = blocks(path, **kwargs)
    return next((b for b in found if b.get("@type") == "gs1:Product"), None), found, html


# ---------------------------------------------------------------- the block
p, found, html = product(COFFEE + PAGE)
check("a GTIN's page: two JSON-LD blocks, the linkset's first, then the product's", len(found) == 2
      and "linkset" in found[0] and found[1].get("@type") == "gs1:Product", [list(b)[:4] for b in found])
check("…its context written in it (gs1 = https://ref.gs1.org/voc/, xsd), nothing to load",
      p and p["@context"] == {"gs1": "https://ref.gs1.org/voc/", "xsd": "http://www.w3.org/2001/XMLSchema#"},
      p and p.get("@context"))
check("…identified by the request's Digital Link URI, the same as the linkset's",
      p and p["@id"] == "https://id.example.org" + COFFEE == found[0]["@id"], (p or {}).get("@id"))
check("…the GTIN in 14 digits", p and p["gs1:gtin"] == "07891234500014")
check("…the name the page takes as its title", p and p.get("gs1:productName") == "Acme coffee"
      and "<title>Acme coffee" in html)
check("…the brand of the longest prefix (Acme Coffee)",
      p and p.get("gs1:brand") == {"@type": "gs1:Brand", "gs1:brandName": "Acme Coffee"}, p and p.get("gs1:brand"))
check("…no brand owner while nothing is published", p and "gs1:brandOwner" not in p)
check("…no batch or serial the request does not name", p and "gs1:hasBatchLotNumber" not in p
      and "gs1:hasSerialNumber" not in p)
check("…data, not a script: no nonce on it", '<script type="application/ld+json">' in html
      and not re.search(r'<script[^>]*nonce=[^>]*application/ld\+json', html)
      and not re.search(r'<script type="application/ld\+json"[^>]*nonce=', html))

p, _, _ = product(COFFEE + "/10/LOT%201%2FA" + PAGE)
check("a batch: its address, its lot (decoded) and the batch's description",
      p and p["@id"] == "https://id.example.org" + COFFEE + "/10/LOT%201%2FA"
      and p.get("gs1:hasBatchLotNumber") == "LOT 1/A" and p.get("gs1:productName") == "Acme coffee, lot 1", p)
p, _, _ = product(COFFEE + "/21/SN-9" + PAGE)
check("a serial the product's record answers: its serial number, the product's description",
      p and p.get("gs1:hasSerialNumber") == "SN-9" and p.get("gs1:productName") == "Acme coffee"
      and p["@id"].endswith(COFFEE + "/21/SN-9"), p)
p, _, _ = product(PLAIN + PAGE)
check("a record without a description: no product name (the page's generic title is not a name)",
      p and "gs1:productName" not in p and p["gs1:gtin"] == "07891234700018", p)

p, _, html = product(TEA + PAGE)
check("a value cannot close the element: '<' written \\u003c, read back as written",
      p and p.get("gs1:productName") == "Acme tea </script><b>x</b>" and "\\u003c/script>" in html
      and "</script><b>x" not in html, p and p.get("gs1:productName"))
check("…the prefix's brand (Acme Foods)", p and p["gs1:brand"]["gs1:brandName"] == "Acme Foods")

# ---------------------------------------------------------------- the brand owner (ADR 0079's published details)
PORTAL["tenants"].update_one({"_id": "t-acme"}, {"$set": {"details.published": True}})
p, _, html = product(COFFEE + PAGE)
owner = (p or {}).get("gs1:brandOwner") or {}
check("published: the brand owner, a gs1:Organization", owner.get("@type") == "gs1:Organization"
      and 'class="item-owner"' in html, owner)
check("…its legal name and the GLN of the legal entity (gs1:partyGLN)",
      owner.get("gs1:organizationName") == "Acme Foods Ltda." and owner.get("gs1:partyGLN") == "7891234000006"
      and "gs1:globalLocationNumber" not in owner)
check("…the registration number as written, without a type",
      owner.get("gs1:additionalOrganizationID") == {"@type": "gs1:OrganizationID_Details",
                                                     "gs1:organizationID": "12.345.678/0001-90"})
check("…the postal address, the street's lines joined, the country as its ISO 3166-1 code",
      owner.get("gs1:address") == {"@type": "gs1:PostalAddress", "gs1:streetAddress": "Rua A, 1, Bloco 2",
                                   "gs1:postalCode": "01000-000", "gs1:addressLocality": "São Paulo",
                                   "gs1:addressRegion": "SP",
                                   "gs1:addressCountry": {"@type": "gs1:Country", "gs1:countryCode": "BR"}},
      owner.get("gs1:address"))
check("…the contact point (e-mail and telephone as written) and the website as a node",
      owner.get("gs1:contactPoint") == {"@type": "gs1:ContactPoint", "gs1:email": "sac@acme.example",
                                        "gs1:telephone": "+55 (11) 4000-1234"}
      and owner.get("gs1:homepage") == {"@id": "https://www.acme.example/"}, owner)
check("…nothing the block About the brand owner does not show: no 'published' flag, no other field",
      "published" not in json.dumps(owner) and set(owner) == {
          "@type", "gs1:organizationName", "gs1:partyGLN", "gs1:additionalOrganizationID", "gs1:address",
          "gs1:contactPoint", "gs1:homepage"}, sorted(owner))
check("…no language tag anywhere: the texts' language is not known (ADR 0080 section 4)",
      "@language" not in json.dumps(p))
same = [product(COFFEE + PAGE, language=tag)[0] for tag in ("pt-BR", "ar", "ja")]
check("…the same block whatever the page's language (pt-BR, ar, ja)", all(b == p for b in same))
p, _, _ = product(TEA + PAGE)
check("…every key of the organisation carries it", (p or {}).get("gs1:brandOwner") == owner)

p, _, _ = product(OPER + PAGE)
check("a key no organisation holds: no brand (the installation's is the operator's look), no owner unpublished",
      p and "gs1:brand" not in p and "gs1:brandOwner" not in p, p)
PORTAL["settings"].insert_one({"_id": "organisation.details", "value": {"details": {
    "legalName": "The Operator S.A.", "country": "FR", "website": "http://operator.example", "published": True}}})
p, _, _ = product(OPER + PAGE)
check("…the operator's published details as its brand owner, as the page shows them (an http website left out)",
      p and p.get("gs1:brandOwner") == {"@type": "gs1:Organization", "gs1:organizationName": "The Operator S.A.",
                                        "gs1:address": {"@type": "gs1:PostalAddress", "gs1:addressCountry": {
                                            "@type": "gs1:Country", "gs1:countryCode": "FR"}}}, p)
PORTAL["settings"].delete_one({"_id": "organisation.details"})
PORTAL["tenants"].update_one({"_id": "t-acme"}, {"$set": {"details": {"published": True, "email": "x@acme.example"}}})
p, _, _ = product(COFFEE + PAGE)
check("published with one field: only it (a contact point with the e-mail address)",
      p and p.get("gs1:brandOwner") == {"@type": "gs1:Organization", "gs1:contactPoint": {
          "@type": "gs1:ContactPoint", "gs1:email": "x@acme.example"}}, p and p.get("gs1:brandOwner"))
PORTAL["tenants"].update_one({"_id": "t-acme"}, {"$set": {"details": {"published": True}}})
p, _, _ = product(COFFEE + PAGE)
check("published without a field: no brand owner", p and "gs1:brandOwner" not in p)
PORTAL["tenants"].update_one({"_id": "t-acme"}, {"$set": {"details": {**DETAILS, "published": True}}})

# ---------------------------------------------------------------- where it is, and where not
found, html, r = blocks(GLN + PAGE)
check("a GLN's page: the linkset's block only (other keys are not described)", r.status_code == 200
      and len(found) == 1 and "linkset" in found[0], [list(b)[:3] for b in found])
r = client.get("/api" + COFFEE + "?linkType=linkset", headers={"Accept": "application/ld+json", "User-Agent": "curl/8"})
check("the linkset asked as JSON-LD stays the linkset (section 2.10)", r.status_code == 200
      and "linkset" in (r.get_json(silent=True) or {}) and "gs1:Product" not in r.get_data(as_text=True))
found, html, r = blocks(OPER + PAGE, host="id.operator.example")
p = next((b for b in found if b.get("@type") == "gs1:Product"), {})
check("on another name of the resolver: the product's address on it, as the linkset's", len(found) == 2
      and p.get("@id") == "https://id.operator.example" + OPER == found[0].get("@id"), (r.status_code, p.get("@id")))
with client.application.test_request_context("/"):
    gtins = [(landing.structured_data(f"/01/{v}", None, None, None, None) or {}).get("gs1:gtin")
             for v in ("12345670", "614141000036", "5901234123457")]
    others = [landing.structured_data(path, None, "x", None, None) for path in ("/414/7891234000006", "/00/1", "/01")]
    brandless = landing.structured_data("/01/07891234500014", None, None, {"_id": "789", "name": ""}, None)
check("structured_data(): a GTIN of 8, 12 or 13 digits padded to 14", gtins == ["00000012345670", "00614141000036", "05901234123457"], gtins)
check("…None for a key that is not a GTIN", others == [None, None, None], others)
check("…no gs1:brand for a brand without a name", brandless and "gs1:brand" not in brandless, brandless)
check("_organization(): None without a field; an empty street line dropped", landing._organization({}) is None
      and landing._organization({"street": "A\n\n  B  "}) == {"@type": "gs1:Organization", "gs1:address": {
          "@type": "gs1:PostalAddress", "gs1:streetAddress": "A, B"}})

# ---------------------------------------------------------------- against the vocabulary's definitions
check(f"the vocabulary's extract: version {VOC['version']} of {VOC['modified']}, its source's SHA-256 kept",
      VOC["version"] == "1.19" and re.fullmatch(r"[0-9a-f]{64}", VOC.get("sha256", ""))
      and VOC["source"] == "https://ref.gs1.org/voc/data/gs1Voc.jsonld" and len(VOC["properties"]) > 500)


def ancestors(cls):
    seen, todo = set(), [cls]
    while todo:
        item = todo.pop()
        if item not in seen:
            seen.add(item)
            todo += VOC["classes"].get(item, {}).get("subClassOf", [])
    return seen | {"owl:Thing"}


problems, used = [], set()


def walk(node, where):
    kind = node.get("@type")
    if kind not in VOC["classes"]:
        problems.append(f"{where}: {kind} is not a class of the vocabulary")
        return
    for key, value in node.items():
        if key.startswith("@"):
            continue
        used.add(key)
        prop = VOC["properties"].get(key)
        if prop is None:
            problems.append(f"{where}: {key} is not a property of the vocabulary")
            continue
        if not ancestors(kind) & set(prop["domain"]):
            problems.append(f"{where}: {key}'s domain {prop['domain']} does not include {kind}")
        if prop["kind"] == "object":
            if not isinstance(value, dict):
                problems.append(f"{where}: {key} is an object property, given a literal")
            elif "@type" in value:
                if not ancestors(value["@type"]) & set(prop["range"]):
                    problems.append(f"{where}: {key}'s range {prop['range']} does not include {value['@type']}")
                walk(value, f"{where} > {key}")
            elif set(value) != {"@id"} or "xsd:anyURI" not in prop["range"]:
                problems.append(f"{where}: {key} given {value}, its range {prop['range']}")
        elif not isinstance(value, str) or not value:
            problems.append(f"{where}: {key} is a datatype property, given {value!r}")
        elif not set(prop["range"]) & {"xsd:string", "rdf:langString"}:
            problems.append(f"{where}: {key}'s range {prop['range']} is not text")


for block in SEEN:
    walk(block, block["@id"])
check(f"every class and property the pages wrote is the vocabulary's, in its domain and range "
      f"({len(SEEN)} blocks, {len(used)} properties)", SEEN and not problems, problems[:5])
check("…every property of ADR 0080 section 3 was seen in a block", {
    "gs1:gtin", "gs1:hasBatchLotNumber", "gs1:hasSerialNumber", "gs1:productName", "gs1:brand", "gs1:brandName",
    "gs1:brandOwner", "gs1:organizationName", "gs1:partyGLN", "gs1:additionalOrganizationID", "gs1:organizationID",
    "gs1:address", "gs1:streetAddress", "gs1:postalCode", "gs1:addressLocality", "gs1:addressRegion",
    "gs1:addressCountry", "gs1:countryCode", "gs1:contactPoint", "gs1:email", "gs1:telephone",
    "gs1:homepage"} <= used, sorted(used))
codes = {b["gs1:brandOwner"]["gs1:address"]["gs1:addressCountry"]["gs1:countryCode"] for b in SEEN
         if "gs1:address" in b.get("gs1:brandOwner", {}) and "gs1:addressCountry" in b["gs1:brandOwner"]["gs1:address"]}
check("…every country code one the portal offers", codes and codes <= set(NAMES["en-GB"]), codes)
check("…every GTIN 14 digits", all(re.fullmatch(r"\d{14}", b["gs1:gtin"]) for b in SEEN))
mutated = copy.deepcopy(SEEN[0])
mutated["gs1:globalLocationNumbr"] = "1"
mutated["gs1:brand"] = "Acme"
problems = []
walk(mutated, "mutated")
check("…the check itself fails on an unknown property and on a literal where a node is due", len(problems) == 2,
      problems)

print(f"\n{'FAILED' if failures else 'ALL PASSED'}: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
