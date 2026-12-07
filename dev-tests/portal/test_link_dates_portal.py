#!/usr/bin/env python3
"""
Validity dates on links in the portal (Documentation/adr/0077-link-validity-dates.md, second delivery): the dates read
in every form (an instant with its offset, a date and time or a date alone in the installation's time zone, the whole
day for a date alone, summer time) and given back in the same terms; the editor's save refusing an unreadable date, a
start not before its end, overlapping versions and a key's own record without a current default link ahead, keeping
the dates in UTC, clearing an end that was removed and replacing a version whose start changed; the warnings (a link
already ended, a safety-critical link with an end); GET /config's time zone; the tenant API; the spreadsheet's two
columns, Excel date cells and the export; a new end of a safety-critical link counted as a change (told, asked for a
reason); ended links left out of the full link check and the scheduled checks.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_link_dates_portal.py
"""
import base64
import csv
import io
import os
import sys
import tempfile
import threading
from datetime import datetime

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3277
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_link_dates_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8277", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_API_RATE_PER_MINUTE="100000",
                  PORTAL_TIME_ZONE="America/Sao_Paulo")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import apikeys  # noqa: E402
import linkdates  # noqa: E402
import safetylinks  # noqa: E402
import sheet  # noqa: E402
import tenants  # noqa: E402
import worker  # noqa: E402
from gs1 import ValidationError  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8277"}
failures = []
SENT = []
portal.notify.send = lambda user, template, **params: SENT.append((user, template, params)) or True


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


def params(r):
    return (r.get_json(silent=True) or {}).get("params") or {}


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


def signed_in(name):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    return client


def row(linktype, url, lang="en", **dates):
    return {"linkType": linktype, "url": url, "hreflang": [lang], "title": "", **dates}


def record(value, links, qualifiers=None, **extra):
    data = {"key": "01", "value": value, "description": "item", "links": links, **extra}
    if qualifiers:
        data["qualifiers"] = qualifiers
    return data


def stored(value, qualifiers=None):
    did = f"01_0{value}" if len(value) == 13 else f"01_{value}"
    for entry in mock_data_entry.DB.get(did, {}).get("entries", []):
        if mock_data_entry.qm(entry["qualifiers"], [{k: v} for k, v in (qualifiers or {}).items()]):
            return entry["links"]
    return None


def refused(fn):
    try:
        fn()
    except ValidationError as exc:
        return exc.code, exc.params
    return None


# ===================================================================================================== reading dates
P = linkdates.parse
check("an instant with its offset or Z, in the stored form (UTC, seconds)",
      P("2027-04-01T00:00:00-03:00", False) == "2027-04-01T03:00:00Z" and P("2027-04-01T03:00Z", True)
      == "2027-04-01T03:00:00Z" and P("2027-04-01T05:30:15.250+02:30", False) == "2027-04-01T03:00:15Z")
check("a date and time without an offset: the installation's time zone (America/Sao_Paulo, UTC−3)",
      P("2027-04-01T10:30", False) == "2027-04-01T13:30:00Z" and P("2027-04-01 10:30", True) == "2027-04-01T13:30:00Z")
check("a date alone: the start of that day for a start, the end of that day (the next midnight) for an end",
      P("2027-04-01", False) == "2027-04-01T03:00:00Z" and P("2027-03-31", True) == "2027-04-01T03:00:00Z")
check("empty and null are none", P("", True) is None and P("  ", False) is None and P(None, True) is None)
bad = []
for text in ("31/03/2027", "2027-02-30", "2027-04-01T25:00", "2027-04-01T10:30+5", "tomorrow", "2027-4-1"):
    try:
        P(text, True)
        bad.append(text)
    except ValueError:
        pass
check("six unreadable forms refused (ValueError)", not bad, bad)
os.environ["PORTAL_TIME_ZONE"] = "Europe/Lisbon"
check("summer time: the end of the day the clocks go forward is the next midnight on the wall clock, 23 hours later",
      P("2027-03-28", False) == "2027-03-28T00:00:00Z" and P("2027-03-28", True) == "2027-03-28T23:00:00Z")
os.environ["PORTAL_TIME_ZONE"] = "America/Sao_Paulo"
L = linkdates.local
check("given back in the same terms: a midnight as a date, an end at midnight as the day before, else date and time",
      L("2027-04-01T03:00:00Z", False) == "2027-04-01" and L("2027-04-01T03:00:00Z", True) == "2027-03-31"
      and L("2027-04-01T13:30:00Z", True) == "2027-04-01 10:30" and L(None, True) == "")
