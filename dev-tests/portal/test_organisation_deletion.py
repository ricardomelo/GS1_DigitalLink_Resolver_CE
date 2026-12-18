#!/usr/bin/env python3
"""
An organisation deleted with its last administrator (Documentation/adr/0086-account-and-organisation-deletion.md, delivery
2): what the dialog is told (the counts: people, records, records that stay because their key has a recall in force,
domains, API keys); the refusals (the organisation not chosen, an unknown choice for the records); the e-mailed link
carrying the choice; the closed organisation (its other people's sessions ended and their sign-in refused, the
administrator who asked signing in to the closed account's page, its records still answering and its API keys still
working, Organisations showing it); the messages organisation-closing (to its other people and the server
administrators) and organisation-deleted; cancelling by the person, by a server administrator (DELETE
/portal/api/tenants/<id>/deletion), and between the job's queueing and its run; at the end the worker job deleting its
records a key at a time, journalled with the reason "Organisation deleted" and the administrator as author, keeping
the keys with a recall in force, then what it owns, its people and the tenant (tenant-remove); records left to the
installation kept and passed to the operator; another organisation untouched.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; the worker is run
here, one job at a time, with the real mail job and a stand-in relay.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_organisation_deletion.py
"""
import os
import sys
import tempfile
import threading
from datetime import timedelta

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3489
ORIGIN = "https://id.example.org"
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_organisation_deletion_{os.getpid()}",
                  PORTAL_ORIGIN=ORIGIN, PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL=ORIGIN,
                  RESOLVER_ORG_NAME="Example Operator", PORTAL_TIME_ZONE="America/Sao_Paulo",
                  PORTAL_MAIL_HOST="127.0.0.1", PORTAL_MAIL_PORT="2599", PORTAL_MAIL_SECURITY="starttls",
                  PORTAL_MAIL_FROM="Link portal <noreply@example.org>")
os.environ.pop("PORTAL_DELETION_GRACE_DAYS", None)
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False, email="root@operator.example")
users.create("root-two", "root-two-password-long", "admin", must_change=False, email="two@operator.example")
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401
import deletion  # noqa: E402
import jobs  # noqa: E402
import mail  # noqa: E402
import notify  # noqa: E402
import store  # noqa: E402
import tenants  # noqa: E402
import worker  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def signed_in(name, password=None):
    client = portal.app.test_client()
    r = client.post("/portal/api/login", json={"username": name, "password": password or f"{name}-password-long"})
    assert r.status_code == 200, (name, r.get_json())
    return client


def code(r):
    return (r.get_json() or {}).get("code")


def params(r):
    return (r.get_json() or {}).get("params") or {}


DELIVERED, QUEUED = [], []
mail.send = lambda msg: DELIVERED.append({"to": msg["To"], "subject": msg["Subject"],
                                          "text": msg.get_body(("plain",)).get_content()}) or "250 ok"


def relay(job, reporter):
    QUEUED.append({"user": job["user"], "template": job.get("template"), "to": job.get("to"),
                   "text": job.get("text") or "", "final": job.get("final")})
    notify.run_mail_job(job, reporter)


WORKER = worker.Worker({**portal.JOB_RUNNERS, "mail": relay}, "external")


def run_jobs():
    while WORKER.run_once():
        pass


def sent(template, user=None):
    run_jobs()
    return [m for m in QUEUED if m["template"] == template and (user is None or m["user"] == user)]


def events(action, user=None):
    query = {"action": action, **({"user": user} if user else {})}
    return list(store.col("journal").find(query).sort("seq", 1))


def link_token(text):
    marker = "#delete="
    return text.split(marker, 1)[1].split()[0] if marker in text else None


def gtin(body13):
    """A GTIN-14 with its check digit."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


LINK = [{"linktype": "gs1:pip", "href": "https://acme.example.com/p", "title": "Product", "hreflang": ["en"]}]
NOTICE = {"linktype": "gs1:recallStatus", "href": "https://acme.example.com/recall", "title": "Recall",
          "hreflang": ["en"]}


def put(value, entries):
    """A key's records straight into the stand-in: [(qualifiers, recalled)]."""
    mock_data_entry.DB[f"01_{value}"] = {"default": "gs1:pip", "entries": [
        {"qualifiers": q, "itemDescription": f"Item {value}", "informative": [],
         "links": [dict(l) for l in LINK] + ([dict(NOTICE)] if recalled else []),
         **({"recall": {"since": "2026-12-01T10:00:00Z"}} if recalled else {})} for q, recalled in entries]}


