#!/usr/bin/env python3
"""
A time zone per organisation (Documentation/adr/0087-organisation-time-zone.md): the zones offered; the organisation's
page (its zone, the installation's, editable or not); the route PUT /portal/api/organisation/time-zone (an unknown zone,
another organisation's, the operator's codes, support access refused; saved, unchanged, back to the installation's;
journalled); the configuration's zone and the organisation's name for the editor; a date without an offset read in the
zone of the organisation the request reaches (the editor, the tenant API) and written back in it (the spreadsheets);
another organisation and the operator kept in the installation's; the request log's days kept in the installation's;
the daily check of links about to end in the organisation's zone; a deletion's day in it; Organisations showing it;
the organisation's archive carrying it and an import setting it, an unknown name refused.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_org_time_zone.py
"""
import os
import sys
import tempfile
import threading
from datetime import datetime

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3487
ORIGIN = "https://id.example.org"
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_org_time_zone_{os.getpid()}",
                  PORTAL_ORIGIN=ORIGIN, PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL=ORIGIN,
                  PORTAL_TIME_ZONE="America/Sao_Paulo")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401
import dataimport  # noqa: E402
import datatransfer  # noqa: E402
import linkalert  # noqa: E402
import linkdates  # noqa: E402
import monitor  # noqa: E402
import requestlog  # noqa: E402
import store  # noqa: E402
import tenants  # noqa: E402
import timezones  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def signed_in(name):
    client = portal.app.test_client()
    r = client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"})
    assert r.status_code == 200, (name, r.get_json())
    return client


def code(r):
    return (r.get_json() or {}).get("code")


def gtin(body13):
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


def stored_until(value):
    """The validUntil the stand-in keeps for the key's link of type gs1:promotion."""
    doc = mock_data_entry.DB.get(f"01_{value}") or {"entries": []}
    return next((l.get("validUntil") for e in doc["entries"] for l in e["links"] if l["linktype"] == "gs1:promotion"), None)


def save_record(client, value, until, headers=None):
    return client.post("/portal/api/record", headers=headers or {"Origin": ORIGIN}, json={
        "key": "01", "value": value, "description": "Item",
        "links": [{"linkType": "gs1:pip", "url": "https://example.com/p", "title": "", "hreflang": ["en"]},
                  {"linkType": "gs1:promotion", "url": "https://example.com/promo", "title": "", "hreflang": ["en"],
                   "validUntil": until}]})


def events(action):
    return list(store.col("journal").find({"action": action}).sort("seq", 1))


acme = tenants.create("Acme Foods", ["7890001"], "root")
beta = tenants.create("Beta Pharma", ["7890002"], "root")
for name, role, tenant in (("ana", "admin", acme), ("edu", "editor", acme), ("solo", "admin", beta)):
    users.create(name, f"{name}-password-long", role, tenant=tenant["id"], must_change=False)
users.create("opa", "opa-password-long", "editor", must_change=False)
A, B, C, D = gtin("0789000100001"), gtin("0789000200001"), gtin("0789000100002"), gtin("0789000300001")

# ------------------------------------------------------------------------------------------------ the zones offered
names = [n for n, _ in timezones.choices()]
check("the zones offered: the IANA names with their offset, without Etc/ aliases",
      ["Europe/Lisbon", "UTC+00:00"] in timezones.choices() and "America/Sao_Paulo" in names
      and not any(n.startswith("Etc/") for n in names), len(names))

# ------------------------------------------------------------------------------------------------ the organisation's page
ana = signed_in("ana")
page = ana.get("/portal/api/organisation").get_json() or {}
tz = page.get("timeZone") or {}
check("the organisation's page: no zone of its own, the installation's named, editable, the choices",
      tz.get("zone") is None and tz.get("installation") == "America/Sao_Paulo" and tz.get("editable") is True
      and len(tz.get("choices") or []) > 300, {k: v for k, v in tz.items() if k != "choices"})
root = signed_in("root")
operator_page = root.get("/portal/api/organisation?id=operator").get_json() or {}
check("the operator's page: the installation's zone, not editable",
      (operator_page.get("timeZone") or {}).get("editable") is False
      and (operator_page.get("timeZone") or {}).get("installation") == "America/Sao_Paulo")
edu = signed_in("edu")
config = edu.get("/portal/api/config").get_json() or {}
check("before: the editor works in the installation's zone", config.get("timeZone") == "America/Sao_Paulo"
      and config.get("timeZoneOrganisation") is None, (config.get("timeZone"), config.get("timeZoneOrganisation")))

