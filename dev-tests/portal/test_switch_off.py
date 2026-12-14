#!/usr/bin/env python3
"""
Records switched off, in the portal (Documentation/adr/0078-records-switched-off-and-recalls.md, second delivery):
POST /portal/api/record/switch switching a record off and on (the instant written through the data entry API, the
key's own record taking its other records with it when asked, a record already in that state left alone), each record
a version in the journal (an update whose detail says switch-off or switch-on, with the reason); who may (editors in
their prefixes, not readers, not another organisation's codes); GET /record and the records list giving switchedOff;
the configuration's safety-critical types; the overview counting records switched off and the requests that reached
one (people's only), the requests of links outside their dates no longer counting them; the Requests screen's filters
"dates" and "off"; the tenant API reading switchedOff and setting it with a save; the check of every link leaving out
what a record switched off sets aside.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_switch_off.py
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3441
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_switch_off_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8441", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_TIME_ZONE="America/Sao_Paulo")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import journal  # noqa: E402
import requestlog  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8441"}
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


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


def put(value, links, qualifiers=None):
    doc = {"anchor": f"/01/0{value}", "itemDescription": "item", "defaultLinktype": "gs1:pip", "links": links}
    if qualifiers:
        doc["qualifiers"] = qualifiers
    mock_data_entry.upsert(doc)


def L(kind, href):
    return {"linktype": kind, "href": href, "title": kind, "hreflang": ["en"]}


def stored(value, qualifiers=None):
    entries = mock_data_entry.v3(f"01_0{value}")
    return next(e for e in entries if (e.get("qualifiers") or []) == (qualifiers or []))


acme = tenants.create("Acme Pharma", ["7896543"], "root")
beta = tenants.create("Beta Health", ["7893579"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("rui", "reader", acme["id"]),
                           ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False)
A, B, C = gtin("7896543", 1), gtin("7896543", 2), gtin("7893579", 1)
put(A, [L("gs1:pip", "https://acme.example/p"), L("gs1:epil", "https://acme.example/leaflet"),
        L("gs1:promotion", "https://acme.example/promo")])
put(A, [L("gs1:pip", "https://acme.example/lot1")], [{"10": "L1"}])
put(A, [L("gs1:pip", "https://acme.example/lot2")], [{"10": "L2"}])
put(B, [L("gs1:pip", "https://acme.example/b")])
put(C, [L("gs1:pip", "https://beta.example/c")])
eva, rui, bob, ana = signed_in("eva"), signed_in("rui"), signed_in("bob"), signed_in("ana")


def switch(client, value, off, **extra):
    return client.post("/portal/api/record/switch", json={"key": "01", "value": value, "off": off, **extra},
                       headers=ORIGIN)


# ================================================================== switching off and on
before = portal.revision.of(stored(A, [{"10": "L1"}]))
r = switch(eva, A, True, qualifiers="/10/L1", reason="Batch withdrawn")
off_at = stored(A, [{"10": "L1"}]).get("switchedOff") or ""
check("an editor switches a batch's record off: 200 record.switchedOff, one record",
      r.status_code == 200 and code(r) == "record.switchedOff" and r.get_json().get("count") == 1, r.get_json())
check("…the instant in UTC written through the data entry API, the others of the key untouched",
      len(off_at) == 20 and off_at.endswith("Z") and not stored(A).get("switchedOff")
      and not stored(A, [{"10": "L2"}]).get("switchedOff"), (off_at, stored(A)))
check("…the answer gives it and the record's new revision", r.get_json().get("switchedOff") == off_at
      and r.get_json().get("revision") not in (None, before), r.get_json())
events = [e for e in journal.for_record(f"/01/0{A}", "/10/L1", acme["id"]) if e.get("detail") == "switch-off"]
check("…a version in the journal: an update with the detail switch-off, the reason and the record as it now is",
      len(events) == 1 and events[0]["action"] == "update" and events[0].get("reason") == "Batch withdrawn"
      and events[0].get("qpath") == "/10/L1" and (events[0].get("doc") or {}).get("switchedOff") == off_at, events)
got = eva.get(f"/portal/api/record?key=01&value=0{A}&qualifiers=/10/L1").get_json()
check("GET /record gives switchedOff", got.get("switchedOff") == off_at, got.get("switchedOff"))
check("…and none for a record that is on",
      eva.get(f"/portal/api/record?key=01&value=0{A}").get_json().get("switchedOff") is None)
r = switch(eva, A, True, qualifiers="/10/L1")
check("switching off a record already off: 200, no record written", r.status_code == 200
      and r.get_json().get("count") == 0 and stored(A, [{"10": "L1"}]).get("switchedOff") == off_at, r.get_json())
r = switch(eva, A, True, others=True)
check("the key's own record with others: it and the key's records still on (L2), not the one already off: 2",
      r.status_code == 200 and r.get_json().get("count") == 2 and stored(A).get("switchedOff")
      and stored(A, [{"10": "L2"}]).get("switchedOff"), r.get_json())
r = switch(eva, A, False)
check("switching the key's record on: 200 record.switchedOn, that record only (others is for switching off together"
      " only when asked)", r.status_code == 200 and code(r) == "record.switchedOn" and r.get_json().get("count") == 1
      and not stored(A).get("switchedOff") and stored(A, [{"10": "L2"}]).get("switchedOff"), r.get_json())
check("…a version with the detail switch-on", any(e.get("detail") == "switch-on" and e.get("qpath") in ("", None)
                                                  for e in journal.search(limit=10)))
r = switch(eva, A, False, qualifiers="/10/L1", others=True)
check("others on a batch's record takes nothing else with it", r.get_json().get("count") == 1
      and stored(A, [{"10": "L2"}]).get("switchedOff"), r.get_json())
check("…its links all there after off and on", [l["href"] for l in stored(A, [{"10": "L1"}])["links"]]
      == ["https://acme.example/lot1"])

# ================================================================== who may, and what is refused
r = switch(rui, A, True)
check("a reader may not: 403", r.status_code == 403 and not stored(A).get("switchedOff"), r.status_code)
r = switch(bob, A, True)
check("another organisation's code: 403, nothing written", r.status_code == 403 and not stored(A).get("switchedOff"),
      r.status_code)
r = switch(eva, A, True, qualifiers="/10/NOPE")
check("a record that does not exist: 422 record.notFound", r.status_code == 422 and code(r) == "record.notFound",
      (r.status_code, code(r)))
r = eva.post("/portal/api/record/switch", json={"key": "01", "value": A}, headers=ORIGIN)
check("off missing: 422 request.fieldInvalid naming it", r.status_code == 422 and code(r) == "request.fieldInvalid"
      and (r.get_json().get("params") or {}).get("field") == "off", r.get_json())
r = switch(eva, A, "yes")
check("off that is not true or false: 422 from the body's check", r.status_code == 422, r.status_code)

# ================================================================== the records list, the configuration
records = {(x["value"], x["qpath"]): x for x in eva.get("/portal/api/records").get_json()["records"]}
check("the records list gives switchedOff of each record, None for the others",
      records[("0" + A, "/10/L2")].get("switchedOff") and records[("0" + A, "")].get("switchedOff") is None
      and "recall" in records[("0" + A, "")], records[("0" + A, "/10/L2")])
config = eva.get("/portal/api/config").get_json()
check("the configuration lists the five safety-critical types (the editor dims the others)",
      config.get("safetyTypes") == ["gs1:recallStatus", "gs1:safetyInfo", "gs1:epil", "gs1:smpc", "gs1:eifu"],
      config.get("safetyTypes"))

# ================================================================== the overview and the Requests screen
now = datetime.now(timezone.utc).replace(tzinfo=None)
events_col = requestlog.events()


def event(value, dt, dev="mobile", minutes=5):
    events_col.insert_one({"t": now - timedelta(minutes=minutes), "m": "GET", "f": "uri", "s": 404, "o": "noLink",
                           "dev": dev, "ai": "01", "v": "0" + value, "cp": value[1:] if value.startswith("0") else value,
                           "dt": dt, "expiresAt": now + timedelta(days=90)})


for dt, dev in (("off", "mobile"), ("off", "desktop"), ("off", "automated"), ("ended", "mobile")):
    event(A, dt, dev)
event(C, "off")
rec = ana.get("/portal/api/overview?days=30").get_json()["records"]
check("the overview counts the records switched off (L2) and the requests that reached one, people's only, in the scope",
      rec.get("recordsOff") == 1 and rec.get("offRequests") == 2, rec)
check("…the requests of links outside their dates no longer count those of records switched off",
      rec.get("datesRequests") == 1, rec.get("datesRequests"))
rows = ana.get("/portal/api/requests?outcome=off").get_json().get("events") or []
check("the Requests screen's filter off: the requests that reached a record switched off (people's)",
      len(rows) == 2 and all(e["dates"] == "off" for e in rows), [e.get("dates") for e in rows])
rows = ana.get("/portal/api/requests?outcome=dates").get_json().get("events") or []
check("…the filter dates: only those outside their dates", [e["dates"] for e in rows] == ["ended"],
      [e.get("dates") for e in rows])

# ================================================================== the tenant API
r = ana.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:write", "records:read"], "days": 30},
             headers=ORIGIN)
key = (r.get_json() or {}).get("key", "")
api = portal.app.test_client()
H = {"Authorization": f"Bearer {key}"}
got = api.get(f"/portal/api/v1/records/01/0{A}?qualifiers=/10/L2", headers=H).get_json() or {}
check("the tenant API's record gives switchedOff (UTC), null when on",
      got.get("switchedOff") == stored(A, [{"10": "L2"}])["switchedOff"]
      and (api.get(f"/portal/api/v1/records/01/0{B}", headers=H).get_json() or {}).get("switchedOff", "x") is None, got)
body = {"description": "Item B", "links": [{"linkType": "gs1:pip", "url": "https://acme.example/b", "hreflang": ["en"]}]}
r = api.put(f"/portal/api/v1/records/01/0{B}", json={**body, "switchedOff": True}, headers=H)
check("a save with switchedOff true switches the record off", r.status_code == 200 and stored(B).get("switchedOff")
      and r.headers.get("ETag", "").strip('"') == portal.revision.of(stored(B)), (r.status_code, r.get_json()))
r = api.put(f"/portal/api/v1/records/01/0{B}", json={**body, "description": "Item B2"}, headers=H)
check("…a save without it leaves it as it was", r.status_code == 200 and stored(B).get("switchedOff")
      and stored(B)["itemDescription"] == "Item B2", r.status_code)
r = api.put(f"/portal/api/v1/records/01/0{B}", json={**body, "switchedOff": False}, headers=H)
check("…false switches it on", r.status_code == 200 and not stored(B).get("switchedOff"), r.status_code)
r = api.put(f"/portal/api/v1/records/01/0{B}", json={**body, "switchedOff": "yes"}, headers=H)
check("…a value that is not true or false: 422", r.status_code == 422, r.status_code)

# ================================================================== an editor's save keeps the switch
r = eva.post("/portal/api/record", json={"key": "01", "value": A, "qualifiers": "/10/L2", "description": "Lot 2",
                                         "links": [{"linkType": "gs1:pip", "url": "https://acme.example/lot2b",
                                                    "hreflang": ["en"]}]}, headers=ORIGIN)
check("an editor's save of a record switched off keeps it switched off", r.status_code == 200
      and stored(A, [{"10": "L2"}]).get("switchedOff"), (r.status_code, r.get_json()))

# ================================================================== the check of every link
put(A, [L("gs1:pip", "https://acme.example/p"), L("gs1:epil", "https://acme.example/leaflet"),
        L("gs1:promotion", "https://acme.example/promo")])
switch(eva, A, True)
r = eva.post("/portal/api/links/jobs", json={"scope": "all"}, headers=ORIGIN)
job = store.col("jobs").find_one({"_id": (r.get_json() or {}).get("token")}) or {}
urls = sorted(u["url"] for u in job.get("urls") or [])
check("the check of every link leaves out what a record switched off sets aside, and checks its safety links",
      r.status_code == 202 and "https://acme.example/leaflet" in urls and "https://acme.example/promo" not in urls
      and "https://acme.example/p" not in urls and "https://acme.example/b" in urls, (r.status_code, urls))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
