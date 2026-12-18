"""
Import of an organisation's archive (Documentation/adr/0085-data-export-and-import.md §5, backlog item 11.1, delivery
2): what an archive checked by datatransfer.open_archive() would add to this installation, and adding it.

Server administrators only. The archive goes into a new organisation (its name and the archive's prefixes, none held by
another organisation here) or into an existing one (whose prefixes hold the archive's); the operator's archive into the
operator's codes. Nothing is overwritten: a part already here and the same is "identical", one here and not the same
"differs" and is kept (only records that differ may be replaced, by the administrator's choice: app.py), one that
cannot be taken "refused" with its reason. The preview (preview_parts()) and the import (apply_parts()) walk the same
rules, so that the preview's numbers are what the import does when nothing changed in between.

What the import makes (ADR 0085 §5.4): users without a password (invited by e-mail when mail is on and they have an
address, otherwise with a password nobody knows, for an administrator to reset), domains as claims to prove again,
brands and their logos, forwarding rules, and for a new organisation its settings as typed and its single sign-on
switched off without its secret; API keys are listed, never made; the daily request counts of days this installation
will not count again (recount_from()) and does not hold.

The archive's journal (§5.5) is kept apart, read only, in the collection "journal_imported" of the journal's database
(insert and read only for the portal, as the journal): one document per event, {_id "<import>:<n>", import, into,
origin, chain, at, expiresAt?, importedAt, event}, where event is the archive's event exactly as sealed, so that every
chain is checked from its own hashes (datatransfer.check_chain()); chain is "imported:<origin>/<the archive's
trail>/<category>". Events are kept as long as this installation keeps their category (journal.retention_days()),
counted from their own date.
"""
import base64
import secrets
from datetime import datetime, timedelta, timezone

from pymongo.errors import BulkWriteError

import approvals
import branding
import datatransfer
import details
import domains
import exportlimits
import forwarding
import journal
import mail
import reasons
import requestlog
import resolution
import safetylinks
import secondfactor
import signatures
import sso
import store
import targets
import tenants
import timezones
import users
from users import UserError

NEW_ID = "new-organisation"          # the organisation a preview into a new one stands for
SSO_FILE = "sso.json"
IMPORTED = "journal_imported"
SETTINGS = ("details", "requestLogDays", "timeZone", "exportLimits", "strictMode", "safetyChecks", "targetHosts",
            "secondFactorRequired", "approvalRequired", "reasonRequired", "signatureRequired")
SETTING_ERRORS = (ValueError, UserError, secondfactor.SecondFactorError)
SHOWN = 50                           # the refused and differing items a preview names, per part