# ------------------------------------------------------------------------------------------------ refusals
r = ana.put("/portal/api/organisation/time-zone", json={"tenant": acme["id"], "timeZone": "Mars/Olympus_Mons"})
check("an unknown zone is refused", r.status_code == 422 and code(r) == "timeZone.unknown", r.get_json())
r = ana.put("/portal/api/organisation/time-zone", json={"tenant": beta["id"], "timeZone": "Europe/Lisbon"})
check("another organisation's: as if it did not exist", r.status_code == 404 and code(r) == "tenants.unknown"
      and tenants.get(beta["id"])["timeZone"] is None, r.get_json())
r = edu.put("/portal/api/organisation/time-zone", json={"tenant": acme["id"], "timeZone": "Europe/Lisbon"})
check("an editor cannot set it", r.status_code == 403, r.get_json())
r = root.put("/portal/api/organisation/time-zone", json={"tenant": "operator", "timeZone": "Europe/Lisbon"})
check("the operator's codes keep PORTAL_TIME_ZONE", r.status_code == 422 and code(r) == "timeZone.operator", r.get_json())
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "a question of theirs"})
r = root.put("/portal/api/organisation/time-zone", json={"tenant": acme["id"], "timeZone": "Europe/Lisbon"})
check("not in support access", r.status_code == 403 and tenants.get(acme["id"])["timeZone"] is None, r.get_json())
root.delete("/portal/api/support")

# ------------------------------------------------------------------------------------------------ saved
r = ana.put("/portal/api/organisation/time-zone", json={"tenant": acme["id"], "timeZone": "Europe/Lisbon"})
doc = store.col("tenants").find_one({"_id": acme["id"]})
check("its administrator saves Europe/Lisbon: kept with who and when",
      r.status_code == 200 and code(r) == "timeZone.saved" and doc.get("timeZone") == "Europe/Lisbon"
      and doc.get("timeZoneBy") == "ana" and doc.get("timeZoneUpdated"), r.get_json())
check("the change is journalled in the organisation's trail",
      [(e.get("tenant"), e.get("detail")) for e in events("time-zone")] == [(acme["id"], "installation -> Europe/Lisbon")],
      events("time-zone"))
r = ana.put("/portal/api/organisation/time-zone", json={"tenant": acme["id"], "timeZone": "Europe/Lisbon"})
check("the same zone again: unchanged, not journalled", code(r) == "timeZone.unchanged" and len(events("time-zone")) == 1)
edu = signed_in("edu")
config = edu.get("/portal/api/config").get_json() or {}
check("its people's editor works in its zone, named as the organisation's",
      config.get("timeZone") == "Europe/Lisbon" and config.get("timeZoneOrganisation") == "Acme Foods", config.get("timeZone"))
solo = signed_in("solo")
check("another organisation's people keep the installation's",
      solo.get("/portal/api/config").get_json().get("timeZone") == "America/Sao_Paulo")
listed = {t["id"]: t for t in root.get("/portal/api/tenants").get_json().get("tenants", [])}
check("Organisations shows its zone, none for the other", listed[acme["id"]].get("timeZone") == "Europe/Lisbon"
      and listed[beta["id"]].get("timeZone") is None)

# ------------------------------------------------------------------------------------------------ dates read in its zone
r = save_record(edu, A, "2027-01-31")
check("the editor: an end on 31 January without a time ends at midnight in Lisbon (00:00 UTC in winter)",
      r.status_code in (200, 201) and stored_until(A) == "2027-02-01T00:00:00Z", (r.get_json(), stored_until(A)))
r = save_record(solo, B, "2027-01-31")
check("another organisation's same date ends at midnight in São Paulo (03:00 UTC)",
      r.status_code in (200, 201) and stored_until(B) == "2027-02-01T03:00:00Z", stored_until(B))
opa = signed_in("opa")
r = save_record(opa, D, "2027-01-31")
check("the operator's codes too (the installation's zone)", stored_until(D) == "2027-02-01T03:00:00Z", stored_until(D))
r = ana.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:write", "records:read"], "days": 30})
KEY = (r.get_json() or {}).get("key")
r = portal.app.test_client().put(f"/portal/api/v1/records/01/{C}", headers={"Authorization": f"Bearer {KEY}"}, json={
    "description": "Item", "links": [
        {"linkType": "gs1:pip", "url": "https://example.com/p", "hreflang": ["en"]},
        {"linkType": "gs1:promotion", "url": "https://example.com/promo", "hreflang": ["en"], "validUntil": "2027-01-31T12:00"}]})