check("…and read back to the same instant", all(P(L(i, end), end) == i for i in (
    "2027-04-01T03:00:00Z", "2027-04-01T13:30:00Z", "2027-12-31T02:59:00Z") for end in (False, True)))
check("read(): only the dates given; the start before the end (link.validityOrder {position})",
      linkdates.read({"validFrom": "2027-04-01", "validUntil": None}, 3) == {"validFrom": "2027-04-01T03:00:00Z"}
      and refused(lambda: linkdates.read({"validFrom": "2027-04-02", "validUntil": "2027-04-01"}, 3))
      == ("link.validityOrder", {"position": 3})
      and refused(lambda: linkdates.read({"validFrom": "2027-04-01", "validUntil": "2027-04-01T00:00"}, 2))
      == ("link.validityOrder", {"position": 2}))
check("read(): an unreadable start or end names its field (link.validFromInvalid, link.validUntilInvalid)",
      refused(lambda: linkdates.read({"validFrom": "x"}, 1)) == ("link.validFromInvalid", {"position": 1})
      and refused(lambda: linkdates.read({"validUntil": 5}, 2)) == ("link.validUntilInvalid", {"position": 2}))
NOW = "2026-12-07T12:00:00Z"
check("state(): current, ended at its end, scheduled before its start (the resolver's rule)",
      linkdates.state({}, NOW) is None and linkdates.state({"validUntil": NOW}, NOW) == "ended"
      and linkdates.state({"validFrom": NOW}, NOW) is None and linkdates.state({"validFrom": "2027-01-01T00:00:00Z"}, NOW)
      == "scheduled")
G = linkdates.coverage_gap
check("coverage_gap(): none with an undated link or versions that meet with an open last one",
      G([{"linktype": "a"}], "a", NOW) is None
      and G([{"linktype": "a", "validUntil": "2027-01-01T00:00:00Z"},
             {"linktype": "a", "validFrom": "2027-01-01T00:00:00Z"}], "a", NOW) is None)
check("…the first instant uncovered: after the last end, at a gap, now when the first starts later, other types ignored",
      G([{"linktype": "a", "validUntil": "2027-01-01T00:00:00Z"}], "a", NOW) == "2027-01-01T00:00:00Z"
      and G([{"linktype": "a", "validUntil": "2027-01-01T00:00:00Z"},
             {"linktype": "a", "validFrom": "2027-01-02T00:00:00Z"}], "a", NOW) == "2027-01-01T00:00:00Z"
      and G([{"linktype": "a", "validFrom": "2027-01-01T00:00:00Z"}, {"linktype": "b"}], "a", NOW) == NOW)
check("…an ended link covers nothing ahead", G([{"linktype": "a", "validUntil": "2026-01-01T00:00:00Z"},
                                               {"linktype": "a", "validFrom": "2026-01-01T00:00:00Z"}], "a", NOW) is None
      and G([{"linktype": "a", "validUntil": "2026-01-01T00:00:00Z"}], "a", NOW) == NOW)

# ===================================================================================================== the editor's save
acme = tenants.create("Acme Pharma", ["7891234"], "root")
for name, role in (("ana", "admin"), ("eva", "editor")):
    users.create(name, f"{name}-password-long", role, tenant=acme["id"], must_change=False, email=f"{name}@example.org")
ana, eva = signed_in("ana"), signed_in("eva")
cfg = eva.get("/portal/api/config").get_json()
check("GET /config: the time zone of the dates and the days of the warning", cfg.get("timeZone") == "America/Sao_Paulo"
      and cfg.get("linkWarningDays") == 14, (cfg.get("timeZone"), cfg.get("linkWarningDays")))

A = gtin("7891234", 1)
links = [row("gs1:pip", "https://acme.example/p"),
         row("gs1:epil", "https://acme.example/leaflet-v3", validUntil="2027-03-31"),
         row("gs1:epil", "https://acme.example/leaflet-v4", validFrom="2027-04-01"),
         row("gs1:promotion", "https://acme.example/summer", validFrom="2026-12-01T09:00", validUntil="2027-01-15 18:00")]
