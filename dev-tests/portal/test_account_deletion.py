#!/usr/bin/env python3
"""
A person deletes their own account (Documentation/adr/0086-account-and-organisation-deletion.md, delivery 1): what the
dialog is told (grace days, the e-mailed link, how the person confirms, the API keys revoked); the refusals (the user
name typed wrong, a wrong password, support access, an organisation's last administrator, the last server
administrator, a single sign-on account without a recent sign-in); the e-mailed link (purpose "delete", never usable to
set a password, nor a password link to delete), its check and its confirmation, once; a closed account (sessions ended,
only its page's calls allowed, its archive downloadable), cancelled by the person or by an administrator of its
organisation (not by another's); the account closed at once without mail; at the end of the grace period the worker's
housekeeping deleting it with what it leaves behind (sessions, links, throttle entries, archives, jobs not finished,
pending changes withdrawn, the API keys it created revoked) while the journal keeps its events and records the deletion,
the last message still sent and earlier ones skipped; an administrator's removal sharing the clean-up but keeping the
keys; PORTAL_DELETION_GRACE_DAYS read and bounded; the journal's events and the messages in every step.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; the worker is run
here, one job at a time, with the real mail job and a stand-in relay.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_account_deletion.py
"""
import os
import sys
import tempfile
import threading
import time
from datetime import timedelta

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3497
ORIGIN = "https://id.example.org"
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_account_deletion_{os.getpid()}",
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
users.create("root-two", "root-two-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401
import deletion  # noqa: E402
import jobs  # noqa: E402
import mail  # noqa: E402
import notify  # noqa: E402
import sessions  # noqa: E402
import store  # noqa: E402
import tenants  # noqa: E402
import tokens  # noqa: E402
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


# the real mail job, with a stand-in relay: what reaches the relay, and what the job decided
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


acme = tenants.create("Acme Foods", ["7890001"], "root")
beta = tenants.create("Beta Pharma", ["7890002"], "root")
for name, role, tenant, email in (("ana", "admin", acme, "ana@acme.example"), ("bia", "admin", acme, "bia@acme.example"),
                                  ("kai", "admin", acme, "kai@acme.example"), ("edu", "editor", acme, "edu@acme.example"),
                                  ("lia", "reader", acme, None), ("solo", "admin", beta, "solo@beta.example"),
                                  ("sam", "editor", acme, "sam@acme.example")):
    users.create(name, f"{name}-password-long", role, tenant=tenant["id"], must_change=False, email=email)

# ------------------------------------------------------------------------------------------------ the grace period
for text, expected in (("", 30), ("7", 7), ("0", 0), ("abc", 30), ("-5", 0), ("200", 90), ("90", 90)):
    os.environ["PORTAL_DELETION_GRACE_DAYS"] = text
    check(f"PORTAL_DELETION_GRACE_DAYS={text!r} → {expected} days", deletion.grace_days() == expected, deletion.grace_days())
os.environ.pop("PORTAL_DELETION_GRACE_DAYS")

# ------------------------------------------------------------------------------------------------ what the dialog is told
edu = signed_in("edu")
r = edu.get("/portal/api/account/deletion")
plan = r.get_json() or {}
check("the plan: 30 days of grace, an e-mailed link, confirmed by password without a code",
      r.status_code == 200 and plan.get("graceDays") == 30 and plan.get("mail") is True
      and plan.get("confirm") == "password" and plan.get("withCode") is False and plan.get("scheduled") is None, plan)
check("the plan: an editor is neither the last administrator nor the last server administrator, nor in support",
      plan.get("lastAdmin") is False and plan.get("lastServerAdmin") is False and plan.get("support") is False
      and (plan.get("organisation") or {}).get("name") == "Acme Foods", plan)

bia = signed_in("bia")
r = bia.post("/portal/api/keys", json={"name": "bia's feed", "scopes": ["records:read"], "days": 30})
BIA_KEY = ((r.get_json() or {}).get("item") or {}).get("id")
assert r.status_code == 201 and BIA_KEY, r.get_json()
check("the plan counts the API keys the person created that still work",
      bia.get("/portal/api/account/deletion").get_json().get("apiKeys") == 1)

# ------------------------------------------------------------------------------------------------ refusals
r = edu.post("/portal/api/account/deletion", json={"username": "Edu", "password": "edu-password-long"})
check("the user name typed must be the person's own, exactly", r.status_code == 422 and code(r) == "deletion.nameWrong",
      r.get_json())
r = edu.post("/portal/api/account/deletion", json={"username": "edu", "password": "wrong-password-long"})
check("a wrong password is refused as a signature is", r.status_code == 422 and code(r) == "signature.invalid",
      r.get_json())
check("nothing was scheduled, nothing sent by the refusals",
      not deletion.closing(users.get("edu")) and not sent("deletion-confirm", "edu") and not events("deletion-request"))

solo = signed_in("solo")
r = solo.get("/portal/api/account/deletion")
check("the plan says when the person is their organisation's last administrator",
      r.get_json().get("lastAdmin") is True, r.get_json())
r = solo.post("/portal/api/account/deletion", json={"username": "solo", "password": "solo-password-long"})
check("an organisation's last administrator is refused without choosing the organisation (ADR 0086 §2.3)",
      r.status_code == 409 and code(r) == "deletion.lastAdmin" and not deletion.closing(users.get("solo")), r.get_json())

root_two = signed_in("root-two")
r = root_two.post("/portal/api/support", json={"tenant": acme["id"], "reason": "a question of theirs"})
assert r.status_code == 200, r.get_json()
r = root_two.post("/portal/api/account/deletion", json={"username": "root-two", "password": "root-two-password-long"})
check("no deletion in support access", r.status_code == 403 and code(r) == "deletion.readOnly", r.get_json())
check("the plan says so in support access", root_two.get("/portal/api/account/deletion").get_json().get("support") is True)
root_two.delete("/portal/api/support")

# ------------------------------------------------------------------------------------------------ the e-mailed link
r = edu.post("/portal/api/account/deletion", json={"username": "edu", "password": "edu-password-long"})
check("with mail and an address: 202, a link sent to the address shown",
      r.status_code == 202 and code(r) == "deletion.linkSent" and params(r).get("email") == "edu@acme.example",
      r.get_json())
check("not closed until the link is opened", not deletion.closing(users.get("edu"))
      and edu.get("/portal/api/records").status_code == 200)
confirm = sent("deletion-confirm", "edu")
TOKEN = link_token(confirm[-1]["text"]) if confirm else None
check("the message deletion-confirm carries the link (#delete=…), 24 hours and the 30 days",
      len(confirm) == 1 and TOKEN and "24" in confirm[0]["text"] and "30" in confirm[0]["text"]
      and f"{ORIGIN}/portal/login#delete=" in confirm[0]["text"], confirm)
check("the journal records the request, signed with the password",
      [(e["user"], (e.get("signatures") or [{}])[0].get("meaning")) for e in events("deletion-request")]
      == [("edu", "deletion")], events("deletion-request"))
check("the link's token is stored with the purpose delete, for 24 hours",
      [(d["purpose"], round((d["expiresAt"] - d["created"]).total_seconds() / 3600))
       for d in store.col("tokens").find({"user": "edu"})] == [("delete", 24)])

anonymous = portal.app.test_client()
r = anonymous.post("/portal/api/password/link/check", json={"token": TOKEN})
check("a deletion link never opens the password page", r.status_code == 410 and code(r) == "password.linkInvalid",
      r.get_json())
r = anonymous.post("/portal/api/password/link", json={"token": TOKEN, "newPassword": "another-password-long-1"})
check("nor sets a password, and is not used up by trying",
      r.status_code == 410 and users.verify("edu", "edu-password-long") and store.col("tokens").count_documents(
          {"user": "edu", "purpose": "delete"}) == 1, r.get_json())
reset = tokens.issue("sam", "reset")
r = anonymous.post("/portal/api/account/deletion/check", json={"token": reset})
r2 = anonymous.post("/portal/api/account/deletion/confirm", json={"token": reset})
check("a password link never confirms a deletion",
      r.status_code == 410 and code(r) == "deletion.linkInvalid" and r2.status_code == 410
      and not deletion.closing(users.get("sam")) and tokens.peek(reset), (r.get_json(), r2.get_json()))

r = anonymous.post("/portal/api/account/deletion/check", json={"token": TOKEN})
check("the link's check names the person and the grace days, without using it",
      r.status_code == 200 and r.get_json().get("user") == "edu" and r.get_json().get("graceDays") == 30
      and tokens.peek(TOKEN, ("delete",)), r.get_json())
before = store.now()
r = anonymous.post("/portal/api/account/deletion/confirm", json={"token": TOKEN})
value = deletion.closing(users.get("edu")) or {}
check("the link confirms it: 200 deletion.scheduled with the day",
      r.status_code == 200 and code(r) == "deletion.scheduled" and params(r).get("day"), r.get_json())
check("the deletion stored: requested now, 30 days later, the account alone",
      value and abs((value["at"] - before - timedelta(days=30)).total_seconds()) < 60
      and value.get("organisation") is False and value.get("records") == "delete", value)
check("the day is the deletion's in the installation's time zone",
      params(r).get("day") == portal.deletion_day(value.get("at")), (params(r), value))
check("the person's sessions ended", edu.get("/portal/api/config").status_code == 401)
r = anonymous.post("/portal/api/account/deletion/confirm", json={"token": TOKEN})
check("the link works once", r.status_code == 410 and code(r) == "deletion.linkInvalid", r.get_json())
check("the journal records the scheduled deletion and its day",
      [e["user"] for e in events("deletion-scheduled")] == ["edu"]
      and portal.deletion_day(value.get("at")) in (events("deletion-scheduled")[0].get("detail") or ""),
      events("deletion-scheduled"))
scheduled = sent("deletion-scheduled", "edu")
check("the message deletion-scheduled tells the day and where to cancel",
      len(scheduled) == 1 and portal.deletion_day(value["at"]) in scheduled[0]["text"]
      and f"{ORIGIN}/portal/" in scheduled[0]["text"], scheduled)

# ------------------------------------------------------------------------------------------------ a closed account
edu = signed_in("edu")
config = edu.get("/portal/api/config").get_json() or {}
check("a closed account still signs in; its configuration carries the deletion",
      (config.get("deletion") or {}).get("day") == portal.deletion_day(value["at"])
      and config["deletion"].get("organisation") is False, config.get("deletion"))
refused = {path: edu.get(path).status_code for path in ("/portal/api/records", "/portal/api/preferences",
                                                         "/portal/api/sessions", "/portal/api/second-factor")}
check("every other call is refused with account.closing",
      set(refused.values()) == {403} and code(edu.get("/portal/api/records")) == "account.closing", refused)
r = edu.post("/portal/api/account/export", json={})
check("the closed account still downloads its archive", r.status_code == 200 and r.data[:2] == b"PK", r.status_code)
r = edu.post("/portal/api/account/deletion", json={"username": "edu", "password": "edu-password-long"})
check("asking again says the day already scheduled", r.status_code == 409 and code(r) == "deletion.already"
      and params(r).get("day") == portal.deletion_day(value["at"]), r.get_json())
r = edu.delete("/portal/api/account/deletion")
check("the person cancels it: the account works again",
      r.status_code == 200 and code(r) == "deletion.cancelled" and not deletion.closing(users.get("edu"))
      and edu.get("/portal/api/records").status_code == 200, r.get_json())
check("the cancellation is journalled and told", [e["user"] for e in events("deletion-cancel")] == ["edu"]
      and len(sent("deletion-cancelled", "edu")) == 1)
r = edu.delete("/portal/api/account/deletion")
check("nothing to cancel then", r.status_code == 404 and code(r) == "deletion.none", r.get_json())

# ------------------------------------------------------------------------------------------------ without mail
lia = signed_in("lia")
check("without an address the plan says it is not e-mailed", lia.get("/portal/api/account/deletion").get_json().get("mail")
      is False)
r = lia.post("/portal/api/account/deletion", json={"username": "lia", "password": "lia-password-long"})
check("without an address it is closed at once", r.status_code == 200 and code(r) == "deletion.scheduled"
      and deletion.closing(users.get("lia")) and lia.get("/portal/api/config").status_code == 401, r.get_json())

ana = signed_in("ana")
listed = {u["username"]: u for u in ana.get("/portal/api/users").get_json().get("users", [])}
check("Users shows the day of a deletion to the organisation's administrators",
      listed["lia"].get("deletionAt") and not listed["edu"].get("deletionAt"), listed.get("lia"))
r = solo.delete("/portal/api/users/lia/deletion")
check("another organisation's administrator cannot cancel it", r.status_code == 422 and code(r) == "users.unknown"
      and deletion.closing(users.get("lia")), r.get_json())
r = ana.delete("/portal/api/users/lia/deletion")
check("the organisation's administrator cancels it",
      r.status_code == 200 and code(r) == "deletion.cancelledFor" and not deletion.closing(users.get("lia"))
      and any(e.get("detail") == "lia by ana" for e in events("deletion-cancel")), r.get_json())
r = ana.delete("/portal/api/users/edu/deletion")
check("an administrator cancelling nothing is told so", r.status_code == 404 and code(r) == "deletion.none")

# ------------------------------------------------------------------------------------------------ single sign-on only
store.col("users").update_one({"_id": "sam"}, {"$set": {"hash": ""}})
sam = portal.app.test_client()


def sso_session(client, name, age_seconds):
    with client.session_transaction() as s:
        s.update(user=name, fp=users.fingerprint(name), was_logged_in=True, since=int(time.time()) - age_seconds,
                 via="sso", **{sessions.COOKIE_KEY: sessions.open_record(name, "sso", 3600, 36000)})


sso_session(sam, "sam", 20 * 60)
plan = sam.get("/portal/api/account/deletion").get_json() or {}
check("a single sign-on account confirms by a recent sign-in", plan.get("confirm") == "sso"
      and plan.get("ssoRecent") is False, plan)
r = sam.post("/portal/api/account/deletion", json={"username": "sam"})
check("a sign-in older than 15 minutes is refused", r.status_code == 403 and code(r) == "deletion.signInAgain",
      r.get_json())
sso_session(sam, "sam", 5 * 60)
r = sam.post("/portal/api/account/deletion", json={"username": "sam"})
check("a sign-in of the last 15 minutes is enough (then the e-mailed link)", r.status_code == 202
      and code(r) == "deletion.linkSent" and any("sso" in (e.get("detail") or "") for e in events("deletion-request")),
      r.get_json())

# ------------------------------------------------------------------------------------------------ the last server administrator
root = signed_in("root")
os.environ["PORTAL_DELETION_GRACE_DAYS"] = "0"
r = root_two.post("/portal/api/account/deletion", json={"username": "root-two", "password": "root-two-password-long"})
check("a server administrator may delete their account while another remains", r.status_code == 200
      and code(r) == "deletion.scheduled", r.get_json())
r = root.get("/portal/api/account/deletion")
check("the other is then the last one (a closing administrator does not count)",
      r.get_json().get("lastServerAdmin") is True, r.get_json())
r = root.post("/portal/api/account/deletion", json={"username": "root", "password": "root-password-long"})
check("the last server administrator is refused", r.status_code == 422 and code(r) == "users.lastAdmin", r.get_json())

# ------------------------------------------------------------------------------------------------ the end of the grace period
bia = signed_in("bia")
store.col("login_failures").insert_many([{"key": "user:bia", "at": store.now()},
                                         {"key": "user-addr:bia|10.0.0.9", "at": store.now()},
                                         {"key": "user:bianca", "at": store.now()}])
store.col("export_files").insert_one({"_id": "import-bia:0", "export": "import-bia", "n": 0, "data": b"x", "user": "bia",
                                      "upload": True, "expiresAt": store.now() + timedelta(hours=1)})
QUEUED_JOB = jobs.create("import", "bia", "prepared", 0)
DONE_JOB = jobs.create("linkcheck", "bia", "queued", 0)
store.col("jobs").update_one({"_id": DONE_JOB}, {"$set": {"state": "finished"}})
store.col("pending_changes").insert_one({"_id": "p" * 24, "tenant": acme["id"], "author": "bia", "state": "pending",
                                         "anchor": "01/07890001000019", "qpath": "", "created": store.now(),
                                         "expiresAt": store.now() + timedelta(days=7)})
logins_before = len(events("login", "bia"))
r = bia.post("/portal/api/account/deletion", json={"username": "bia", "password": "bia-password-long"})
TOKEN = link_token(sent("deletion-confirm", "bia")[-1]["text"])
r = anonymous.post("/portal/api/account/deletion/confirm", json={"token": TOKEN})
check("with no grace days the deletion is due at once", r.status_code == 200 and "bia" in deletion.due(), r.get_json())
notify.send("bia", "password-changed", when=notify.now_text())       # queued before the deletion, not yet sent
sent("deletion-scheduled", "bia")
DELIVERED.clear()
QUEUED.clear()
notify.send("bia", "password-changed", when=notify.now_text())
deleted = portal.delete_due_accounts()
check("the housekeeping deletes the accounts due (bia and root-two), never the last server administrator",
      deleted == 2 and users.get("bia") is None and users.get("root-two") is None and users.get("root"), deleted)
check("the person's session records and links are gone",
      store.col("sessions").count_documents({"user": "bia"}) == 0 and store.col("tokens").count_documents({"user": "bia"}) == 0)
check("the sign-in throttle's entries naming the person are gone, another name's kept",
      sorted(d["key"] for d in store.col("login_failures").find({"key": {"$regex": "bia"}})) == ["user:bianca"])
check("the person's archives and uploads are gone", store.col("export_files").count_documents({"user": "bia"}) == 0)
check("jobs not finished are gone, finished ones left to expire",
      store.col("jobs").find_one({"_id": QUEUED_JOB}) is None and store.col("jobs").find_one({"_id": DONE_JOB}))
pending = store.col("pending_changes").find_one({"_id": "p" * 24}) or {}
check("pending changes awaiting approval are withdrawn", pending.get("state") == "withdrawn"
      and pending.get("closedBy") == "bia", pending)
key = store.col("api_keys").find_one({"_id": BIA_KEY}) or {}
check("the API keys the person created are revoked", key.get("revoked") and key.get("revokedBy") == "bia", key)
check("the journal keeps the person's events and records the deletion",
      len(events("login", "bia")) == logins_before >= 1
      and sorted(e["user"] for e in events("account-delete")) == ["bia", "root-two"], events("account-delete"))
detail = next((e.get("detail") or "" for e in events("account-delete", "bia")), "")
check("the event's detail counts what was removed", "keys=1" in detail and "pending=1" in detail
      and "throttle=2" in detail and "files=1" in detail, detail)
run_jobs()
final = [m for m in QUEUED if m["template"] == "deletion-done" and m["user"] == "bia"]
check("the last message is queued as final and reaches the address after the account is gone",
      final and final[0]["final"] is True and any(d["to"].endswith("bia@acme.example") for d in DELIVERED), (final, DELIVERED))
check("a message queued earlier for the person is skipped once the account is gone",
      [m for m in QUEUED if m["template"] == "password-changed"] and not any(
          "password" in d["subject"].lower() for d in DELIVERED), DELIVERED)
check("the person's address is no longer in any account", not any(
    a.get("email") == "bia@acme.example" for a in users.load().values()))
r = anonymous.post("/portal/api/login", json={"username": "bia", "password": "bia-password-long"})
check("the deleted account cannot sign in", r.status_code == 401)
check("a closed account still due tomorrow is not deleted", "lia" not in deletion.due()
      and users.get("lia") is not None)
os.environ.pop("PORTAL_DELETION_GRACE_DAYS")

# ------------------------------------------------------------------------------------------------ an administrator's removal
kai = signed_in("kai")
r = kai.post("/portal/api/keys", json={"name": "kai's feed", "scopes": ["records:read"], "days": 30})
KAI_KEY = ((r.get_json() or {}).get("item") or {}).get("id")
store.col("export_files").insert_one({"_id": "import-kai:0", "export": "import-kai", "n": 0, "data": b"x", "user": "kai",
                                      "upload": True, "expiresAt": store.now() + timedelta(hours=1)})
r = ana.delete("/portal/api/users/kai")
key = store.col("api_keys").find_one({"_id": KAI_KEY}) or {}
check("an administrator's removal shares the clean-up but keeps the API keys (ADR 0086 §6.4)",
      r.status_code == 200 and store.col("export_files").count_documents({"user": "kai"}) == 0
      and not key.get("revoked"), (r.get_json(), key))

print()
print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