class ImportRefused(Exception):
    """An import that cannot go into the target chosen: 422 with the code."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


# ------------------------------------------------------------------------------------------------ reading
def read(archive) -> dict:
    """Every file of a checked archive, each against its JSON Schema (datatransfer.read_checked()); the logos as bytes."""
    found = {name: datatransfer.read_checked(archive, name) for name in datatransfer.ORGANISATION_FILES}
    found["logos"] = {name: archive.read(name) for name in archive.namelist() if name.startswith("brands/")}
    return found


def within(prefix: str, held) -> bool:
    return any(str(prefix).startswith(h) for h in held or [])


def target_of(choice, name, organisation: dict, tenant_list: list[dict]) -> tuple[dict, list[dict]]:
    """The organisation an import goes into, and the organisations as the preview sees them: {"id" (None for the
    operator), "new", "name", "prefixes"}. A new organisation stands in the list under NEW_ID with the archive's
    prefixes and list of target hosts, so that every record is checked as it will be once it exists. ImportRefused
    when the choice cannot take the archive."""
    choice = str(choice or "").strip()
    operator = bool(organisation.get("operator"))
    prefixes = users.clean_prefixes(organisation.get("prefixes") or [])
    if choice == "operator":
        if not operator:
            raise ImportRefused("dataImport.notOperator")
        return {"id": None, "new": False, "name": "", "prefixes": []}, tenant_list
    if operator:
        raise ImportRefused("dataImport.operatorOnly")
    if choice == "new":
        if not prefixes:
            raise ImportRefused("dataImport.noPrefixes")
        for tenant in tenant_list:
            for theirs in tenant["prefixes"]:
                for mine in prefixes:
                    if tenants.overlap(mine, theirs):
                        raise ImportRefused("dataImport.prefixHeld", prefix=mine, tenant=tenant["name"])
        clean = tenants.clean_name(name if str(name or "").strip() else organisation.get("name"))
        if any(t["name"].casefold() == clean.casefold() for t in tenant_list):
            raise ImportRefused("tenants.nameExists", name=clean)
        hosts = organisation.get("targetHosts") or {}
        virtual = {"id": NEW_ID, "name": clean, "prefixes": prefixes, "disabled": False,
                   "targetHosts": list(hosts.get("hosts") or []), "targetHostsScope": hosts.get("scope") or "all"}
        return {"id": NEW_ID, "new": True, "name": clean, "prefixes": prefixes}, tenant_list + [virtual]
    tenant = next((t for t in tenant_list if t["id"] == choice), None)
    if tenant is None:
        raise ImportRefused("tenants.unknown")
    outside = [p for p in prefixes if not within(p, tenant["prefixes"])]
    if outside:
        raise ImportRefused("dataImport.prefixesOutside", prefix=outside[0], tenant=tenant["name"])
    return {"id": tenant["id"], "new": False, "name": tenant["name"], "prefixes": list(tenant["prefixes"])}, tenant_list


def new_targets(organisation: dict, tenant_list: list[dict]) -> dict:
    """What step 1 offers for an archive: whether it can go into a new organisation (and why not), and the existing
    organisations whose prefixes hold it."""
    if organisation.get("operator"):
        return {"operator": True, "new": None, "existing": []}
    try:
        target_of("new", organisation.get("name"), organisation, tenant_list)
        new = {"possible": True}
    except (ImportRefused, UserError) as exc:
        new = {"possible": False, "code": exc.code, "params": exc.params}
    prefixes = organisation.get("prefixes") or []
    existing = [{"id": t["id"], "name": t["name"]} for t in tenant_list
                if prefixes and all(within(p, t["prefixes"]) for p in prefixes)]
    return {"operator": False, "new": new, "existing": existing}


# ------------------------------------------------------------------------------------------------ the parts
class Part:
    """The preview of one part (or the result of its import): how many added, identical, differing and refused, the
    reasons of the refusals counted, and the first items refused or differing named."""

    def __init__(self):
        self.added, self.identical, self.differs, self.refused = 0, 0, 0, 0
        self.reasons: dict[str, int] = {}
        self.items: list[dict] = []

    def add(self, outcome: str, item: str = "", code: str | None = None) -> None:
        setattr(self, outcome, getattr(self, outcome) + 1)
        if code:
            self.reasons[code] = self.reasons.get(code, 0) + 1
        if outcome in ("refused", "differs") and len(self.items) < SHOWN:
            self.items.append({"item": item, "outcome": outcome, **({"code": code} if code else {})})

    def out(self) -> dict:
        return {"added": self.added, "identical": self.identical, "differs": self.differs, "refused": self.refused,
                "reasons": self.reasons, "items": self.items}


def _user_outcome(user: dict, target: dict) -> tuple[str, str | None]:
    name = user["username"]
    if not users.USERNAME.match(name):
        return "refused", "users.nameInvalid"
    here = users.get(name)
    into = None if target["new"] else target["id"]
    if here is not None:
        return ("identical", None) if not target["new"] and (here.get("tenant") or None) == into else \
            ("refused", "users.exists")
    if target["id"] is not None and any(not within(p, target["prefixes"]) for p in user.get("prefixes") or []):
        return "refused", "users.prefixOutsideTenant"
    if target["id"] is None and any(within(p, t["prefixes"]) for p in user.get("prefixes") or []
                                    for t in tenants.load()):
        return "refused", "users.prefixOfTenant"
    email = users.clean_email(user.get("email")) if user.get("email") else None
    if email and not target["new"] and store.col("users").find_one({"email": email, "tenant": into}, {"_id": 1}):
        return "refused", "users.emailExists"
    return "added", None


def _domain_outcome(doc: dict, target: dict, installation: str, counted: int) -> tuple[str, str | None]:
    try:
        name = domains.clean_name(doc["name"], installation)
    except UserError as exc:
        return "refused", exc.code
    into = None if target["new"] else target["id"]
    if not target["new"] and any(domains.name_of(d) == name for d in domains.load(into)):
        return "identical", None
    if domains._taken(name, into if not target["new"] else NEW_ID):
        return "refused", "domains.exists"
    if counted >= domains.MAX_PER_SCOPE:
        return "refused", "domains.tooMany"
    try:
        domains.clean_mode(doc.get("mode"))
        domains.clean_stem(doc.get("stem") or "")
    except UserError as exc:
        return "refused", exc.code
    return "added", None


def _logo(brand: dict, logos: dict) -> tuple[str | None, str | None]:
    """A brand's logo from the archive, as base64 for branding.read_logo(), checked; (logo, None) or (None, code)."""
    logo = brand.get("logo")
    if not logo:
        return None, None
    data = logos.get(logo.get("file"))
    if data is None:
        return None, "branding.logoInvalid"
    text = base64.b64encode(data).decode()
    try:
        branding.read_logo(text)
    except UserError as exc:
        return None, exc.code
    return text, None


