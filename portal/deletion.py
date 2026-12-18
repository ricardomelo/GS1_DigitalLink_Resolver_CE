"""
A person deletes their own account (Documentation/adr/0086-account-and-organisation-deletion.md).

The deletion is asked for in the portal (Options → Your data), confirmed with the password (and a code of the app with
two-step verification) and, when mail is on and the account has an address, by a single-use link (tokens.py, purpose
"delete"). Once confirmed it is scheduled: the account keeps "deletion" {requested, at, organisation, records} and is
closed — its sessions end, and a sign-in shows only the closed account's page (app.py, CLOSING_ALLOWED) — until the
grace period ends (PORTAL_DELETION_GRACE_DAYS, 30 by default, 0 to 90). The worker's hourly housekeeping then deletes
it (app.delete_due_accounts()). Cancelling removes "deletion" and nothing else changed.

clean_up() removes what a person leaves behind besides the account itself: session records, single-use links, sign-in
throttle entries, archives and uploads, jobs not finished, pending changes awaiting approval (withdrawn), and the API
keys they created (revoked) when the person deletes their own account (an administrator's removal keeps the keys: the
organisation decides, ADR 0086 §6.4). The journal is never touched (ADR 0026): its events stay for their retention.

An organisation's last enabled administrator deletes the organisation with the account (ADR 0086 §2.3, delivery 2):
the account's "deletion" has organisation true and the records' choice, and the organisation keeps "deletion" {at,
requested, by, records} — closed: its other people cannot sign in and their sessions end (app.tenant_blocked()), while
its records keep answering scans and its API keys keep working. At the end a worker job (app.run_organisation_job(),
type ORGANISATION_JOB) deletes its records a key at a time, journalled, unless they are left to the installation, and
always keeps the keys with a recall in force; then remove_organisation() removes the rest of what it owns, its people
and the tenant.
"""
import os
import re
from datetime import timedelta

import store
import tokens
import users

GRACE_DEFAULT, GRACE_MAX = 30, 90
SSO_RECENT_SECONDS = 15 * 60          # a single sign-on account confirms with a sign-in this recent (ADR 0086 §3.2)
RECORDS = ("delete", "operator")      # an organisation's records at the end: deleted, or left to the installation
FINISHED = ("finished", "failed", "cancelled")       # jobs.STATES that are over
ORGANISATION_JOB = "organisation-delete"             # the worker job that deletes an organisation (ADR 0086 §5.3)
KEPT_JOBS = ("mail", ORGANISATION_JOB)               # jobs a person's clean-up leaves: messages, the deletion itself
REASON = "Organisation deleted"                      # the records' reason for change in the journal (ADR 0086 §5.3)
# the sign-in throttle's keys that name a user (app.login_keys(), the code step, the password change, recovery)
THROTTLE_KEYS = ("user-addr:{}|", "user:{}", "code-user:{}", "password-user:{}", "forgot-user:{}")


class DeletionError(ValueError):
    """A deletion refused: the message code, its HTTP status and its parameters."""

    def __init__(self, code: str, status: int = 422, **params):
        super().__init__(code)
        self.code, self.status, self.params = code, status, params


def grace_days() -> int:
    """PORTAL_DELETION_GRACE_DAYS: whole days, 0 to GRACE_MAX; the default when empty or not a number."""
    text = (os.environ.get("PORTAL_DELETION_GRACE_DAYS", "") or "").strip()
    try:
        value = int(text) if text else GRACE_DEFAULT
    except ValueError:
        value = GRACE_DEFAULT
    return min(max(value, 0), GRACE_MAX)


def closing(account: dict | None) -> dict | None:
    """The scheduled deletion of an account ({requested, at, organisation, records}), or None."""
    value = (account or {}).get("deletion")
    return value if isinstance(value, dict) and value.get("at") else None