r = eva.post("/portal/api/record", json=record(A, links), headers=ORIGIN)
got = {l["href"].rsplit("/", 1)[1]: (l.get("validFrom"), l.get("validUntil")) for l in stored(A) or []}
check("a record saved with dates in the editor's forms: kept in UTC by the data entry API",
      r.status_code in (200, 201) and got == {"p": (None, None),
                                              "leaflet-v3": (None, "2027-04-01T03:00:00Z"),
                                              "leaflet-v4": ("2027-04-01T03:00:00Z", None),
                                              "summer": ("2026-12-01T12:00:00Z", "2027-01-15T21:00:00Z")},
      (r.status_code, r.get_json(), got))
view = eva.get(f"/portal/api/record?key=01&value={A}").get_json()
shown = {l["url"].rsplit("/", 1)[1]: (l.get("validFrom"), l.get("validUntil")) for l in view["links"]}
check("GET /record gives the dates in UTC, none for a link without them", shown == got
      and "validFrom" not in view["links"][0], view["links"])
r = eva.post("/portal/api/record", json=record(A, links[:1] + [row("gs1:epil", "https://acme.example/l", validUntil="31/03/2027")]),
             headers=ORIGIN)
check("an unreadable end: 422 link.validUntilInvalid naming the target", r.status_code == 422
      and code(r) == "link.validUntilInvalid" and params(r) == {"position": 2}, (r.status_code, r.get_json()))
r = eva.post("/portal/api/record", json=record(A, links[:1] + [row("gs1:epil", "https://acme.example/l",
                                                                   validFrom="2027-05-01", validUntil="2027-04-30")]),
             headers=ORIGIN)
check("a start after the end: 422 link.validityOrder", r.status_code == 422 and code(r) == "link.validityOrder"
      and params(r) == {"position": 2}, r.get_json())
r = eva.post("/portal/api/record", json=record(A, links[:2] + [row("gs1:epil", "https://acme.example/leaflet-v4",
                                                                   validFrom="2027-03-15")]), headers=ORIGIN)
check("two versions that overlap: 422 link.validityOverlap {first, second}", r.status_code == 422
      and code(r) == "link.validityOverlap" and params(r) == {"first": 2, "second": 3}, r.get_json())
r = eva.post("/portal/api/record", json=record(A, links[:2] + [row("gs1:epil", "https://acme.example/l2")]),
             headers=ORIGIN)
check("…an undated version beside a dated one overlaps it too", r.status_code == 422 and code(r) == "link.validityOverlap")
r = eva.post("/portal/api/record", json=record(A, [row("gs1:pip", "https://acme.example/p", validUntil="2027-06-30")]
                                               + links[1:]), headers=ORIGIN)
check("the key's own record with its only default link ending: 422 link.defaultGap {at} (the first instant uncovered)",
      r.status_code == 422 and code(r) == "link.defaultGap" and params(r) == {"at": "2027-07-01T03:00:00Z"}, r.get_json())
r = eva.post("/portal/api/record", json=record(A, [row("gs1:pip", "https://acme.example/p", validFrom="2027-01-10")]
                                               + links[1:]), headers=ORIGIN)
check("…and one that starts later leaves now uncovered", r.status_code == 422 and code(r) == "link.defaultGap")
r = eva.post("/portal/api/record", json=record(A, [row("gs1:pip", "https://acme.example/p", validUntil="2027-06-30"),
                                                   row("gs1:pip", "https://acme.example/p2", validFrom="2027-07-01")]
                                               + links[1:]), headers=ORIGIN)
check("…accepted when the next version starts as it ends", r.status_code == 200, r.get_json())
r = eva.post("/portal/api/record", json=record(A, [row("gs1:pip", "https://acme.example/lot", validUntil="2027-01-31")],
                                               {"10": "L1"}), headers=ORIGIN)
check("a batch's record may have its default link end (a scan then walks up to the key's record)",
      r.status_code in (200, 201), r.get_json())

# ===================================================================================================== changing dates
r = eva.post("/portal/api/record", json=record(A, links), headers=ORIGIN)
promo = dict(next(l for l in stored(A) if "summer" in l["href"]))      # a copy: the stand-in's dict changes
r = eva.post("/portal/api/record", json=record(A, links[:3] + [row("gs1:promotion", "https://acme.example/summer",
                                                                   validFrom="2026-12-01T09:00")]), headers=ORIGIN)
