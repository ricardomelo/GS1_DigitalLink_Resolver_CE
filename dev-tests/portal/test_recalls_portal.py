#!/usr/bin/env python3
"""
Recalls started from the portal (Documentation/adr/0078-records-switched-off-and-recalls.md, third delivery):
POST /portal/api/record/recall starting a recall of a product (the key's own record) or of a batch (its record created
with the notice only when it has none) and ending it, through the data entry API: the attribute recall {since}, the
notice a gs1:recallStatus link from since, the earlier ones ending then, ended leaving the notice; who may (editors in
their prefixes, not readers, not another organisation's codes, not a serial number); the refusals (already, not in
effect, not found, a batch of a key without its own record, the notice's address and language); a save that would
end or remove the notice, and a delete, refused while the recall lasts; the journal's versions (recall-started,
recall-ended) and the messages recall-started and recall-ended to the organisation's administrators in place of the
message of a changed safety-critical link; a safety-critical change: the reason, the signature and the approval by a
second person (written anew when approved); GET /record and the records list giving the recall; the overview counting
recalls in effect and the scans that opened a notice (people's only); the Requests screen's filter recall; the tenant
API's routes; a record with qualifiers saved without a target of the key's default type.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_recalls_portal.py
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3451
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_recalls_portal_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8451", PORTAL_COOKIE_SECURE="false",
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
import approvals  # noqa: E402
import journal  # noqa: E402
import recalls  # noqa: E402
import requestlog  # noqa: E402
import safetylinks  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8451"}
failures = []
mails = []
portal.notify.send = lambda user, template, **params: mails.append((user, template, params)) or True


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


def params(r):
    return (r.get_json(silent=True) or {}).get("params") or {}


def put(value, links, qualifiers=None):
    doc = {"anchor": f"/01/0{value}", "itemDescription": "Item " + value[-3:], "defaultLinktype": "gs1:pip",
           "links": links}
    if qualifiers:
        doc["qualifiers"] = qualifiers
    mock_data_entry.upsert(doc)


def L(kind, href, **extra):
    return {"linktype": kind, "href": href, "title": kind, "hreflang": ["en"], **extra}


def stored(value, qualifiers=None):
    entries = mock_data_entry.v3(f"01_0{value}")
    return next((e for e in entries if (e.get("qualifiers") or []) == (qualifiers or [])), None)


def notices(entry):
    return [l for l in (entry or {}).get("links") or [] if l.get("linktype") == "gs1:recallStatus"]


def told(template):
    return [(u, p) for u, t, p in mails if t == template]


def versions(anchor, qpath, detail):
    return [e for e in journal.for_record(anchor, qpath, acme["id"]) if (e.get("detail") or "").startswith(detail)]


acme = tenants.create("Acme Labs", ["7894682"], "root")
beta = tenants.create("Beta Care", ["7897531"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("ivo", "editor", acme["id"]),
                           ("rui", "reader", acme["id"]), ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
A, B, C, D, E = (gtin("7894682", n) for n in (1, 2, 3, 4, 5))
X = gtin("7897531", 1)
OLD = "https://acme.example/recall"
put(A, [L("gs1:pip", "https://acme.example/p"), L("gs1:epil", "https://acme.example/leaflet"), L("gs1:recallStatus", OLD)])
put(A, [L("gs1:pip", "https://acme.example/lot1")], [{"10": "L1"}])
put(A, [L("gs1:pip", "https://acme.example/s1")], [{"21": "S1"}])
put(B, [L("gs1:pip", "https://acme.example/b")])
put(C, [L("gs1:pip", "https://acme.example/c")])
put(D, [L("gs1:pip", "https://acme.example/d1")], [{"10": "X1"}])      # a key without a record of its own
put(X, [L("gs1:pip", "https://beta.example/x")])
eva, ivo, rui, bob, ana = (signed_in(n) for n in ("eva", "ivo", "rui", "bob", "ana"))
NOTICE = "https://acme.example/recall/2026-12"


def recall(client, value, start=True, qualifiers="", **extra):
    body = {"key": "01", "value": value, "qualifiers": qualifiers, "start": start}
    if start:
        body = {"url": NOTICE, "title": "Return it to the pharmacy", "hreflang": ["en"], **body}
    return client.post("/portal/api/record/recall", json={**body, **extra}, headers=ORIGIN)


# ================================================================== starting a product's recall
r = recall(eva, A, reason="Quality deviation")
entry = stored(A)
since = (entry.get("recall") or {}).get("since") or ""
check("an editor starts the product's recall: 200 recall.started, recall {since} (UTC) written through the data "
      "entry API", r.status_code == 200 and code(r) == "recall.started" and len(since) == 20 and since.endswith("Z")
      and r.get_json().get("since") == since, (r.status_code, r.get_json(), entry.get("recall")))
got = {l["href"]: l for l in notices(entry)}
check("…the notice a gs1:recallStatus link from since, with its title and language",
      got.get(NOTICE, {}).get("validFrom") == since and not got[NOTICE].get("validUntil")
      and got[NOTICE].get("title") == "Return it to the pharmacy" and got[NOTICE].get("hreflang") == ["en"], got)
check("…the earlier recall status link kept as history, ending at since", got.get(OLD, {}).get("validUntil") == since
      and not got[OLD].get("validFrom"), got.get(OLD))
check("…its other links untouched", sorted(l["linktype"] for l in entry["links"])
      == ["gs1:epil", "gs1:pip", "gs1:recallStatus", "gs1:recallStatus"], entry["links"])
check("…the answer gives the record's new revision", r.get_json().get("revision") == portal.revision.of(entry),
      r.get_json())
events = versions(f"/01/0{A}", "", "recall-started")
check("…a version in the journal: an update whose detail says recall-started, with the reason",
      len(events) == 1 and events[0].get("action") == "update" and events[0].get("reason") == "Quality deviation",
      events)
started = told("recall-started")
check("…recall-started told to the organisation's administrators: the record, the records it covers, the notice, who",
      [u for u, _ in started] == ["ana"] and started[0][1]["record"] == f"/01/0{A}" and started[0][1]["count"] == 3
      and started[0][1]["notice"] == NOTICE and started[0][1]["by"] == "eva" and started[0][1]["approved"] == "-"
      and started[0][1]["reason"] == "Quality deviation", started)
check("…in place of the message of a changed safety-critical link", not told("safety-link-changed"), told("safety-link-changed"))
record = eva.get(f"/portal/api/record?key=01&value=0{A}").get_json()
check("GET /record gives the recall's start, what a recall of it covers and how many records",
      record.get("recall") == since and record.get("recallCovers") == "product" and record.get("recallCount") == 3
      and record.get("recalls") == [{"qualifiers": [], "since": since}], {k: record.get(k) for k in ("recall", "recallCovers", "recallCount", "recalls")})
lot = eva.get(f"/portal/api/record?key=01&value=0{A}&qualifiers=/10/L1").get_json()
check("…a batch's record: no recall of its own, covered by its product's (the key's recalls)",
      lot.get("recall") is None and lot.get("recallCovers") == "batch" and lot.get("recallCount") == 1
      and lot.get("recalls") == [{"qualifiers": [], "since": since}], lot)
serial = eva.get(f"/portal/api/record?key=01&value=0{A}&qualifiers=/21/S1").get_json()
check("…a serial number's record cannot be recalled (recallCovers null)", serial.get("recallCovers") is None, serial)
rows = {(r["value"], r.get("qpath") or ""): r for r in eva.get("/portal/api/records").get_json()["records"]}
check("the records list gives the recall's start of the record recalled, none for the others",
      rows[(f"0{A}", "")].get("recall") == since and rows[(f"0{A}", "/10/L1")].get("recall") is None,
      (rows.get((f"0{A}", "")), rows.get((f"0{A}", "/10/L1"))))

# ================================================================== refusals
r = recall(eva, A)
check("starting it again: 422 recall.already with its start", code(r) == "recall.already" and params(r).get("at") == since,
      r.get_json())
check("a reader may not (403)", recall(rui, B).status_code == 403)
r = recall(bob, A)
check("another organisation's code: 403 access.prefix, nothing written", r.status_code == 403
      and code(r) == "access.prefix", r.get_json())
r = recall(eva, A, qualifiers="/21/S1")
check("a serial number's record: 422 recall.notAllowed", code(r) == "recall.notAllowed", r.get_json())
r = recall(eva, B, url="ftp://acme.example/x")
check("a notice that is not an http(s) address is refused as a target is, nothing written",
      r.status_code == 422 and str(code(r)).startswith("link.") and not stored(B).get("recall"), r.get_json())
r = recall(eva, B, hreflang=[])
check("…a notice without a language: 422 link.languageRequired", code(r) == "link.languageRequired", r.get_json())
r = recall(eva, B, start="yes")
check("start that is not true or false: 422 request.fieldInvalid", code(r) == "request.fieldInvalid", r.get_json())
r = recall(eva, gtin("7894682", 9))
check("a code without records: 422 record.notFound", code(r) == "record.notFound", r.get_json())
r = recall(eva, B, start=False)
check("ending a recall not in effect: 422 recall.notInEffect", code(r) == "recall.notInEffect", r.get_json())
r = recall(eva, D, qualifiers="/10/X2")
check("a batch of a key without a record of its own: 422 default.required (a plain scan would reach nothing)",
      code(r) == "default.required" and stored(D, [{"10": "X2"}]) is None, r.get_json())
r = recall(eva, D)
check("…the product of a key without a record of its own: 422 record.notFound, none created",
      code(r) == "record.notFound" and stored(D) is None, r.get_json())
root = signed_in("root")
root.put("/portal/api/targets/required", json={"enabled": True}, headers=ORIGIN)
r = recall(eva, B)
check("the installation requiring a list of hosts for safety-critical links, an organisation without one: the notice "
      "refused (422 link.safetyListRequired)", code(r) == "link.safetyListRequired" and not stored(B).get("recall"),
      r.get_json())
root.put("/portal/api/targets/required", json={"enabled": False}, headers=ORIGIN)
ana.put("/portal/api/targets/hosts", json={"tenant": acme["id"], "hosts": ["acme.example"], "scope": "safety"},
        headers=ORIGIN)
r = recall(eva, B, url="https://elsewhere.example/recall")
check("…the organisation's list of hosts: a notice elsewhere refused as a target is, nothing written",
      r.status_code == 422 and str(code(r)).startswith("link.urlNotAllowed") and not stored(B).get("recall"),
      r.get_json())
ana.put("/portal/api/targets/hosts", json={"tenant": acme["id"], "hosts": []}, headers=ORIGIN)

# ================================================================== the record while the recall lasts
rows_now = [{"linkType": l["linktype"], "url": l["href"], "title": l.get("title") or "", "hreflang": l["hreflang"],
             **{f: l[f] for f in ("validFrom", "validUntil") if l.get(f)}} for l in stored(A)["links"]]
save = {"key": "01", "value": f"0{A}", "description": "Item A", "defaultLinkType": "gs1:pip"}
r = eva.post("/portal/api/record", json={**save, "links": [x for x in rows_now if x["url"] != NOTICE]}, headers=ORIGIN)
check("a save removing the notice while the recall lasts: 422 recall.noticeOpen, nothing written",
      code(r) == "recall.noticeOpen" and params(r).get("at") == since and len(notices(stored(A))) == 2, r.get_json())
ended_rows = [{**x, "validUntil": "2027-01-10T12:00"} if x["url"] == NOTICE else x for x in rows_now]
r = eva.post("/portal/api/record", json={**save, "links": ended_rows}, headers=ORIGIN)
check("…a save giving the notice an end: 422 recall.noticeOpen", code(r) == "recall.noticeOpen", r.get_json())
r = eva.post("/portal/api/record", json={**save, "description": "Item A, renamed", "links": rows_now}, headers=ORIGIN)
check("…a save keeping it: 200, the recall still in effect", r.status_code == 200
      and stored(A).get("recall", {}).get("since") == since and stored(A)["itemDescription"] == "Item A, renamed",
      r.get_json())
r = eva.delete(f"/portal/api/record?key=01&value=0{A}", headers=ORIGIN)
check("a delete while the recall lasts: 422 recall.deleteRefused, the record kept",
      code(r) == "recall.deleteRefused" and stored(A) is not None, r.get_json())

# ================================================================== a batch's recall, its record created
mails.clear()
r = recall(eva, A, qualifiers="/10/L9", url="https://acme.example/recall/L9", reason="Batch L9")
batch = stored(A, [{"10": "L9"}]) or {}
check("a batch without a record, from the key's record: 200, its record created with the notice only and the recall",
      r.status_code == 200 and [(l["linktype"], l["href"]) for l in batch.get("links") or []]
      == [("gs1:recallStatus", "https://acme.example/recall/L9")] and (batch.get("recall") or {}).get("since"),
      (r.get_json(), batch))
check("…without a target of the key's default type, the key's default type unchanged",
      batch.get("defaultLinktype") == "gs1:pip" and stored(A).get("defaultLinktype") == "gs1:pip", batch)
check("…recall-started names the batch's record and the records naming the batch (1)",
      [(p["record"], p["count"]) for _, p in told("recall-started")] == [(f"/01/0{A}/10/L9", 1)], told("recall-started"))
check("…its creation a version in the journal (recall-started)",
      [e.get("action") for e in versions(f"/01/0{A}", "/10/L9", "recall-started")] == ["create"])
view = eva.get(f"/portal/api/record?key=01&value=0{A}&qualifiers=/10/L9").get_json()
check("GET /record copes with the batch's record without a default-type link: its one target, its recall",
      view.get("exists") is True and [l["linkType"] for l in view.get("links") or []] == ["gs1:recallStatus"]
      and view.get("recall") == batch["recall"]["since"] and view.get("recallCovers") == "batch", view)
rows9 = [{"linkType": "gs1:recallStatus", "url": "https://acme.example/recall/L9", "title": "Notice L9",
          "hreflang": ["en"], "validFrom": batch["links"][0]["validFrom"]}]
r = eva.post("/portal/api/record", json={"key": "01", "value": f"0{A}", "qualifiers": {"10": "L9"},
                                         "description": "Batch L9", "defaultLinkType": "gs1:recallStatus",
                                         "links": rows9}, headers=ORIGIN)
check("the editor saves that batch's record (its first target a recall status): 200, the key's default type kept",
      r.status_code == 200 and stored(A, [{"10": "L9"}])["defaultLinktype"] == "gs1:pip"
      and stored(A, [{"10": "L9"}])["links"][0]["title"] == "Notice L9", r.get_json())
put(D, [L("gs1:pip", "https://acme.example/d3")], [{"10": "X3"}])
r = eva.post("/portal/api/record", json={"key": "01", "value": f"0{D}", "qualifiers": {"10": "X1"},
                                         "description": "Batch X1", "defaultLinkType": "gs1:epil",
                                         "links": [{"linkType": "gs1:epil", "url": "https://acme.example/x1",
                                                    "hreflang": ["en"]}]}, headers=ORIGIN)
check("…a key without a record of its own still needs its default type on its records (422 default.sharedMismatch)",
      r.status_code == 422 and code(r) == "default.sharedMismatch", r.get_json())

# ================================================================== ending a recall
mails.clear()
r = recall(eva, A, start=False, reason="Recall closed")
entry = stored(A)
check("an editor ends the product's recall: 200 recall.ended, the attribute removed",
      r.status_code == 200 and code(r) == "recall.ended" and not entry.get("recall"), (r.get_json(), entry.get("recall")))
check("…the notice stays the record's recall status link, without an end",
      any(l["href"] == NOTICE and not l.get("validUntil") for l in notices(entry)), notices(entry))
check("…a version in the journal (recall-ended)", len(versions(f"/01/0{A}", "", "recall-ended")) == 1)
check("…recall-ended told to the administrators, nothing else",
      [(u, t) for u, t, _ in mails] == [("ana", "recall-ended")] and mails[0][2]["notice"] == NOTICE
      and mails[0][2]["reason"] == "Recall closed", mails)
check("…the batch's recall goes on", (stored(A, [{"10": "L9"}]).get("recall") or {}).get("since"))
check("a change's line names the recall (the messages and the Approvals screen)",
      safetylinks.line({"change": "recall-started", "linktype": "gs1:recallStatus", "hreflang": [], "context": [],
                        "before": None, "after": NOTICE, "covers": "batch"}) == f"! recall-started (batch) {NOTICE}")

# ================================================================== the overview and the Requests screen
now = datetime.now(timezone.utc).replace(tzinfo=None)
events_col = requestlog.events()


def event(value, rc, dev="mobile"):
    events_col.insert_one({"t": now - timedelta(minutes=5), "m": "GET", "f": "uri", "s": 307, "o": "redirect",
                           "dev": dev, "ai": "01", "v": "0" + value, "cp": value, "lt": "", "rc": rc,
                           "expiresAt": now + timedelta(days=90)})


for rc, dev in (("product", "mobile"), ("batch", "desktop"), ("batch", "automated"), (None, "mobile")):
    event(A, rc, dev)
events_col.update_many({"rc": None}, {"$unset": {"rc": ""}})          # a scan answered as usual, without rc
event(X, "product")
rec = ana.get("/portal/api/overview?days=30").get_json()["records"]
check("the overview counts the recalls in effect, of a product and of a batch, in the scope",
      rec.get("recallsProduct") == 0 and rec.get("recallsBatch") == 1, rec)
check("…and the scans that opened a notice, people's only, in the scope", rec.get("recallRequests") == 2,
      rec.get("recallRequests"))
rows = ana.get("/portal/api/requests?outcome=recall").get_json().get("events") or []
check("the Requests screen's filter recall: the requests a notice answered, with rc", sorted(e["recall"] for e in rows)
      == ["batch", "product"], [e.get("recall") for e in rows])

# ================================================================== a reason, a signature, a second person
r = ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
r = recall(eva, B)
check("with a reason required: 422 change.reasonRequired naming the record and the recall among the changes",
      code(r) == "change.reasonRequired" and params(r).get("record") == f"/01/0{B}"
      and f"! recall-started (product) {NOTICE}" in params(r).get("changes", []) and not stored(B).get("recall"),
      r.get_json())
ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
r = recall(eva, B, reason="Contamination")
check("with a signature required: 422 change.signatureRequired, nothing written",
      code(r) == "change.signatureRequired" and not stored(B).get("recall"), r.get_json())
r = recall(eva, B, reason="Contamination", signature={"password": "eva-password-long"})
check("…signed: 200, the version carries the signature", r.status_code == 200 and stored(B).get("recall")
      and (versions(f"/01/0{B}", "", "recall-started")[0].get("signatures") or [{}])[0].get("by") == "eva", r.get_json())
ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
mails.clear()
r = recall(eva, C, reason="Wrong label")
held = r.get_json() or {}
check("with a second person required: 202 approval.pending, nothing written",
      r.status_code == 202 and code(r) == "approval.pending" and not stored(C).get("recall")
      and not notices(stored(C)), held)
check("…the pending change's lines name the recall and the notice added",
      [c["change"] for c in held.get("changes") or []] == ["added", "recall-started"], held.get("changes"))
check("…its approvers told, no recall-started yet", [(u, t) for u, t, _ in mails] == [("ana", "approval-requested"),
                                                                                     ("ivo", "approval-requested")],
      mails)
r = ivo.post("/portal/api/record/recall", json={"key": "01", "value": C, "start": True, "url": NOTICE,
                                                 "hreflang": ["en"], "reason": "again"}, headers=ORIGIN)
check("…another start meanwhile: 409 approval.pendingExists", r.status_code == 409
      and code(r) == "approval.pendingExists", r.get_json())
asked = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
mails.clear()
r = ana.post(f"/portal/api/approvals/{held.get('pending')}/approve", json={}, headers=ORIGIN)
entry = stored(C)
check("approved: the recall written then (since not before the approval), the notice from since",
      r.status_code == 200 and (entry.get("recall") or {}).get("since", "") >= asked
      and [l.get("validFrom") for l in notices(entry)] == [entry["recall"]["since"]], (r.get_json(), entry))
ev = versions(f"/01/0{C}", "", "recall-started")
check("…the version's detail names the recall and the approval, with the author's reason",
      len(ev) == 1 and "approval=" in ev[0]["detail"] and ev[0].get("reason") == "Wrong label", ev)
check("…recall-started names its author and its approver; the author told of the approval",
      sorted((u, t) for u, t, _ in mails) == [("ana", "recall-started"), ("eva", "approval-approved")]
      and told("recall-started")[0][1]["by"] == "eva" and told("recall-started")[0][1]["approved"] == "ana", mails)
r = recall(eva, C, start=False, reason="Closed")
check("ending it is held too (202), the recall kept until approved", r.status_code == 202
      and stored(C).get("recall"), r.get_json())
ana.post(f"/portal/api/approvals/{r.get_json().get('pending')}/approve", json={}, headers=ORIGIN)
check("…approved: the recall ended", not stored(C).get("recall") and len(versions(f"/01/0{C}", "", "recall-ended")) == 1)

# ================================================================== the tenant API
ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
r = ana.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:write", "records:read"], "days": 30},
             headers=ORIGIN)
H = {"Authorization": f"Bearer {(r.get_json() or {}).get('key', '')}"}
api = portal.app.test_client()
got = api.get(f"/portal/api/v1/records/01/0{B}", headers=H).get_json() or {}
check("the tenant API's record gives recall (its start), null without one", got.get("recall") == stored(B)["recall"]["since"]
      and (api.get(f"/portal/api/v1/records/01/0{C}", headers=H).get_json() or {}).get("recall", "x") is None, got)
r = api.post(f"/portal/api/v1/recalls/01/0{A}?qualifiers=/10/L1", json={"url": NOTICE, "hreflang": ["en"],
                                                                         "reason": "ERP"}, headers=H)
check("POST /recalls starts a batch's recall: 200 recall.started, its ETag the record's revision",
      r.status_code == 200 and code(r) == "recall.started" and stored(A, [{"10": "L1"}]).get("recall")
      and r.headers.get("ETag", "").strip('"') == portal.revision.of(stored(A, [{"10": "L1"}])), r.get_json())
r = api.delete(f"/portal/api/v1/recalls/01/0{A}?qualifiers=/10/L1&reason=ERP", headers=H)
check("DELETE /recalls ends it: 200 recall.ended", r.status_code == 200 and code(r) == "recall.ended"
      and not stored(A, [{"10": "L1"}]).get("recall"), r.get_json())
r = api.delete(f"/portal/api/v1/recalls/01/0{A}?qualifiers=/10/L77&reason=ERP", headers=H)
check("…a record that does not exist: 404 record.notFound", r.status_code == 404 and code(r) == "record.notFound",
      r.get_json())
ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
r = api.post(f"/portal/api/v1/recalls/01/0{E}", json={"url": NOTICE, "hreflang": ["en"], "reason": "ERP"}, headers=H)
check("…a signature required: an API key cannot sign (404 for a code without records first)",
      r.status_code in (403, 404), r.get_json())
put(E, [L("gs1:pip", "https://acme.example/e")])
r = api.post(f"/portal/api/v1/recalls/01/0{E}", json={"url": NOTICE, "hreflang": ["en"], "reason": "ERP"}, headers=H)
check("…403 signature.required, nothing written", r.status_code == 403 and code(r) == "signature.required"
      and not stored(E).get("recall"), r.get_json())

# ================================================================== the module
check("recalls.covers: the key's record a product, AI 10 alone a batch, anything else none",
      (recalls.covers([]), recalls.covers([("10", "L1")]), recalls.covers([("10", "L1"), ("21", "S")]),
       recalls.covers([("22", "V")])) == ("product", "batch", None, None))
check("the pending changes of the organisation are closed", approvals.count_open(acme["id"]) == 0)

print()
if failures:
    print(f"{len(failures)} check(s) FAILED")
    sys.exit(1)
print("All checks passed.")