def schedule(username: str, organisation: bool = False, records: str = "delete") -> dict:
    """Closes the account until the end of the grace period: "deletion" stored, its sessions and single-use links
    ended. Returns the deletion."""
    if records not in RECORDS:
        raise DeletionError("deletion.recordsInvalid")
    now = store.now()
    value = {"requested": now, "at": now + timedelta(days=grace_days()), "organisation": bool(organisation),
             "records": records}
    if not users.set_deletion(username, value):
        raise DeletionError("users.unknown", 404, user=username)
    tokens.purge(username)
    import sessions
    sessions.end_user(username)
    return value


def cancel(username: str) -> dict | None:
    """Opens a closed account again, and the organisation it asked to delete with it; the deletion that was
    scheduled, or None when there was none."""
    account = users.get(username)
    before = closing(account)
    if before:
        users.set_deletion(username, None)
        if before.get("organisation") and account.get("tenant"):
            import tenants
            tenants.set_deletion(account["tenant"], None)
    return before


def due(now=None) -> list[str]:
    """The accounts whose grace period has ended, oldest first."""
    now = now or store.now()
    return [doc["_id"] for doc in users._users().find({"deletion.at": {"$lte": now}}, {"_id": 1})
            .sort("deletion.at", 1)]


def _throttle_query(username: str) -> dict:
    name = re.escape(username.lower())
    patterns = [re.escape(key.split("{}")[0]) + name + re.escape(key.split("{}")[1]) for key in THROTTLE_KEYS]
    return {"key": {"$regex": "^(" + "|".join(p + ("" if p.endswith("\\|") else "$") for p in patterns) + ")",
                    "$options": "i"}}


def clean_up(username: str, revoke_keys: bool) -> dict:
    """What the person leaves behind besides the account (module docstring): the counts of what was removed."""
    import apikeys
    import approvals
    import sessions
    counts = {"sessions": sessions.end_user(username), "links": tokens.purge(username)}
    counts["throttle"] = store.col("login_failures").delete_many(_throttle_query(username)).deleted_count
    counts["files"] = store.col("export_files").delete_many({"user": username}).deleted_count
    counts["jobs"] = store.col("jobs").delete_many({"user": username, "type": {"$nin": list(KEPT_JOBS)},
                                                    "state": {"$nin": list(FINISHED)}}).deleted_count
    withdrawn = 0
    for pending in list(approvals._col().find({"author": username, "state": {"$in": list(approvals.OPEN)}})):
        if approvals.close(pending, "withdrawn", username, "account deleted"):
            withdrawn += 1
    counts["pending"] = withdrawn
    revoked = 0
    if revoke_keys:
        now = store.now()
        for doc in list(store.col("api_keys").find({"createdBy": username})):
            if apikeys.state(doc, now) == "active":
                apikeys.revoke(doc["_id"], doc.get("tenant"), username)
                revoked += 1
    counts["keys"] = revoked
    return counts


def active_keys(username: str) -> int:
    """The API keys the person created that still work (revoked when the account is deleted)."""
    import apikeys
    now = store.now()
    return sum(1 for doc in store.col("api_keys").find({"createdBy": username})
               if apikeys.state(doc, now) == "active")


# --------------------------------------------------------------------------- an organisation (ADR 0086, delivery 2)
def tenant_closing(tenant: dict | None) -> dict | None:
    """The scheduled deletion of an organisation ({at, requested, by, records}), or None."""
    value = (tenant or {}).get("deletion")
    return value if isinstance(value, dict) and value.get("at") else None


def requester(account: dict | None) -> bool:
    """Whether the account asked for its organisation's deletion (the one person of a closed organisation who signs
    in, to its closed account's page)."""
    return bool((closing(account) or {}).get("organisation"))


def schedule_organisation(tenant_id: str, username: str, value: dict) -> dict:
    """Closes the organisation with its last administrator's account (value: the account's deletion): "deletion"
    stored on the tenant, the sessions of its other people ended. Returns the organisation's deletion."""
    import sessions
    import tenants
    closed = {"at": value["at"], "requested": value["requested"], "by": username, "records": value["records"]}
    if not tenants.set_deletion(tenant_id, closed):
        raise DeletionError("tenants.unknown", 404)
    sessions.end_users(name for name, a in users.load().items() if a.get("tenant") == tenant_id and name != username)
    return closed