promo2 = next((l for l in stored(A) if "summer" in l["href"]), {})
check("an end removed in the editor is cleared (the PUT sends it as null), the start kept",
      r.status_code == 200 and promo.get("validUntil") and "validUntil" not in promo2
      and promo2.get("validFrom") == "2026-12-01T12:00:00Z", (promo, promo2))
r = eva.post("/portal/api/record", json=record(A, [links[0], links[1], row("gs1:epil", "https://acme.example/leaflet-v4",
                                                                           validFrom="2027-04-02"), links[3]]),
             headers=ORIGIN)
epil = sorted((l.get("validFrom") or "", l["href"]) for l in stored(A) if l["linktype"] == "gs1:epil")
check("a version whose start changes replaces the old one (removeLinks names its start), the other version kept",
      r.status_code == 200 and epil == [("", "https://acme.example/leaflet-v3"),
                                        ("2027-04-02T03:00:00Z", "https://acme.example/leaflet-v4")], epil)
check("gs1.link_key(): type, languages, context and the version's start",
      portal.gs1.link_key({"linktype": "gs1:epil", "hreflang": ["en"], "validFrom": "2027-04-02T03:00:00Z"})
      == ("gs1:epil", ("en",), (), "2027-04-02T03:00:00Z")
      and portal.gs1.link_key({"linktype": "gs1:epil", "hreflang": ["en"]})[3] is None)

# ===================================================================================================== warnings
r = eva.post("/portal/api/record/warnings", json=record(A, [
    row("gs1:pip", "https://acme.example/p"), row("gs1:promotion", "https://acme.example/old", validUntil="2020-01-31"),
    row("gs1:epil", "https://acme.example/l", validUntil="2099-01-31"), row("gs1:faqs", "https://acme.example/f",
                                                                          validUntil="2099-01-31")]), headers=ORIGIN)
warnings = [(w["code"], w["params"]) for w in r.get_json()["warnings"] if w["code"].startswith(("warning.link", "warning.safetyE"))]
check("warnings while editing: a link already ended (warning.linkEnded), a safety-critical link with an end "
      "(warning.safetyEnds); none for another link with an end",
      warnings == [("warning.linkEnded", {"position": 2, "at": "2020-02-01T03:00:00Z"}),
                   ("warning.safetyEnds", {"position": 3, "type": "gs1:epil", "at": "2099-02-01T03:00:00Z"})], warnings)
r = eva.post("/portal/api/record", json=record(gtin("7891234", 2), [
    row("gs1:pip", "https://acme.example/p"), row("gs1:promotion", "https://acme.example/old", validUntil="2020-01-31")]),
    headers=ORIGIN)
check("…and with the saved record: saved, with warning.linkEnded",
      r.status_code in (200, 201) and any(w["code"] == "warning.linkEnded" for w in r.get_json().get("warnings") or []),
      r.get_json())
check("linkdates.warnings(): rows without dates or with unreadable ones give none",
      linkdates.warnings([row("gs1:epil", "https://x"), row("gs1:epil", "https://y", validUntil="bad")],
                         ("gs1:epil",), NOW) == [])

# ===================================================================================================== the tenant API
full, key = apikeys.create("erp", ["records:write", "records:read"], 30, [], acme["id"], "ana")
api = portal.app.test_client()
AUTH = {"Authorization": f"Bearer {full}"}
B = gtin("7891234", 3)
r = api.put(f"/portal/api/v1/records/01/{B}", headers=AUTH, json={"description": "ERP item", "links": [
    {"linkType": "gs1:pip", "url": "https://acme.example/erp", "hreflang": ["en"]},
    {"linkType": "gs1:promotion", "url": "https://acme.example/erp-promo", "hreflang": ["en"],
     "validFrom": "2027-01-01T00:00:00-03:00", "validUntil": "2027-02-01T00:00:00Z"}]})
got = api.get(f"/portal/api/v1/records/01/{B}", headers=AUTH).get_json()
promo = next((l for l in got.get("links", []) if l["linkType"] == "gs1:promotion"), {})
check("the tenant API: dates with their offset taken, given back in UTC", r.status_code in (200, 201)
      and promo.get("validFrom") == "2027-01-01T03:00:00Z" and promo.get("validUntil") == "2027-02-01T00:00:00Z"
      and "validFrom" not in got["links"][0], (r.status_code, got))
