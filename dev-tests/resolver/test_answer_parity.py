"""
The map of a record's answers against the resolver's own code (Documentation/adr/0082-answer-map.md section 8): records
authored with the real data entry code, read back as the portal reads them (the v3 format), the map built by
portal/answers.py, and every request of every map asked of the real resolver (web_logic.read_document()), with the
strict mode on and off: the same status, the same link (or links of a choice), the same level that answered, the same
match, the same outcome (unknown, noLink, withheld) and the same recall. Keys: language variants, a batch with its own
leaflet, a serial record, a recall of a product and of a batch, a record switched off, links outside their dates, the
item's page as explicit default, a template batch.

  pip install -r web_server/src/requirements.txt -r portal/requirements.txt
  python dev-tests/resolver/test_answer_parity.py
"""
import copy
import importlib
import os
import sys
import types
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))

# ---------------------------------------------------------------- the data entry code and the resolver's (as test_landing.py)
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
import web_logic  # noqa: E402
import resolution as web_resolution  # noqa: E402

web_logic._call_gs1_toolkit = lambda s: True
web_logic._test_gs1_digital_link_syntax = lambda s: True
sys.path.pop(0)

# ---------------------------------------------------------------- the portal's answers.py, beside the resolver's modules
shadowed = {name: sys.modules.pop(name) for name in ("resolution", "domains") if name in sys.modules}
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ.setdefault("PORTAL_CONFIG_DIR", __import__("tempfile").mkdtemp())
sys.path.insert(0, os.path.join(REPO, "portal"))
import answers  # noqa: E402
sys.path.pop(0)
sys.modules.update(shadowed)

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def instant(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def link(t, href, title, lang, **extra):
    return {"linktype": t, "href": href, "title": title, "type": "text/html", "hreflang": lang if isinstance(lang, list)
            else [lang], **extra}


# ---------------------------------------------------------------- the keys
A = "/01/09506000134352"      # languages, a batch with its own leaflet, a serial record
author({"anchor": A, "itemDescription": "Product A", "defaultLinktype": "gs1:pip", "links": [
    link("gs1:pip", "https://a.example/pt", "Página", "pt"), link("gs1:pip", "https://a.example/en", "Page", "en"),
    link("gs1:epil", "https://a.example/leaflet.pdf", "Leaflet", "pt"),
    link("gs1:instructions", "https://a.example/ifu-pt", "Instruções", "pt"),
    link("gs1:instructions", "https://a.example/ifu-es", "Instrucciones", "es"),
    link("gs1:support", "https://a.example/support-pt", "Suporte", "pt"),
    link("gs1:support", "https://a.example/support", "Support", "und")]})
author({"anchor": A, "qualifiers": [{"10": "L1"}], "itemDescription": "Batch L1", "defaultLinktype": "gs1:pip",
        "links": [link("gs1:pip", "https://a.example/L1", "Batch page", "pt"),
                  link("gs1:epil", "https://a.example/L1.pdf", "Batch leaflet", "pt")]})
author({"anchor": A, "qualifiers": [{"10": "L1"}, {"21": "S9"}], "itemDescription": "Serial S9",
        "defaultLinktype": "gs1:pip", "links": [link("gs1:pip", "https://a.example/S9", "Unit", "pt")]})
B = "/01/09506000134376"      # a product recalled; a batch recalled with its notice only
author({"anchor": B, "itemDescription": "Product B", "defaultLinktype": "gs1:pip", "recall": {"since": instant(-2)},
        "links": [link("gs1:pip", "https://b.example/", "Page", "pt"),
                  link("gs1:recallStatus", "https://b.example/recall-pt", "Recall", "pt"),
                  link("gs1:recallStatus", "https://b.example/recall-en", "Recall", "en")]})
author({"anchor": B, "qualifiers": [{"10": "R1"}], "itemDescription": "Batch R1", "defaultLinktype": "gs1:pip",
        "recall": {"since": instant(-1)},
        "links": [link("gs1:recallStatus", "https://b.example/R1-recall", "Batch recall", "pt")]})
author({"anchor": B, "qualifiers": [{"10": "R2"}], "itemDescription": "Batch R2", "defaultLinktype": "gs1:pip",
        "recall": {"since": instant(3)},
        "links": [link("gs1:pip", "https://b.example/R2", "R2", "pt"),
                  link("gs1:recallStatus", "https://b.example/R2-recall", "Later recall", "pt")]})
C = "/01/09506000134383"      # switched off, links outside their dates
author({"anchor": C, "itemDescription": "Product C", "defaultLinktype": "gs1:pip", "links": [
    link("gs1:pip", "https://c.example/v1", "Old", "pt", validUntil=instant(-5)),
    link("gs1:pip", "https://c.example/v2", "Current", "pt", validFrom=instant(-5)),
    link("gs1:epil", "https://c.example/old.pdf", "Ended leaflet", "pt", validUntil=instant(-1)),
    link("gs1:promotion", "https://c.example/promo", "Promotion", "pt", validFrom=instant(10)),
    link("gs1:safetyInfo", "https://c.example/safety", "Safety", "pt")]})
author({"anchor": C, "qualifiers": [{"10": "OFF1"}], "itemDescription": "Batch off", "defaultLinktype": "gs1:pip",
        "switchedOff": instant(-1), "links": [link("gs1:pip", "https://c.example/OFF1", "Batch page", "pt"),
                                              link("gs1:epil", "https://c.example/OFF1.pdf", "Leaflet", "pt")]})
D = "/01/09506000134390"      # the item's page as explicit default; a template batch
author({"anchor": D, "itemDescription": "Product D", "defaultLinktype": "gs1:defaultLink", "links": [
    link("gs1:defaultLink", f"https://id.example.org{D}?linkType=linkset&view=page", "Item page", "und"),
    link("gs1:pip", "https://d.example/", "Page", "pt")]})
author({"anchor": D, "qualifiers": [{"10": "{0}"}], "itemDescription": "Any batch", "defaultLinktype": "gs1:defaultLink",
        "links": [link("gs1:defaultLink", "https://d.example/batch/{0}", "Batch", "pt"),
                  link("gs1:epil", "https://d.example/leaflet/{0}.pdf", "Leaflet", "pt")]})
E = "/01/09506000134406"      # a key alone with one link, and a variant record
author({"anchor": E, "itemDescription": "Product E", "defaultLinktype": "gs1:pip",
        "links": [link("gs1:pip", "https://e.example/", "Page", "pt"),
                  link("gs1:pip", "https://e.example/any", "Any language", "und")]})
author({"anchor": E, "qualifiers": [{"22": "V1"}], "itemDescription": "Variant V1", "defaultLinktype": "gs1:pip",
        "links": [link("gs1:pip", "https://e.example/V1", "Variant", "pt"),
                  link("gs1:smpc", "https://e.example/V1-smpc", "SmPC", "pt")]})
author({"anchor": E, "qualifiers": [{"22": "V1"}, {"10": "B1"}], "itemDescription": "Variant V1, batch B1",
        "defaultLinktype": "gs1:pip", "links": [link("gs1:pip", "https://e.example/V1-B1", "Batch", "pt")]})
author({"anchor": E, "qualifiers": [{"21": "S7"}], "itemDescription": "Unit S7", "defaultLinktype": "gs1:pip",
        "links": [link("gs1:pip", "https://e.example/S7", "Unit", "pt")]})


def entries_of(anchor):
    """The key's records as the portal reads them (GET /api/<key> of the data entry API: the v3 format)."""
    return data_entry._convert_mongo_linkset_to_v3(copy.deepcopy(DB[anchor.strip("/").replace("/", "_")]))


def resolve(anchor, request, linktype, language, linkset, strict_on):
    qualifier_path = "".join(f"/{ai}/{answers_quote(v)}" for ai, v in request) or None
    path_qualifiers = web_logic._parse_qualifier_path(qualifier_path)
    asked = None if linktype is None else web_logic.normalise_linktype(linktype)
    strict = strict_on and not linkset and web_resolution.applies(asked, path_qualifiers)
    result, _ = web_logic.read_document(anchor, anchor.strip("/").replace("/", "_"), qualifier_path, linktype,
                                        [language] if language else ["und"], None, None, linkset, strict=strict,
                                        offer_choice=False)
    return result


def answers_quote(value):
    from urllib.parse import quote
    return quote(value, safe="")


compared, kinds, differences = 0, set(), []
for anchor in (A, B, C, D, E):
    entries = entries_of(anchor)
    default = entries[0].get("defaultLinktype")
    records = [answers.gs1.pairs_from(e.get("qualifiers")) for e in entries]
    for pairs in records:
        if any(str(v).startswith("{") for _, v in pairs):
            pairs = [(ai, "T42") for ai, _ in pairs]          # a batch the template answers
        for strict_on in (False, True):
            built = answers.build(anchor, entries, default, pairs, strict_on)
            for line in built["lines"]:
                request = [tuple(p) for p in line["request"]["qualifiers"]]
                mine = line["answer"]
                theirs = resolve(anchor, request, line["request"]["linkType"], line["request"]["language"],
                                 line["request"]["kind"] == "linkset", strict_on)
                compared += 1
                kinds.add(mine["kind"])
                status = theirs["response_status"]
                where = (anchor, pairs, strict_on, line["request"]["kind"], line["request"]["linkType"],
                         line["request"]["language"])
                if status != mine["status"]:
                    differences.append((where, "status", status, mine["status"]))
                    continue
                if status == 307 and theirs["data"].get("href") != (mine["link"] or {}).get("href"):
                    differences.append((where, "link", theirs["data"].get("href"), mine["link"]))
                if status == 300 and len(theirs["data"]) != mine["count"]:
                    differences.append((where, "choice", len(theirs["data"]), mine["count"]))
                if status in (300, 307):
                    answered = theirs.get("_anchor", "")[len(anchor):]
                    mine_level = "".join(f"/{ai}/{web_logic._encode(v)}" for ai, v in
                                         sorted((mine["level"] or []),
                                                key=lambda p: web_logic._QUALIFIER_ORDER.index(p[0])))
                    if answered != mine_level and not any(str(v).startswith("{") for e in entries
                                                          for q in (e.get("qualifiers") or []) for v in q.values()):
                        differences.append((where, "level", answered, mine_level))
                    if theirs.get("_match") != mine["match"]:
                        differences.append((where, "match", theirs.get("_match"), mine["match"]))
                    if (theirs.get("_recall") or None) != (mine["recall"] or None):
                        differences.append((where, "recall", theirs.get("_recall"), mine["recall"]))
                    if sorted(theirs.get("_fallback") or []) != sorted(mine["fallback"]):
                        differences.append((where, "fallback", theirs.get("_fallback"), mine["fallback"]))
                if status == 404:
                    outcome = theirs.get("_outcome")
                    expected = {"unknown": "unknown", "noLink": "noLink", "withheld": "withheld"}.get(mine["kind"])
                    if outcome != expected:
                        differences.append((where, "outcome", outcome, mine["kind"]))
                    if (theirs.get("_dates") or None) != (mine["dates"] or None):
                        differences.append((where, "dates", theirs.get("_dates"), mine["dates"]))
check(f"the map's answers are the resolver's: {compared} requests on 5 keys, strict mode on and off "
      f"(status, link, choice, level, match, recall, language, outcome, dates)", compared > 150 and not differences,
      differences[:5])
check(f"…every kind of answer compared ({', '.join(sorted(kinds))})",
      {"redirect", "choice", "linkset", "recall", "noLink", "withheld"} <= kinds, sorted(kinds))

# ---------------------------------------------------------------- a request of each rule, one by one
ea = entries_of(A)
da = ea[0]["defaultLinktype"]


def one(anchor, request, linktype=None, language=None, linkset=False, strict=False):
    entries = entries_of(anchor)
    mine = answers.answer(entries, entries[0]["defaultLinktype"], request, linktype, language, linkset, strict)
    theirs = resolve(anchor, request, linktype, language, linkset, strict)
    return mine, theirs


m, t = one(A, [("10", answers.NONE_VALUE)])
check("a batch without a record walks up to the product's default link, as the resolver",
      m["status"] == t["response_status"] == 307 and m["link"]["href"] == t["data"]["href"] == "https://a.example/pt"
      and m["match"] == t["_match"] == "walk-up")
m, t = one(A, [("10", "L1"), ("21", answers.NONE_VALUE)])
check("…a serial number without a record, to its batch", m["link"]["href"] == t["data"]["href"] == "https://a.example/L1")
m, t = one(A, [], language="en")
check("…the key in English: the English variant of the default type", m["link"]["href"] == t["data"]["href"]
      == "https://a.example/en")
m, t = one(A, [], "gs1:instructions", language="fr")
check("…two links in no language asked: a choice (300) with the language not served",
      m["status"] == t["response_status"] == 300 and m["fallback"] == t["_fallback"] == ["language"])
m, t = one(A, [("10", answers.NONE_VALUE)], "gs1:epil", strict=True)
check("…the strict mode withholds the product's leaflet from a batch without its own",
      m["kind"] == "withheld" and t["_outcome"] == "withheld" and m["status"] == t["response_status"] == 404)
m, t = one(B, [("10", "R2")])
check("…a batch whose recall starts later: the product's recall answers its plain scan, a choice of the notice's two "
      "languages", m["kind"] == "choice" and m["recall"] == t.get("_recall") == "product"
      and m["status"] == t["response_status"] == 300 and len(m["links"]) == len(t["data"]) == 2)
m, t = one(A, [], "gs1:support", language="fr")
check("…a language not served: the link in no language in particular, not a choice", m["status"] == t["response_status"]
      == 307 and m["link"]["href"] == t["data"]["href"] == "https://a.example/support")
m, t = one(E, [])
check("…no Accept-Language: the default type's link in no language in particular decides the variant",
      m["link"]["href"] == t["data"]["href"] == "https://e.example/any")
m, t = one(E, [("22", "V1"), ("10", "B1"), ("21", "S7")])
check("…a serial number's record outranks a variant and batch's with more qualifiers (rule 4), and answers exact",
      m["link"]["href"] == t["data"]["href"] == "https://e.example/S7" and m["match"] == t["_match"] == "exact")
m, t = one(C, [])
check("…validity dates: the current version of the default link", m["link"]["href"] == t["data"]["href"]
      == "https://c.example/v2")
m, t = one(C, [], "gs1:epil")
check("…a leaflet past its end: 404 noLink, dt ended", m["status"] == t["response_status"] == 404
      and m["dates"] == t["_dates"] == "ended")
m, t = one(C, [("10", "OFF1")])
check("…a batch switched off: its default link set aside, the product's answers (walk-up, dt off)",
      m["link"]["href"] == t["data"]["href"] == "https://c.example/v2" and m["dates"] == t["_dates"] == "off")
m, t = one(D, [("10", "B7")])
check("…a template batch: the batch's value in its link", m["link"]["href"] == t["data"]["href"]
      == "https://d.example/batch/B7")
m, t = one(D, [])
check("…the item's page as the explicit default", m["link"]["href"] == t["data"]["href"]
      and "view=page" in m["link"]["href"])

# ---------------------------------------------------------------- mutations of the mirror are seen (the comparison fails)
saved = answers.match
answers.match = lambda request, record: "exact"
built = answers.build(A, ea, da, [], False)
answers.match = saved
mine = next(l for l in built["lines"] if l["request"]["kind"] == "otherBatch")["answer"]
theirs = resolve(A, [("10", answers.NONE_VALUE)], None, None, False, False)
check("the comparison sees a mirror that differs (every answer called exact)", mine["match"] != theirs["_match"])

print(f"\n{'FAILED' if failures else 'ALL PASSED'}: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