def records_of(value):
    doc = mock_data_entry.DB.get(f"01_{value}")
    return len(doc["entries"]) if doc else 0


acme = tenants.create("Acme Foods", ["7890001"], "root")
beta = tenants.create("Beta Pharma", ["7890002"], "root")
gamma = tenants.create("Gamma Drinks", ["7890003"], "root")
for name, role, tenant, email in (("ana", "admin", acme, "ana@acme.example"), ("edu", "editor", acme, "edu@acme.example"),
                                  ("lia", "reader", acme, None), ("solo", "admin", beta, "solo@beta.example"),
                                  ("gil", "admin", gamma, None)):
    users.create(name, f"{name}-password-long", role, tenant=tenant["id"], must_change=False, email=email)

A, B, C = gtin("0789000100001"), gtin("0789000100002"), gtin("0789000100003")
D, E = gtin("0789000200001"), gtin("0789000300001")
put(A, [([], False), ([{"10": "L1"}], False), ([{"10": "L2"}], False)])    # three records, no recall
put(B, [([], True), ([{"10": "L1"}], False)])                               # the product recalled: the key stays
put(C, [([], False), ([{"10": "L9"}], True)])                                # a batch recalled: the key stays
put(D, [([], False)])                                                        # another organisation's
put(E, [([], False), ([{"10": "L1"}], False)])                              # gamma's, left to the installation
store.col("record_meta").insert_one({"_id": portal.meta.key(f"/01/{A}", ""), "createdBy": "ana", "createdAt": store.now()})
# what acme owns besides its records and people
store.col("domains").insert_one({"_id": "links.acme.example", "tenant": acme["id"], "verified": True,
                                 "added": store.now(), "addedBy": "ana"})
store.col("branding").insert_one({"_id": "7890001", "name": "Acme"})
store.col("branding").insert_one({"_id": "7890002", "name": "Beta"})
store.col("forwarding_rules").insert_many([{"_id": "7890001", "url": "https://old.acme.example"},
                                           {"_id": "7890002", "url": "https://old.beta.example"}])
store.col("sso").insert_one({"_id": acme["id"], "issuer": "https://idp.acme.example", "enabled": False})
store.col("request_daily").insert_many([{"day": "2026-12-01", "cp": "7890001", "total": 5},
                                        {"day": "2026-12-01", "cp": "7890002", "total": 7}])
store.col("alerts").insert_one({"_id": "404:" + acme["id"], "check": "404:" + acme["id"], "tenant": acme["id"]})
store.col("alert_history").insert_one({"tenant": acme["id"], "check": "404:" + acme["id"], "raisedAt": store.now()})
store.col("pending_changes").insert_one({"_id": "q" * 24, "tenant": acme["id"], "author": "edu", "state": "pending",
                                         "anchor": f"/01/{A}", "qpath": "", "created": store.now(),
                                         "expiresAt": store.now() + timedelta(days=7)})

# ------------------------------------------------------------------------------------------------ what the dialog is told
ana = signed_in("ana")
r = ana.post("/portal/api/keys", json={"name": "Acme ERP", "scopes": ["records:read"], "days": 30})
ACME_KEY = (r.get_json() or {}).get("key")
assert r.status_code == 201 and ACME_KEY, r.get_json()
plan = ana.get("/portal/api/account/deletion").get_json() or {}
counts = plan.get("organisationCounts") or {}
check("the last administrator's plan counts what goes with the organisation",
      plan.get("lastAdmin") is True and counts == {"people": 3, "records": 7, "recalls": 4, "deleted": 3, "domains": 1,
                                                    "apiKeys": 1}, counts)
check("the plan offers the records' choices", plan.get("records") == ["delete", "operator"], plan.get("records"))
edu = signed_in("edu")
check("another person's plan carries no organisation counts",
      edu.get("/portal/api/account/deletion").get_json().get("organisationCounts") is None)

# ------------------------------------------------------------------------------------------------ refusals
r = ana.post("/portal/api/account/deletion", json={"username": "ana", "password": "ana-password-long"})
check("without choosing the organisation, the last administrator is refused, the organisation named",
      r.status_code == 409 and code(r) == "deletion.lastAdmin" and params(r).get("organisation") == "Acme Foods",
      r.get_json())