r = api.put(f"/portal/api/v1/records/01/{B}", headers=AUTH, json={"description": "ERP item", "links": [
    {"linkType": "gs1:pip", "url": "https://acme.example/erp", "hreflang": ["en"], "validUntil": "soon"}]})
check("…an unreadable date: 422 link.validUntilInvalid", r.status_code == 422 and code(r) == "link.validUntilInvalid")
r = api.put(f"/portal/api/v1/records/01/{B}", headers=AUTH, json={"description": "ERP item", "links": [
    {"linkType": "gs1:pip", "url": "https://acme.example/erp", "hreflang": ["en"], "validUntil": ["2027-01-01"]}]})
check("…a date that is not a text: 422 request.fieldInvalid", r.status_code == 422 and code(r) == "request.fieldInvalid"
      and str(params(r).get("field")).endswith(".validUntil"), r.get_json())

# ===================================================================================================== spreadsheets
check("an Excel date cell is read as a date, with its time when it has one",
      sheet._cell_text(datetime(2027, 3, 31)) == "2027-03-31" and sheet._cell_text(datetime(2027, 3, 31, 18, 30))
      == "2027-03-31 18:30")
check("the spreadsheet's columns end with validFrom and validUntil", sheet.EXPORTED[-2:] == ["validFrom", "validUntil"])
C = gtin("7891234", 4)
HEADER = "key;value;qualifiers;description;linkType;url;language;title;default;validFrom;validUntil\n"
rows = (f"01;{C};;Item C;gs1:pip;https://acme.example/c;en;;yes;;\n"
        f"01;{C};;Item C;gs1:epil;https://acme.example/c-v1;en;;;;2027-03-31\n"
        f"01;{C};;Item C;gs1:epil;https://acme.example/c-v2;en;;;2027-04-01;\n")
p = eva.post("/portal/api/import/preview", json={"filename": "x.csv", "content": base64.b64encode(
    (HEADER + rows).encode()).decode(), "labels": {}}, headers=ORIGIN).get_json()
eva.post("/portal/api/import/apply", json={"token": p.get("token")}, headers=ORIGIN)
worker.Worker(portal.JOB_RUNNERS, "external").run_once()
got = sorted((l["href"].rsplit("/", 1)[1], l.get("validFrom"), l.get("validUntil")) for l in stored(C) or [])
check("an import with the two columns: the dates read in the installation's time zone (a date alone, the whole day)",
      got == [("c", None, None), ("c-v1", None, "2027-04-01T03:00:00Z"), ("c-v2", "2027-04-01T03:00:00Z", None)],
      (p.get("errors"), got))
bad_rows = f"01;{gtin('7891234', 5)};;Item;gs1:pip;https://acme.example/x;en;;yes;;someday\n"
p = eva.post("/portal/api/import/preview", json={"filename": "x.csv", "content": base64.b64encode(
    (HEADER + bad_rows).encode()).decode(), "labels": {}}, headers=ORIGIN).get_json()
errors = [(e.get("row"), e.get("code")) for e in p.get("errors") or []]
check("…an unreadable date refused in the preview, naming its row", errors == [(2, "link.validUntilInvalid")], p)
r = eva.post("/portal/api/export", json={"format": "csv", "labels": {}}, headers=ORIGIN)
table = list(csv.reader(io.StringIO(r.get_data().decode("utf-8").lstrip("﻿")), delimiter=";"))
v1 = next((t for t in table if t and t[5].endswith("/c-v1")), [])
v2 = next((t for t in table if t and t[5].endswith("/c-v2")), [])
check("the export writes the dates back in the same terms (the end as its last day), so an export imports unchanged",
      table[0][-2:] == ["validFrom", "validUntil"] and v1[-2:] == ["", "2027-03-31"] and v2[-2:] == ["2027-04-01", ""],
      (table[0], v1, v2))

# ===================================================================================================== safety-critical
before = [{"linktype": "gs1:epil", "href": "https://x/l", "hreflang": ["en"], "validUntil": "2027-04-01T03:00:00Z"}]
after = [{"linktype": "gs1:epil", "href": "https://x/l", "hreflang": ["en"], "validUntil": "2027-05-01T03:00:00Z"}]
found = safetylinks.changes(before, after)
check("a new end of a safety-critical link is a change of it, with its dates",
      [(c["change"], c["untilBefore"], c["untilAfter"]) for c in found]
      == [("changed", "2027-04-01T03:00:00Z", "2027-05-01T03:00:00Z")]
      and safetylinks.line(found[0]) == "~ gs1:epil [en] https://x/l (… … 2027-04-01T03:00:00Z → 2027-05-01T03:00:00Z)",
      found)