def cancel_organisation(tenant_id: str) -> dict | None:
    """Opens a closed organisation again, and the account that asked for it; the deletion there was, or None."""
    import tenants
    before = tenant_closing(tenants.get(tenant_id))
    if before:
        tenants.set_deletion(tenant_id, None)
        account = users.get(before.get("by"))
        if account and requester(account) and account.get("tenant") == tenant_id:
            users.set_deletion(before["by"], None)
    return before


def kept_keys(lines: list[dict]) -> set[str]:
    """The keys of summary lines that have a record under a recall in force: every record of such a key stays and
    passes to the installation (ADR 0086 §5.2: the notice keeps reaching the people who hold the product)."""
    import recalls
    return {line["anchor"] for line in lines if recalls.in_effect(line)}


def records_plan(lines: list[dict]) -> dict:
    """{records, recalls, deleted} of an organisation's summary lines: how many records, how many stay because their
    key has a recall in force, how many go when the records are deleted."""
    kept = kept_keys(lines)
    held = sum(1 for line in lines if line["anchor"] in kept)
    return {"records": len(lines), "recalls": held, "deleted": len(lines) - held}


def remove_organisation(tenant: dict, tenant_list: list[dict]) -> dict:
    """What an organisation owns besides its records and its people (ADR 0086 §6.2): domains (their sites on the host
    stay until removed by hand), brands and forwarding rules of its prefixes, single sign-on, API keys, request counts,
    alerts and their history, the safety checks' state, the link check budget, pending changes, jobs and archives.
    The counts of what was removed."""
    import apikeys  # noqa: F401  (the collection's indexes)
    import approvals
    import branding
    import domains
    import forwarding
    import monitor
    import requestlog
    import safetylinks
    import sso
    tid = tenant["id"]
    counts = {"domains": 0}
    for doc in domains.load(tid):
        try:
            domains.remove(domains.name_of(doc), tid)
            counts["domains"] += 1
        except users.UserError:                         # a claim gone meanwhile: the delete_many below
            continue
    store.col("domains").delete_many({"tenant": tid})
    counts["brands"] = sum(store.col("branding").delete_one({"_id": doc["_id"]}).deleted_count
                           for doc in branding.load(tid))
    counts["forwarding"] = sum(store.col(forwarding.COLLECTION).delete_one({"_id": rule["prefix"]}).deleted_count
                               for rule in forwarding.rules() if branding.owner(rule["prefix"], tenant_list) == tid)
    counts["sso"] = 1 if sso.remove(sso.scope_id(tid)) else 0
    counts["keys"] = store.col("api_keys").delete_many({"tenant": tid}).deleted_count
    counts["requestCounts"] = requestlog.daily().delete_many(
        requestlog.scope_filter(tenant_list, tid, None, False)).deleted_count
    counts["alerts"] = store.col(monitor.COLLECTION).delete_many({"tenant": tid}).deleted_count
    store.col(monitor.HISTORY).delete_many({"tenant": tid})
    store.col(safetylinks.STATE).delete_many({"_id": tid})
    import linkcheck
    store.col(linkcheck.BUDGET).delete_many({"_id": {"$regex": "^" + re.escape(tid) + "\\|"}})
    counts["pending"] = store.col(approvals.COLLECTION).delete_many({"tenant": tid}).deleted_count
    mine = {"$or": [{"tenant": tid}, {"scope": tid}], "type": {"$nin": list(KEPT_JOBS)}}
    exports = [doc["_id"] for doc in store.col("jobs").find(mine, {"_id": 1})]
    counts["archives"] = store.col("export_files").delete_many({"export": {"$in": exports}}).deleted_count
    counts["jobs"] = store.col("jobs").delete_many(mine).deleted_count
    return counts
