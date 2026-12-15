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
    """Opens a closed account again; the deletion that was scheduled, or None when there was none."""
    account = users.get(username)
    before = closing(account)
    if before:
        users.set_deletion(username, None)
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
    counts["jobs"] = store.col("jobs").delete_many({"user": username, "type": {"$ne": "mail"},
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