def _brand_outcome(brand: dict, target: dict, tenant_list: list[dict], logos: dict) -> tuple[str, str | None]:
    prefix = brand["prefix"]
    if prefix == "*" and target["id"] is not None or prefix != "*" and branding.owner(prefix, tenant_list) != target["id"]:
        return "refused", "branding.prefixOutside"
    _, problem = _logo(brand, logos)
    if problem:
        return "refused", problem
    here = store.col("branding").find_one({"_id": prefix})
    if here is None:
        return "added", None
    same = (here.get("name") or "") == (brand.get("name") or "") and \
        (here.get("colour") or "").upper() == (brand.get("colour") or "").upper() and \
        (here.get("accent") or "").upper() == (brand.get("accent") or "").upper() and \
        bool(here.get("logo")) == bool(brand.get("logo"))
    return ("identical", None) if same else ("differs", None)


def _rule_outcome(rule: dict, target: dict, tenant_list: list[dict], own_hosts: set[str]) -> tuple[str, str | None]:
    prefix = rule["prefix"]
    if branding.owner(prefix, tenant_list) != target["id"]:
        return "refused", "forwarding.prefixOutside"
    try:
        forwarding._clean(rule, own_hosts)
    except forwarding.ForwardingError as exc:
        return "refused", exc.code
    here = forwarding._col().find_one({"_id": prefix})
    if here is None:
        return "added", None
    same = all(here.get(f) == rule.get(f) for f in ("target", "mode", "enabled")) and \
        (here.get("note") or "") == (rule.get("note") or "")
    return ("identical", None) if same else ("differs", None)


def recount_from():
    """The first day this installation may still count again from its own request log (requestlog.aggregate()
    replaces the counts of the days it counts): the day after the last one it finished, or the day of its oldest
    request kept, or today. Imported counts are taken only for earlier days."""
    final = requestlog.parse_day(store.get_setting(requestlog.SETTING_FINAL))
    if final:
        return final + timedelta(days=1)
    oldest = [requestlog.local_day(doc[field]) for collection, field in ((requestlog.events(), "t"),
                                                                       (requestlog.counts(), "b"))
              for doc in collection.find({}, {field: 1}).sort(field, 1).limit(1)]
    return min(oldest) if oldest else requestlog.today()


def _count_outcome(doc: dict, target: dict, tenant_list: list[dict], first_open, oldest) -> tuple[str, str | None]:
    if requestlog.owner_of(doc["cp"], tenant_list) != target["id"]:
        return "refused", "dataImport.countOutside"
    day = requestlog.parse_day(doc["day"])
    if day is None or day >= first_open:
        return "refused", "dataImport.countOpenDay"
    if day < oldest:
        return "refused", "dataImport.countTooOld"
    if requestlog.daily().find_one({"_id": f'{doc["day"]}|{doc["ai"]}|{doc["v"]}'}, {"_id": 1}):
        return "identical", None
    return "added", None


