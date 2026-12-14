#!/usr/bin/env python3
"""
Warnings before a link ends (Documentation/adr/0077-link-validity-dates.md, third delivery): the data entry API's
summary giving each record's dated links; linkdates.summary() counting links ending within 14 days, ended and not
started; the records list's "dates" per record; the overview's tiles (links ending, ended in the last 14 days, and the
requests of the period that missed a link because of its dates, people's only, in the scope) and its export; the daily
alert per scope (the links ending soon, the soonest first, their ends in the installation's time zone and the
safety-critical ones marked; reminded daily, resolved when none is left; "unknown" when the records cannot be read;
another organisation's links not in its message; a disabled organisation skipped; once a day; off without
monitoring); the Alerts screen's kind; the two messages in every language.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_link_warnings.py
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3279
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_link_warnings_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8279", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_TIME_ZONE="America/Sao_Paulo")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
os.environ.pop("PORTAL_MONITOR_MINUTES", None)
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import linkalert  # noqa: E402
import linkdates  # noqa: E402
import mailtexts  # noqa: E402
import monitor  # noqa: E402
import requestlog  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8279"}
failures = []
mails = []
monitor.notify.send = lambda user, template, **params: mails.append((user, template, params)) or True


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def told():
    out = list(mails)
    mails.clear()
    return out


def signed_in(name):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    return client


def instant(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


NOW = datetime.now(timezone.utc).replace(microsecond=0)
IN5, IN20, AGO3, AGO30, LATER = (instant(NOW + timedelta(days=5)), instant(NOW + timedelta(days=20)),
                                 instant(NOW - timedelta(days=3)), instant(NOW - timedelta(days=30)),
                                 instant(NOW + timedelta(days=60)))

# ===================================================================================================== the counts
S = linkdates.summary
now = instant(NOW)
got = S([[None, IN5], [None, IN20], [None, AGO3], [None, AGO30], [LATER, None], [AGO30, IN5]], now)
check("summary(): links ending within 14 days (and the first end), ended, ended in the last 14 days, not started",
      got == {"ending": 2, "nextEnd": IN5, "ended": 2, "endedRecent": 1, "scheduled": 1}, got)
check("…none without dated links; an end exactly 14 days ahead is not within them",
      S(None) is None and S([]) is None and S([[None, instant(NOW + timedelta(days=14))]], now)["ending"] == 0)

acme = tenants.create("Acme Pharma", ["7891234"], "root")
beta = tenants.create("Beta Health", ["7898357"], "root")
gone = tenants.create("Gone Ltd", ["7790001"], "root")
tenants.update(gone["id"], disabled=True)
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
A1, A2, A3, B1 = gtin("7891234", 1), gtin("7891234", 2), gtin("7891234", 3), gtin("7898357", 1)


def put(value, links, qualifiers=None):
    doc = {"anchor": f"/01/0{value}", "itemDescription": "item", "defaultLinktype": "gs1:pip", "links": links}
    if qualifiers:
        doc["qualifiers"] = qualifiers
    mock_data_entry.upsert(doc)


def L(kind, href, **dates):
    return {"linktype": kind, "href": href, "title": kind, "hreflang": ["en"], **dates}


put(A1, [L("gs1:pip", "https://acme.example/1"), L("gs1:promotion", "https://acme.example/summer", validUntil=IN5),
         L("gs1:epil", "https://acme.example/leaflet-v3", validUntil=IN20),
         L("gs1:epil", "https://acme.example/leaflet-v4", validFrom=IN20),
         L("gs1:recipeInfo", "https://acme.example/old-recipes", validUntil=AGO30)])
put(A2, [L("gs1:pip", "https://acme.example/2"), L("gs1:epil", "https://acme.example/l2", validUntil=IN5),
         L("gs1:promotion", "https://acme.example/old", validUntil=AGO3)])
put(A3, [L("gs1:pip", "https://acme.example/3")])
put(B1, [L("gs1:pip", "https://beta.example/1"), L("gs1:promotion", "https://beta.example/x", validUntil=IN5)])
ana, eva, bob, root = (signed_in(n) for n in ("ana", "eva", "bob", "root"))

# ===================================================================================================== records list
records = {r["value"]: r for r in eva.get("/portal/api/records").get_json()["records"]}
check("the records list: each record's dates (links ending, the first end, ended, not started)",
      records["0" + A1]["dates"] == {"ending": 1, "nextEnd": IN5, "ended": 1, "endedRecent": 0, "scheduled": 1}
      and records["0" + A2]["dates"] == {"ending": 1, "nextEnd": IN5, "ended": 1, "endedRecent": 1, "scheduled": 0},
      (records["0" + A1].get("dates"), records["0" + A2].get("dates")))
check("…none for a record without dated links, and another organisation's records not listed",
      records["0" + A3]["dates"] is None and "0" + B1 not in records)

# ===================================================================================================== the overview
r = ana.get("/portal/api/overview?days=30")
rec = (r.get_json() or {}).get("records") or {}
check("the overview: links ending within 14 days and in how many records, ended in the last 14 days",
      r.status_code == 200 and (rec.get("linksEnding"), rec.get("recordsEnding"), rec.get("linksEnded"),
                                rec.get("recordsEnded")) == (2, 2, 1, 1), (r.status_code, rec))
EVENTS = requestlog.events()
day = NOW.replace(tzinfo=None)
for i, (value, dt, dev) in enumerate([(A1, "ended", "mobile"), (A1, "scheduled", "mobile"), (A1, None, "mobile"),
                                      (A1, "ended", "automated"), (B1, "ended", "mobile")]):
    doc = {"t": day - timedelta(minutes=5 + i), "m": "GET", "f": "uri", "s": 404, "o": "noLink", "dev": dev,
           "ai": "01", "v": "0" + value, "cp": value, "expiresAt": day + timedelta(days=90)}
    if dt:
        doc["dt"] = dt
    EVENTS.insert_one(doc)
rec = ana.get("/portal/api/overview?days=30").get_json()["records"]
check("…the requests of the period that missed a link because of its dates: people's only, in the scope",
      rec.get("datesRequests") == 2, rec.get("datesRequests"))
rec_root = root.get("/portal/api/overview?days=30").get_json()["records"]
check("…a server administrator's overview counts the whole installation's", rec_root.get("datesRequests") == 3,
      rec_root.get("datesRequests"))
r = ana.post("/portal/api/overview/export", json={"format": "csv", "days": 30, "labels": {
    "overview.r.linksEnding": "Links ending", "overview.r.linksEnded": "Links ended",
    "overview.r.datesRequests": "Requests outside dates"}}, headers=ORIGIN)
text = r.get_data().decode("utf-8")
check("…and its export lists the three", r.status_code == 200 and "Links ending;2" in text and "Links ended;1" in text
      and "Requests outside dates;2" in text, text[:600])

# ===================================================================================================== the daily alert
os.environ["PORTAL_MONITOR_MINUTES"] = "5"
lines = portal.summary_with_links()
found = linkalert.find(lines, tenants.load(), NOW.replace(tzinfo=None))
acme_links = [(l["record"], l["linktype"], l["until"], l["safety"]) for l in found.get(acme["id"], [])]
check("find(): the scope's links ending within 14 days, the soonest first, safety-critical ones marked",
      acme_links == [(f"/01/0{A1}", "gs1:promotion", IN5, False), (f"/01/0{A2}", "gs1:epil", IN5, True)]
      and [l["record"] for l in found.get(beta["id"], [])] == [f"/01/0{B1}"], (acme_links, found.get(beta["id"])))
told()
sent = portal.link_date_checks()
messages = told()
to_ana = [p for u, t, p in messages if u == "ana" and t == "alert-link-dates"]
check("the daily check: an alert to each organisation's administrators with its own links",
      sent.get(f"linkdates:{acme['id']}") == "alert" and sent.get(f"linkdates:{beta['id']}") == "alert"
      and len(to_ana) == 1 and to_ana[0]["count"] == 2 and A1 in to_ana[0]["links"] and B1 not in to_ana[0]["links"]
      and any(u == "bob" and t == "alert-link-dates" for u, t, _ in messages), (sent, messages))
local = (NOW + timedelta(days=5)).astimezone(requestlog.zone()).strftime("%Y-%m-%d %H:%M")
check("…the ends in the installation's time zone, (!) for a safety-critical link, the zone named",
      local in to_ana[0]["links"] and "gs1:epil [en] https://acme.example/l2 → " + local + " (!)" in to_ana[0]["links"]
      and to_ana[0]["zone"] == "America/Sao_Paulo" and to_ana[0]["days"] == 14, to_ana[0])
check("…the operator's scope without links ending: no message", f"linkdates:*" not in sent
      and monitor._col().find_one({"_id": "linkdates:*"})["state"] == "ok", sent)
check("…a disabled organisation is not checked", monitor._col().find_one({"_id": f"linkdates:{gone['id']}"}) is None
      and tenants.get(gone["id"]).get("disabled"))
checked = monitor._col().find_one({"_id": f"linkdates:{acme['id']}"})["checkedAt"]
check("…once a day: run again at once, nothing, the scope not checked again", portal.link_date_checks() == {}
      and told() == [] and monitor._col().find_one({"_id": f"linkdates:{acme['id']}"})["checkedAt"] == checked)
later = store.now() + timedelta(days=1, minutes=1)
check("…a day later, still links ending: a reminder", linkalert.run(portal.summary_with_links, later).get(
    f"linkdates:{acme['id']}") == "reminder", told())
put(A1, [L("gs1:pip", "https://acme.example/1"), L("gs1:promotion", "https://acme.example/summer", validUntil=IN20)])
put(A2, [L("gs1:pip", "https://acme.example/2"), L("gs1:epil", "https://acme.example/l2", validUntil=IN20)])
sent = linkalert.run(portal.summary_with_links, later + timedelta(days=1, minutes=1))
messages = told()
check("…the ends moved beyond 14 days: resolved, with a message", sent.get(f"linkdates:{acme['id']}") == "resolved"
      and any(u == "ana" and t == "alert-link-dates-ok" for u, t, _ in messages), (sent, messages))
check("…the check's detail: the count and the links", monitor._col().find_one({"_id": f"linkdates:{beta['id']}"})[
    "detail"]["count"] == 1)
broken = lambda: (_ for _ in ()).throw(portal.UpstreamError("upstream.readFailed", 502, {}))
sent = linkalert.run(broken, later + timedelta(days=3))
check("the records cannot be read: unknown, nothing sent, an alert under way neither resolved nor reminded",
      sent == {} and monitor._col().find_one({"_id": f"linkdates:{beta['id']}"})["state"] == "unknown"
      and told() == [], sent)
os.environ["PORTAL_MONITOR_MINUTES"] = "0"
check("monitoring off: no check", linkalert.run(portal.summary_with_links, later + timedelta(days=9)) == {})
check("the kind linkdates is kept per scope and offered by the Alerts screen",
      "linkdates" in monitor.SCOPED and "linkdates" in monitor.KINDS and monitor._kind("linkdates:x") == "linkdates")
r = ana.get("/portal/api/alerts?kind=linkdates")
check("…the Alerts screen filters by it", r.status_code == 200, (r.status_code, r.get_json()))

# ===================================================================================================== the messages
check("the two messages in British English and Portuguese, with the same placeholders, category alerts",
      all(mailtexts.placeholders(mailtexts.TEXTS[t]["en-GB"][0] + mailtexts.TEXTS[t]["en-GB"][1])
          == mailtexts.placeholders(mailtexts.TEXTS[t]["pt-BR"][0] + mailtexts.TEXTS[t]["pt-BR"][1])
          for t in ("alert-link-dates", "alert-link-dates-ok"))
      and portal.notify.TEMPLATES["alert-link-dates"] == portal.notify.TEMPLATES["alert-link-dates-ok"] == "alerts")

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