check("…the same dates: no change; a link without dates keeps the lines of before",
      safetylinks.changes(after, after) == [] and safetylinks.line(safetylinks.changes([], [
          {"linktype": "gs1:epil", "href": "https://x/l", "hreflang": ["en"]}])[0]) == "+ gs1:epil [en] https://x/l")
check("…a new version is added with its start", safetylinks.line(safetylinks.changes([], [
    {"linktype": "gs1:epil", "href": "https://x/v", "hreflang": ["en"], "validFrom": "2027-04-01T03:00:00Z"}])[0])
    == "+ gs1:epil [en] https://x/v (2027-04-01T03:00:00Z … …)")
SENT.clear()
r = eva.post("/portal/api/record", json=record(A, [links[0], row("gs1:epil", "https://acme.example/leaflet-v3",
                                                                 validUntil="2027-04-01"),
                                                   row("gs1:epil", "https://acme.example/leaflet-v4", validFrom="2027-04-02"),
                                                   links[3]]), headers=ORIGIN)
told = [p for u, t, p in SENT if t == "safety-link-changed"]
check("saving only a new end of the leaflet tells the organisation's administrators, the dates in the message",
      r.status_code == 200 and told and "2027-04-02T03:00:00Z" in told[0]["changes"], (r.get_json(), told))
ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
r = eva.post("/portal/api/record", json=record(A, [links[0], row("gs1:epil", "https://acme.example/leaflet-v3",
                                                                 validUntil="2027-04-02"),
                                                   row("gs1:epil", "https://acme.example/leaflet-v4", validFrom="2027-04-03"),
                                                   links[3]]), headers=ORIGIN)
check("…and with a reason required, a new end asks for one (change.reasonRequired)",
      r.status_code == 422 and code(r) == "change.reasonRequired", r.get_json())
r = eva.post("/portal/api/record", json=record(A, [links[0], row("gs1:epil", "https://acme.example/leaflet-v3",
                                                                 validUntil="2027-04-01"),
                                                   row("gs1:epil", "https://acme.example/leaflet-v4", validFrom="2027-04-02"),
                                                   row("gs1:promotion", "https://acme.example/summer",
                                                       validFrom="2026-12-01T09:00", validUntil="2027-01-20")]),
             headers=ORIGIN)
check("…but not for a new end of a link that is not safety-critical", r.status_code == 200, r.get_json())
ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)

# ===================================================================================================== link checks
lines = [{"anchor": "/01/0" + A, "links": [
    {"linktype": "gs1:epil", "href": "https://acme.example/ended", "validUntil": "2020-01-01T00:00:00Z"},
    {"linktype": "gs1:epil", "href": "https://acme.example/next", "validFrom": "2099-01-01T00:00:00Z"}]}]
found = safetylinks.addresses(lines, [])
check("the scheduled checks of safety-critical links leave out an ended link, keep a scheduled one",
      list((found.get(None) or {}).keys()) == ["https://acme.example/next"], found)
mock_data_entry.upsert({"anchor": f"/01/0{gtin('7891234', 6)}", "itemDescription": "x", "defaultLinktype": "gs1:pip",
                        "links": [{"linktype": "gs1:pip", "href": "https://acme.example/now", "hreflang": ["en"], "title": "t"},
                                  {"linktype": "gs1:promotion", "href": "https://acme.example/gone", "hreflang": ["en"],
                                   "title": "t", "validUntil": "2020-01-01T00:00:00Z"}]})
r = eva.post("/portal/api/links/jobs", json={"scope": "all"}, headers=ORIGIN)
job = portal.jobs._col().find_one({"_id": r.get_json().get("token")}) or {}
urls = [item["url"] for item in job.get("urls") or []]
check("the check of every record leaves out ended links (their targets may be gone), keeps the others",
      r.status_code in (200, 202) and "https://acme.example/now" in urls and "https://acme.example/gone" not in urls
      and "https://acme.example/summer" in urls, (r.status_code, urls))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