r = ana.post("/portal/api/account/deletion", json={"username": "ana", "password": "ana-password-long",
                                                   "organisation": True, "records": "keep-some"})
check("an unknown choice for the records is refused", r.status_code == 422 and code(r) == "deletion.recordsInvalid",
      r.get_json())
check("nothing was asked by the refusals", not events("deletion-request") and not deletion.closing(users.get("ana")))

# ------------------------------------------------------------------------------------------------ the link carries the choice
os.environ["PORTAL_DELETION_GRACE_DAYS"] = "0"
r = ana.post("/portal/api/account/deletion", json={"username": "ana", "password": "ana-password-long",
                                                   "organisation": True, "records": "delete"})
check("with the organisation chosen: 202, a link sent", r.status_code == 202 and code(r) == "deletion.linkSent",
      r.get_json())
request = events("deletion-request", "ana")
check("the request is journalled with the organisation and the records' choice",
      request and "with the organisation, records delete" in (request[-1].get("detail") or ""), request)
TOKEN = link_token((sent("deletion-confirm", "ana") or [{"text": ""}])[-1]["text"])
check("the link's token keeps the choice", (store.col("tokens").find_one({"user": "ana", "purpose": "delete"}) or {})
      .get("data") == {"organisation": True, "records": "delete"})
anonymous = portal.app.test_client()
r = anonymous.post("/portal/api/account/deletion/check", json={"token": TOKEN})
check("the link's check names the organisation and the choice",
      r.status_code == 200 and r.get_json().get("organisation") == "Acme Foods" and r.get_json().get("records") == "delete",
      r.get_json())
check("nothing closed before the link is opened", not deletion.tenant_closing(tenants.get(acme["id"]))
      and edu.get("/portal/api/records").status_code == 200)
r = anonymous.post("/portal/api/account/deletion/confirm", json={"token": TOKEN})
check("the link confirms it: 200 deletion.scheduled", r.status_code == 200 and code(r) == "deletion.scheduled",
      r.get_json())
closed = deletion.tenant_closing(tenants.get(acme["id"])) or {}
check("the organisation is closed: by ana, records delete, the account's day",
      closed.get("by") == "ana" and closed.get("records") == "delete"
      and closed.get("at") == (deletion.closing(users.get("ana")) or {}).get("at")
      and (deletion.closing(users.get("ana")) or {}).get("organisation") is True, closed)
check("the organisation is not marked disabled (its API keys keep working)", tenants.get(acme["id"])["disabled"] is False)
check("the journal's deletion-scheduled says the organisation goes too",
      "with the organisation, records delete" in (events("deletion-scheduled", "ana")[-1].get("detail") or ""))

# ------------------------------------------------------------------------------------------------ the closed organisation
check("its other people's session records are removed", store.col("sessions").count_documents({"user": "edu"}) == 0)
check("its other people's sessions ended", edu.get("/portal/api/config").status_code == 401)
r = anonymous.post("/portal/api/login", json={"username": "edu", "password": "edu-password-long"})
check("its other people cannot sign in", r.status_code == 403 and code(r) == "auth.tenantDisabled", r.get_json())
ana = signed_in("ana")
config = ana.get("/portal/api/config").get_json() or {}
check("the administrator who asked signs in to the closed account's page, the organisation named",
      (config.get("deletion") or {}).get("organisation") is True and (config.get("tenant") or {}).get("name") == "Acme Foods",
      config.get("deletion"))
check("and nothing else", ana.get("/portal/api/records").status_code == 403)
r = portal.app.test_client().get("/portal/api/v1/records", headers={"Authorization": f"Bearer {ACME_KEY}"})
check("its API keys keep working", r.status_code == 200, r.status_code)
check("its records keep answering", records_of(A) == 3 and records_of(B) == 2)
root = signed_in("root")
listed = {t["id"]: t for t in root.get("/portal/api/tenants").get_json().get("tenants", [])}
check("Organisations shows the deletion's day, who asked and the records' choice",
      (listed[acme["id"]].get("deletion") or {}).get("by") == "ana"
      and listed[acme["id"]]["deletion"].get("records") == "delete" and listed[acme["id"]]["deletion"].get("day")
      and listed[beta["id"]].get("deletion") is None, listed[acme["id"]].get("deletion"))