check("the tenant API: a date and time without an offset read in the key's organisation's zone",
      r.status_code in (200, 201) and stored_until(C) == "2027-01-31T12:00:00Z", (r.status_code, r.get_json(), stored_until(C)))

with portal.app.test_request_context():
    portal.set_scope("edu", users.get("edu"))
    lisbon = linkdates.local("2027-02-01T00:00:00Z", True)
    days = str(requestlog.zone())
    portal.set_scope("solo", users.get("solo"))
    sao_paulo = linkdates.local("2027-02-01T00:00:00Z", True)
check("the spreadsheets write dates back in the organisation's zone (a whole day in Lisbon, an hour in São Paulo)",
      lisbon == "2027-01-31" and sao_paulo == "2027-01-31 21:00", (lisbon, sao_paulo))
check("the request log's days stay the installation's within the organisation's requests", days == "America/Sao_Paulo")

# ------------------------------------------------------------------------------------------------ the daily check, the deletion's day
sent = []
monitor._update = lambda doc_id, state, detail, now, templates, tenant=None, params=None, **kw: sent.append(
    (tenant, params)) or None
found = {acme["id"]: [{"record": f"/01/{A}", "linktype": "gs1:promotion", "href": "https://example.com/promo",
                       "hreflang": ["en"], "until": "2027-02-01T00:00:00Z", "safety": False}],
         beta["id"]: [{"record": f"/01/{B}", "linktype": "gs1:promotion", "href": "https://example.com/promo",
                       "hreflang": ["en"], "until": "2027-02-01T00:00:00Z", "safety": False}]}
linkalert.check_scope(acme["id"], found, store.now())
linkalert.check_scope(beta["id"], found, store.now())
by_tenant = {t: p for t, p in sent}
check("the daily check of links about to end gives the ends in the organisation's zone and names it",
      by_tenant[acme["id"]]["zone"] == "Europe/Lisbon" and "→ 2027-02-01 00:00" in by_tenant[acme["id"]]["links"]
      and by_tenant[beta["id"]]["zone"] == "America/Sao_Paulo" and "→ 2027-01-31 21:00" in by_tenant[beta["id"]]["links"],
      by_tenant)
moment = datetime(2027, 2, 1, 1, 0)
check("a deletion's day is the organisation's",
      portal.deletion_day(moment, acme["id"]) == "2027-02-01" and portal.deletion_day(moment, beta["id"]) == "2027-01-31")

# ------------------------------------------------------------------------------------------------ the archives
settings = datatransfer.organisation_settings(acme["id"], tenants.get(acme["id"]))
check("the organisation's archive carries its zone, none for the installation's",
      settings.get("timeZone") == "Europe/Lisbon"
      and datatransfer.organisation_settings(beta["id"], tenants.get(beta["id"])).get("timeZone") is None)
refused = dataimport.apply_settings({"timeZone": "Asia/Tokyo"}, beta["id"], ["7890002"], [], "root")
check("an import sets the archive's zone on the organisation", not refused
      and tenants.get(beta["id"])["timeZone"] == "Asia/Tokyo", refused)
refused = dataimport.apply_settings({"timeZone": "Mars/Olympus_Mons"}, beta["id"], ["7890002"], [], "root")
check("an unknown zone is listed among the settings refused, the zone left as it was",
      refused == [{"item": "timeZone", "code": "timeZone.unknown"}] and tenants.get(beta["id"])["timeZone"] == "Asia/Tokyo",
      refused)

store.col("tenants").update_one({"_id": beta["id"]}, {"$set": {"timeZone": "Mars/Olympus_Mons"}})
check("a stored name this installation does not know (written by hand, or by a newer tz database) counts as the installation's",
      signed_in("solo").get("/portal/api/config").get_json().get("timeZone") == "America/Sao_Paulo")

# ------------------------------------------------------------------------------------------------ back to the installation's
r = ana.put("/portal/api/organisation/time-zone", json={"tenant": acme["id"], "timeZone": ""})
check("back to the installation's: the zone removed and journalled",
      code(r) == "timeZone.saved" and tenants.get(acme["id"])["timeZone"] is None
      and events("time-zone")[-1].get("detail") == "Europe/Lisbon -> installation", r.get_json())
check("its editor then works in the installation's zone again",
      signed_in("edu").get("/portal/api/config").get_json().get("timeZone") == "America/Sao_Paulo")
check("no stored instant changed with the zone", stored_until(A) == "2027-02-01T00:00:00Z")

print()
print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