def walk(found: dict, target: dict, tenant_list: list[dict], installation: str, own_hosts: set[str]):
    """Each item of the parts other than the records with its outcome: (part, item, label, outcome, code)."""
    for user in found["users.jsonl"]:
        yield ("users", user, user["username"], *_user_outcome(user, target))
    counted = 0 if target["new"] else len(domains.load(target["id"]))
    for doc in found["domains.jsonl"]:
        outcome, code = _domain_outcome(doc, target, installation, counted)
        counted += outcome == "added"
        yield "domains", doc, doc["name"], outcome, code
    for brand in found["brands.jsonl"]:
        yield ("brands", brand, brand["prefix"], *_brand_outcome(brand, target, tenant_list, found["logos"]))
    for rule in found["forwarding.jsonl"]:
        yield ("forwarding", rule, rule["prefix"], *_rule_outcome(rule, target, tenant_list, own_hosts))
    first_open = recount_from()
    oldest = requestlog.today() - timedelta(days=requestlog.stats_days())
    for doc in found["request-counts.jsonl"]:
        yield ("requestCounts", doc, f'{doc["day"]} {doc["ai"]} {doc["v"]}',
               *_count_outcome(doc, target, tenant_list, first_open, oldest))


def preview_parts(found: dict, target: dict, tenant_list: list[dict], installation: str, own_hosts: set[str]) -> dict:
    """The preview of every part but the records, and what the import leaves to do afterwards."""
    parts = {name: Part() for name in ("users", "domains", "brands", "forwarding", "requestCounts")}
    invited = linked = admins = 0
    for part, item, label, outcome, code in walk(found, target, tenant_list, installation, own_hosts):
        parts[part].add(outcome, label, code)
        if part == "users" and outcome == "added":
            if mail.enabled() and item.get("email"):
                invited += 1
            else:
                linked += 1
            admins += target["id"] is None and item.get("role") == "admin"
    organisation = found["organisation.json"]
    out = {name: part.out() for name, part in parts.items()}
    out["after"] = {"invited": invited, "withoutLink": linked, "serverAdmins": admins,
                    "domains": parts["domains"].added, "apiKeys": len(found["api-keys.jsonl"]),
                    "sso": bool(found[SSO_FILE]) and target["new"],
                    "ssoKept": bool(found[SSO_FILE]) and not target["new"],
                    "settings": "applied" if target["new"] else "kept",
                    "organisation": organisation.get("name") or ""}
    return out


# ------------------------------------------------------------------------------------------------ applying
# A new organisation's settings that bear on writing its records come after them: approval, a reason and a signature
# would hold or stop the import's own writes (ADR 0073, 0075)
AFTER_RECORDS = ("approvalRequired", "reasonRequired", "signatureRequired")


def apply_settings(organisation: dict, tenant_id: str, prefixes: list[str], taken: list[str], user: str,
                   names=SETTINGS) -> list[dict]:
    """A new organisation's settings as typed, those named (each through its own module's checks); the ones refused,
    with why."""
    refused = []

    def setting(name, apply):
        if name not in names:
            return
        try:
            apply()
        except SETTING_ERRORS as exc:
            refused.append({"item": name, "code": getattr(exc, "code", None) or type(exc).__name__})

    values = (organisation.get("details") or {}).get("values") or {}
    if values:
        setting("details", lambda: details.save(tenant_id, values, prefixes, user, taken))
    if organisation.get("requestLogDays"):
        setting("requestLogDays", lambda: requestlog.set_tenant_days(tenant_id, organisation["requestLogDays"]))
    if organisation.get("timeZone"):                     # an IANA name this installation may not know (ADR 0087 §6)
        setting("timeZone", lambda: timezones.save(tenant_id, organisation["timeZone"], user))
    if organisation.get("exportLimits"):
        setting("exportLimits", lambda: exportlimits.set_limits(tenant_id, organisation["exportLimits"]))
    if (organisation.get("strictMode") or {}).get("enabled"):
        setting("strictMode", lambda: resolution.set_strict(tenant_id, True, user))
    frequency = (organisation.get("safetyChecks") or {}).get("frequency")
    if frequency:
        setting("safetyChecks", lambda: safetylinks.set_frequency(tenant_id, frequency, user))
    hosts = organisation.get("targetHosts") or {}
    if hosts.get("hosts"):
        setting("targetHosts", lambda: targets.set_hosts(tenant_id, hosts["hosts"], user, hosts.get("scope") or "all"))
    for name, module in (("secondFactorRequired", secondfactor), ("approvalRequired", approvals),
                         ("reasonRequired", reasons), ("signatureRequired", signatures)):
        if (organisation.get(name) or {}).get("required"):
            setting(name, lambda m=module: m.set_required(tenant_id, True, user))
    return refused