closing = sent("organisation-closing")
check("organisation-closing goes to its other people with an address and to the server administrators, not to ana",
      sorted(m["user"] for m in closing) == ["edu", "root", "root-two"], [m["user"] for m in closing])
check("organisation-closing tells the day, who asked and the records: 3 deleted, 4 staying",
      closing and all("Acme Foods" in m["text"] and "ana" in m["text"] and " 3 " in m["text"] and " 4 " in m["text"]
                      for m in closing), closing[:1])
check("the person who asked is told by deletion-scheduled", len(sent("deletion-scheduled", "ana")) == 1)

# ------------------------------------------------------------------------------------------------ the end: the job
with portal.app.test_request_context():
    portal.set_scope("ana", {**users.get("ana"), "tenant": acme["id"]})
    portal.g.change_reason = deletion.REASON
    check("a key whose recall started after the list was read is left whole, nothing journalled",
          portal.delete_organisation_key(f"/01/{B}") == 0 and records_of(B) == 2
          and not [e for e in events("delete") if e.get("anchor") == f"/01/{B}"])
QUEUED.clear()
check("the housekeeping leaves the account to the organisation's job", portal.delete_due_accounts() == 0
      and users.get("ana") is not None)
job = jobs.active(deletion.ORGANISATION_JOB, tenant=acme["id"])
check("the organisation's deletion is queued once, as the administrator who asked",
      job and job["user"] == "ana" and portal.queue_due_organisations() == 0, job)
before_deletes = len(events("delete"))
run_jobs()
check("the job deleted the records of the keys without a recall", records_of(A) == 0, records_of(A))
check("the keys with a recall in force stay whole (the product's and the batch's)", records_of(B) == 2 and records_of(C) == 2)
check("another organisation's records untouched", records_of(D) == 1 and records_of(E) == 2)
deletes = events("delete")[before_deletes:]
check("each record deleted is journalled: three events, the reason 'Organisation deleted', by ana, not the operator",
      len(deletes) == 3 and all(e.get("reason") == "Organisation deleted" and e["user"] == "ana"
                                and e.get("tenant") == acme["id"] and not e.get("byOperator") for e in deletes),
      [(e.get("user"), e.get("reason"), e.get("byOperator")) for e in deletes])
check("the deleted records' metadata is gone", store.col("record_meta").count_documents({"_id": {"$regex": A}}) == 0)
check("the tenant is removed; its prefix is the operator's now", tenants.get(acme["id"]) is None
      and tenants.owner(f"/01/{B}", tenants.load()) is None)
check("its people are removed", all(users.get(n) is None for n in ("ana", "edu", "lia")) and users.get("solo"))
check("its domains, brand, forwarding rule and single sign-on are removed, the others kept",
      store.col("domains").count_documents({}) == 0 and [d["_id"] for d in store.col("branding").find()] == ["7890002"]
      and [d["_id"] for d in store.col("forwarding_rules").find()] == ["7890002"]
      and store.col("sso").count_documents({}) == 0)
check("its API keys, request counts, alerts and pending changes are removed",
      store.col("api_keys").count_documents({"tenant": acme["id"]}) == 0
      and [d["cp"] for d in store.col("request_daily").find()] == ["7890002"]
      and store.col("alerts").count_documents({"tenant": acme["id"]}) == 0
      and store.col("alert_history").count_documents({"tenant": acme["id"]}) == 0
      and store.col("pending_changes").count_documents({"tenant": acme["id"]}) == 0)
r = portal.app.test_client().get("/portal/api/v1/records", headers={"Authorization": f"Bearer {ACME_KEY}"})
check("its API key no longer works", r.status_code == 401, r.status_code)
removed = events("tenant-remove")
detail = removed[-1].get("detail") if removed else ""
check("the journal records tenant-remove by ana with the choice and the counts",
      removed and removed[-1]["user"] == "ana" and "records=delete" in detail and "deleted=3" in detail
      and "left=4" in detail and "people=3" in detail and "domains=1" in detail, detail)
check("the journal records account-delete for each person",
      sorted(e["user"] for e in events("account-delete")) == ["ana", "edu", "lia"])
run_jobs()
done = [m for m in QUEUED if m["template"] == "deletion-done"]
check("each person with an address gets the last message, sent although the account is gone",
      sorted(m["user"] for m in done) == ["ana", "edu"] and all(m["final"] for m in done)
      and any(d["to"].endswith("ana@acme.example") for d in DELIVERED), done)
