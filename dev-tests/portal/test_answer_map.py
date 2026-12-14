#!/usr/bin/env python3
"""
The map of a record's answers, in the portal (Documentation/adr/0082-answer-map.md): GET /portal/api/record/answers
for anyone who may open the record (a reader too; another organisation's code refused), the kinds of request it draws
in their order (the code, its other languages, the record open, a batch and a serial number without a record, each
link type, a safety-critical type for another batch, the linkset), at most twenty lines; the stations each line passes
and the one that answers; the organisation's strict mode withholding; a recall in effect; the links no line reaches
with their reasons (ended, not started, switched off, another link answers). The answers themselves are compared with
the resolver's code by dev-tests/resolver/test_answer_parity.py.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_answer_map.py
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3471
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_answer_map_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8471", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401
import answers  # noqa: E402
import resolution  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8471"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def signed_in(name):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    return client


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


def instant(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def L(kind, href, lang="pt", **extra):
    return {"linktype": kind, "href": href, "title": kind.split(":")[1], "type": "text/html", "hreflang": [lang], **extra}


def put(value, links, qualifiers=None, **state):
    doc = {"anchor": f"/01/0{value}", "itemDescription": "item", "defaultLinktype": "gs1:pip", "links": links, **state}
    if qualifiers:
        doc["qualifiers"] = qualifiers
    mock_data_entry.upsert(doc)


acme = tenants.create("Acme Pharma", ["7896611"], "root")
beta = tenants.create("Beta Health", ["7896622"], "root")
for name, role, tenant in (("eva", "editor", acme["id"]), ("rui", "reader", acme["id"]), ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False)
A, B, C = gtin("7896611", 1), gtin("7896611", 2), gtin("7896622", 1)
put(A, [L("gs1:pip", "https://acme.example/pt"), L("gs1:pip", "https://acme.example/en", "en"),
        L("gs1:epil", "https://acme.example/leaflet"),
        L("gs1:epil", "https://acme.example/old-leaflet", "pt", validUntil=instant(-3)),
        L("gs1:promotion", "https://acme.example/next", "pt", validFrom=instant(20))])
put(A, [L("gs1:pip", "https://acme.example/L1"), L("gs1:epil", "https://acme.example/L1.pdf")], [{"10": "L1"}])
put(A, [L("gs1:pip", "https://acme.example/OFF"), L("gs1:safetyInfo", "https://acme.example/OFF-safety")],
    [{"10": "OFF"}], switchedOff=instant(-1))
put(B, [L("gs1:pip", "https://acme.example/b"), L("gs1:recallStatus", "https://acme.example/b-recall")],
    recall={"since": instant(-1)})
put(C, [L("gs1:pip", "https://beta.example/c")])
eva, rui, bob = signed_in("eva"), signed_in("rui"), signed_in("bob")


def answers_of(client, value, qualifiers=None):
    q = f"&qualifiers={qualifiers}" if qualifiers else ""
    return client.get(f"/portal/api/record/answers?key=01&value=0{value}{q}")


def line(found, kind, link_type=None):
    return next((l for l in found["lines"] if l["request"]["kind"] == kind
                 and (link_type is None or l["request"]["linkType"] == link_type)), None)


# ================================================================== the route and who may ask
r = answers_of(eva, A, "/10/L1")
m = r.get_json() or {}
check("GET /record/answers: 200 for an editor of the organisation", r.status_code == 200 and m.get("lines"), r.status_code)
check("…a reader too: the map changes nothing", answers_of(rui, A, "/10/L1").status_code == 200)
r = answers_of(bob, A)
check("…another organisation's code refused, as the record itself", r.status_code in (403, 404)
      and r.status_code == bob.get(f"/portal/api/record?key=01&value=0{A}").status_code, r.status_code)
check("…signing in needed", portal.app.test_client().get(f"/portal/api/record/answers?key=01&value=0{A}").status_code
      == 401)
r = eva.get("/portal/api/record/answers?key=01&value=123")
check("…a key that is not valid: refused as GET /record refuses it (422 gtin.length)", r.status_code == 422
      and (r.get_json() or {}).get("code") == "gtin.length", r.status_code)

# ================================================================== the kinds of request
kinds = [l["request"]["kind"] for l in m["lines"]]
check("the lines in order: the code, its other language, the record, another batch, a serial number, each type, the "
      "leaflet for another batch, the linkset last", kinds[:5] == ["key", "language", "record", "otherBatch", "serial"]
      and "type" in kinds and "typeOtherBatch" in kinds and kinds[-1] == "linkset", kinds)
check("…the other language is the code's English link", line(m, "language")["request"]["language"] == "en"
      and line(m, "language")["answer"]["link"]["href"] == "https://acme.example/en")
check("…each link type of the record's chain asked at the record (pip, epil, then the product's promotion)",
      [l["request"]["linkType"] for l in m["lines"] if l["request"]["kind"] == "type"]
      == ["gs1:pip", "gs1:epil", "gs1:promotion"], [l["request"]["linkType"] for l in m["lines"]])
check("…a batch and a serial number without a record carry the placeholder value, not a stored one",
      line(m, "otherBatch")["request"]["qualifiers"] == [["10", answers.NONE_VALUE]]
      and line(m, "serial")["request"]["qualifiers"] == [["10", "L1"], ["21", answers.NONE_VALUE]])
check("the columns: serial number, batch, the code; the batch's column names the record open",
      [t["tier"] for t in m["tiers"]] == ["serial", "batch", "key"]
      and next(t for t in m["tiers"] if t["tier"] == "batch")["open"] == [["10", "L1"]], m["tiers"])
check("…the number of the key's records", m["records"] == 3, m["records"])

k = answers_of(eva, A).get_json()
check("…from the code's own record: another batch and a serial number, both without a record",
      line(k, "otherBatch")["request"]["qualifiers"] == [["10", answers.NONE_VALUE]]
      and line(k, "serial")["request"]["qualifiers"] == [["21", answers.NONE_VALUE]]
      and line(k, "otherBatch")["answer"]["match"] == "walk-up", [l["request"] for l in k["lines"]][:5])

# ================================================================== the answers and the stations
a = line(m, "record")["answer"]
check("the record's scan: 307 to its own page, exact, answered at the batch",
      a["status"] == 307 and a["kind"] == "redirect" and a["link"]["href"] == "https://acme.example/L1"
      and a["match"] == "exact" and a["tier"] == "batch", a)
s = line(m, "otherBatch")
check("another batch: passes the batch without a record, the code answers (walk-up)",
      s["stations"] == [{"tier": "batch", "state": "pass", "reason": "noRecord"}, {"tier": "key", "state": "answer"}]
      and s["answer"]["match"] == "walk-up" and s["answer"]["link"]["href"] == "https://acme.example/pt", s)
s = line(m, "serial")
check("a serial number of the batch: passes the serial number, the batch answers",
      [x["tier"] for x in s["stations"]] == ["serial", "batch"] and s["stations"][1]["state"] == "answer", s["stations"])
s = line(m, "type", "gs1:promotion")
check("the promotion that has not started: passes the batch (nothing of this type) and the code (not started yet): "
      "404 noLink, dt scheduled", s["answer"]["kind"] == "noLink" and s["answer"]["dates"] == "scheduled"
      and s["stations"] == [{"tier": "batch", "state": "pass", "reason": "noLink"},
                            {"tier": "key", "state": "pass", "reason": "scheduled"}], s)
s = line(m, "typeOtherBatch", "gs1:epil")
check("the leaflet for another batch, strict mode off: the product's (walk-up)",
      s["answer"]["kind"] == "redirect" and s["answer"]["link"]["href"] == "https://acme.example/leaflet", s["answer"])
check("…the strict mode off in the map", m["strict"] is False)
check("the linkset: 200, the batch's level first", line(m, "linkset")["answer"]["kind"] == "linkset"
      and line(m, "linkset")["answer"]["tier"] == "batch")

# ================================================================== the links no line reaches
why = {(u["link"]["href"], u["reason"]) for u in m["unreached"]}
check("unreached: the product's leaflet past its end (ended, with the date)",
      ("https://acme.example/old-leaflet", "ended") in why
      and next(u for u in m["unreached"] if u["reason"] == "ended")["since"][:10] == instant(-3)[:10],
      sorted(why))
check("…the promotion not started yet (scheduled, from its start)", ("https://acme.example/next", "scheduled") in why)
check("…every link a line ends on is left out (the pages, the batch's leaflet, the product's leaflet)",
      not {h for h, _ in why} & {"https://acme.example/pt", "https://acme.example/en", "https://acme.example/L1",
                                 "https://acme.example/L1.pdf", "https://acme.example/leaflet"}, sorted(why))

# ================================================================== the strict mode, a record switched off, a recall
resolution.set_strict(acme["id"], True, "root")
m = answers_of(eva, A, "/10/L1").get_json()
s = line(m, "typeOtherBatch", "gs1:epil")
check("strict mode on: the leaflet for another batch is withheld at the product (404, withheld)",
      m["strict"] is True and s["answer"]["kind"] == "withheld" and s["answer"]["status"] == 404
      and s["stations"][-1] == {"tier": "key", "state": "withheld"}, s)
check("…the product's leaflet now reached by no line: another link answers the requests that reach its level",
      any(u["link"]["href"] == "https://acme.example/leaflet" and u["reason"] == "other" for u in m["unreached"]),
      m["unreached"])
resolution.set_strict(acme["id"], False, "root")
m = answers_of(eva, A, "/10/OFF").get_json()
a = line(m, "record")["answer"]
check("a batch switched off: its scan walks up to the product's page", a["link"]["href"] == "https://acme.example/pt"
      and a["match"] == "walk-up" and a["dates"] == "off", a)
check("…its page among the links no line reaches, switched off; its safety information kept and reached",
      any(u["link"]["href"] == "https://acme.example/OFF" and u["reason"] == "off" for u in m["unreached"])
      and not any(u["link"]["href"] == "https://acme.example/OFF-safety" for u in m["unreached"]), m["unreached"])
m = answers_of(eva, B).get_json()
a = line(m, "key")["answer"]
check("a recall in effect: the scan opens its notice (kind recall), and the map lists the recall",
      a["kind"] == "recall" and a["link"]["href"] == "https://acme.example/b-recall" and a["recall"] == "product"
      and m["recalls"] and m["recalls"][0]["level"] == [], (a, m["recalls"]))
check("…the product page then reached by asking for it (a line per type)",
      line(m, "type", "gs1:pip")["answer"]["link"]["href"] == "https://acme.example/b")

# ================================================================== at most twenty lines
many = [L(f"gs1:{t}", f"https://acme.example/{t}") for t in (
    "pip", "instructions", "support", "certificationInfo", "safetyInfo", "smpc", "eifu", "faqs", "tutorial",
    "relatedVideo", "serviceInfo", "whatsInTheBox", "registerProduct", "review", "socialMedia", "sustainabilityInfo",
    "nutritionalInfo", "ingredientsInfo", "recipeInfo", "masterData", "traceability")]
put(gtin("7896611", 3), many)
m = answers_of(eva, gtin("7896611", 3)).get_json()
check(f"a record with 21 link types: at most 20 lines, the linkset kept last ({len(m['lines'])})",
      len(m["lines"]) == answers.MAX_LINES and m["lines"][-1]["request"]["kind"] == "linkset")

print(f"\n{'FAILED' if failures else 'ALL PASSED'}: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