def create_user(user: dict, tenant_id: str | None, invite: bool) -> str:
    """One user of the archive made here without a password: "invited" (an address and mail on: the caller sends the
    invitation) or "withoutLink" (a password nobody knows, to be reset by an administrator)."""
    if invite:
        users.create(user["username"], None, user["role"], user.get("prefixes") or [], tenant=tenant_id,
                     email=user.get("email"), language=user.get("language"))
    else:
        users.create(user["username"], secrets.token_urlsafe(32), user["role"], user.get("prefixes") or [],
                     must_change=True, tenant=tenant_id, email=user.get("email"), language=user.get("language"))
    if user.get("notify"):
        users.set_preferences(user["username"], notify=user["notify"])
    if user.get("disabled"):
        users.update(user["username"], disabled=True)
    return "invited" if invite else "withoutLink"


def apply_item(part: str, item: dict, tenant_id: str | None, user: str, installation: str, own_hosts: set[str],
               logos: dict, token: str) -> None:
    """Adds one item of a part other than the records (its preview said "added")."""
    if part == "domains":
        domains.create(item["name"], item.get("mode"), item.get("stem") or "", tenant_id, user, installation)
    elif part == "brands":
        logo, _ = _logo(item, logos)
        data = {"name": item.get("name") or "", "verified": item.get("verified", True) is not False,
                **{f: item[f] for f in ("colour", "accent") if item.get(f)}, **({"logo": logo} if logo else {})}
        branding.save(item["prefix"], data, tenant_id, True, user)
    elif part == "forwarding":
        forwarding.save_rule(item["prefix"], item, user, own_hosts, True)
    elif part == "requestCounts":
        day = requestlog.parse_day(item["day"])
        expires = requestlog.utc_naive(datetime.combine(day + timedelta(days=1), datetime.min.time(), timezone.utc)) \
            + timedelta(days=requestlog.stats_days())
        requestlog.daily().insert_one({**item, "_id": f'{item["day"]}|{item["ai"]}|{item["v"]}', "run": f"import:{token}",
                                       "expiresAt": expires})


def apply_sso(config: dict | None, tenant_id: str, user: str) -> str | None:
    """A new organisation's single sign-on, switched off and without its secret (entered again here): None, or the
    code of a refusal."""
    if not config:
        return None
    try:
        sso.save(sso.scope_id(tenant_id), {"issuer": config.get("issuer") or "", "clientId": config.get("clientId") or "",
                                           "domains": config.get("domains") or [], "enabled": False,
                                           "passwordOff": False,
                                           "emailVerifiedOptional": bool(config.get("emailVerifiedOptional"))}, user)
    except (UserError, ValueError) as exc:
        return getattr(exc, "code", None) or "sso.invalid"
    return None


# ------------------------------------------------------------------------------------------------ the journal
def _imported():
    return store.col(IMPORTED)


def chain_name(origin: str, event: dict) -> str:
    return f'imported:{origin}/{event.get("chain") or journal.chain_of(event)}'


def journal_check(events: list[dict]) -> dict:
    """The archive's journal as the preview shows it: how many events and chains, and whether every hash and link
    holds (datatransfer.check_chain())."""
    problem = datatransfer.check_chain(events)
    return {"events": len(events), "chains": len({e.get("chain") for e in events if e.get("chain")}),
            "ok": problem is None, **({"problem": problem} if problem else {})}