deleted_msgs = [m for m in QUEUED if m["template"] == "organisation-deleted"]
check("organisation-deleted goes to the server administrators with the counts and the prefixes",
      sorted(m["user"] for m in deleted_msgs) == ["root", "root-two"]
      and all("Acme Foods" in m["text"] and "7890001" in m["text"] for m in deleted_msgs), deleted_msgs[:1])

# ------------------------------------------------------------------------------------------------ cancelling
os.environ.pop("PORTAL_DELETION_GRACE_DAYS")
gil = signed_in("gil")
r = gil.post("/portal/api/account/deletion", json={"username": "gil", "password": "gil-password-long",
                                                   "organisation": True, "records": "operator"})
check("without an address the organisation is closed at once", r.status_code == 200
      and (deletion.tenant_closing(tenants.get(gamma["id"])) or {}).get("records") == "operator", r.get_json())
gil = signed_in("gil")
r = gil.delete("/portal/api/account/deletion")
check("the person cancels: the account and the organisation open again",
      r.status_code == 200 and not deletion.closing(users.get("gil"))
      and not deletion.tenant_closing(tenants.get(gamma["id"])) and gil.get("/portal/api/records").status_code == 200,
      r.get_json())
gil.post("/portal/api/account/deletion", json={"username": "gil", "password": "gil-password-long",
                                               "organisation": True, "records": "operator"})
jobs.create(deletion.ORGANISATION_JOB, "gil", "queued", 0, tenant=gamma["id"])
run_jobs()
check("a job run before the organisation's day deletes nothing", tenants.get(gamma["id"]) is not None
      and users.get("gil") is not None and records_of(E) == 2)
solo = signed_in("solo")
r = solo.delete(f"/portal/api/tenants/{gamma['id']}/deletion")
check("an organisation's administrator cannot cancel in Organisations", r.status_code == 403
      and deletion.tenant_closing(tenants.get(gamma["id"])), r.get_json())
r = root.delete(f"/portal/api/tenants/{gamma['id']}/deletion")
check("a server administrator cancels it in Organisations: both open again",
      r.status_code == 200 and code(r) == "deletion.cancelledOrganisation" and params(r).get("name") == "Gamma Drinks"
      and not deletion.closing(users.get("gil")) and not deletion.tenant_closing(tenants.get(gamma["id"])), r.get_json())
check("the cancellation is journalled with the organisation",
      any(e.get("detail") == f"gil by root with the organisation {gamma['id']}" for e in events("deletion-cancel")),
      [e.get("detail") for e in events("deletion-cancel")])
r = root.delete(f"/portal/api/tenants/{gamma['id']}/deletion")
check("nothing to cancel then", r.status_code == 404 and code(r) == "deletion.none", r.get_json())
r = root.delete("/portal/api/tenants/t-000000000000/deletion")
check("an unknown organisation", r.status_code == 404 and code(r) == "tenants.unknown", r.get_json())

os.environ["PORTAL_DELETION_GRACE_DAYS"] = "0"
gil = signed_in("gil")
gil.post("/portal/api/account/deletion", json={"username": "gil", "password": "gil-password-long",
                                               "organisation": True, "records": "operator"})
portal.delete_due_accounts()
check("its job is queued", jobs.active(deletion.ORGANISATION_JOB, tenant=gamma["id"]) is not None)
root.delete(f"/portal/api/tenants/{gamma['id']}/deletion")
run_jobs()
check("cancelled after the job was queued: the job ends without deleting anything",
      tenants.get(gamma["id"]) is not None and users.get("gil") is not None and records_of(E) == 2)

gil = signed_in("gil")
gil.post("/portal/api/account/deletion", json={"username": "gil", "password": "gil-password-long",
                                               "organisation": True, "records": "operator"})
portal.delete_due_accounts()
run_jobs()
check("records left to the installation stay and pass to the operator",
      tenants.get(gamma["id"]) is None and users.get("gil") is None and records_of(E) == 2
      and tenants.owner(f"/01/{E}", tenants.load()) is None)
detail = events("tenant-remove")[-1].get("detail") or ""
check("tenant-remove says the records were left: none deleted", "records=operator" in detail and "deleted=0" in detail
      and "left=2" in detail, detail)
os.environ.pop("PORTAL_DELETION_GRACE_DAYS")

print()
print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