def keep_journal(events: list[dict], token: str, into: str | None, origin: str) -> int:
    """Keeps the archive's events apart, read only (§5.5), each as the archive sealed it; returns how many."""
    days = journal.retention_days()
    now = store.now()
    batch, count = [], 0
    for n, event in enumerate(events):
        at = store.parse_iso(event.get("at")) or now
        doc = {"_id": f"{token}:{n:07d}", "import": token, "into": into, "origin": origin, "importedAt": now,
               "chain": chain_name(origin, event), "at": at, "event": event}
        expiry = journal.expires_at(at, event.get("category") or journal.category(event.get("action", "")), days)
        if expiry is not None:
            if expiry <= now:
                continue                               # older than this installation keeps its category
            doc["expiresAt"] = expiry
        batch.append(doc)
        if len(batch) >= 1000:
            count, batch = count + _insert(batch), []
    return count + (_insert(batch) if batch else 0)


def _insert(batch: list[dict]) -> int:
    """Inserts imported events; those already kept (an import continued after its worker stopped) are left as they
    are, since nothing here may change one."""
    try:
        _imported().insert_many(batch, ordered=False)
    except BulkWriteError as exc:
        if any(err.get("code") != 11000 for err in exc.details.get("writeErrors", [])):
            raise
    return len(batch)


def imports_of(into: str | None) -> list[dict]:
    """The imports whose journal a trail holds (an organisation's, or the operator's with None), newest first:
    {"id", "origin", "at", "events"}."""
    found: dict = {}
    for doc in _imported().find({"into": into}, {"import": 1, "origin": 1, "importedAt": 1}):
        entry = found.setdefault(doc["import"], {"id": doc["import"], "origin": doc.get("origin"), "events": 0,
                                                 "at": store.iso(doc.get("importedAt"))})
        entry["events"] += 1
    return sorted(found.values(), key=lambda e: e["at"] or "", reverse=True)


def imported_events(into: str | None, token: str, user=None, since=None, until=None, text=None, allowed=None,
                    limit: int = 500) -> list[dict]:
    """The events of one import's journal kept in a trail, newest first, as journal.search() gives the live ones
    (without record contents), each with its origin."""
    query: dict = {"into": into, "import": token}
    if user:
        query["event.user"] = user
    bounds = {}
    start = store.parse_iso(f"{since}T00:00:00") if since else None
    end = store.parse_iso(f"{until}T00:00:00") if until else None
    if start:
        bounds["$gte"] = start
    if end:
        bounds["$lt"] = end + timedelta(days=1)
    if bounds:
        query["at"] = bounds
    needle = (text or "").lower()
    out = []
    for doc in _imported().find(query, {"event.doc": 0}).sort([("at", -1), ("_id", -1)]):
        event = doc["event"]
        if needle and needle not in " ".join(str(event.get(k, "")) for k in ("anchor", "qpath", "action", "detail",
                                                                            "reason")).lower():
            continue
        if allowed and event.get("anchor") and not allowed(event["anchor"]):
            continue
        out.append({**{k: event[k] for k in journal.OUTPUT_FIELDS if k in event and k != "doc"},
                    "origin": doc.get("origin"), "imported": True})
        if len(out) >= limit:
            break
    return out


def verify_imported(into: str | None) -> list[dict]:
    """Every imported chain of a trail checked from its own hashes: {"chain", "events", "first", "last", "head", "ok",
    "problem"?, "imported": true, "origin"}."""
    results = []
    for token in sorted(_imported().distinct("import", {"into": into})):
        names = sorted(_imported().distinct("chain", {"into": into, "import": token}))
        for name in names:
            docs = list(_imported().find({"into": into, "import": token, "chain": name}).sort("event.seq", 1))
            events = [doc["event"] for doc in docs]
            sealed = [e for e in events if e.get("seq") is not None]
            problem = datatransfer.check_chain(events)
            last = sealed[-1] if sealed else None
            results.append({"chain": name, "events": len(events), "first": sealed[0]["seq"] if sealed else None,
                            "last": last["seq"] if last else None,
                            "head": journal.receipt_text(name, last["seq"], last["hash"]) if last else None,
                            "ok": problem is None, **({"problem": problem} if problem else {}), "imported": True,
                            "import": token, "origin": docs[0].get("origin") if docs else None})
    return results
