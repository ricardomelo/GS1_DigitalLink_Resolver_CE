"""
Links about to end (Documentation/adr/0077-link-validity-dates.md, section 7.3): once a day per scope (each organisation
that is not disabled, and the operator's keys, "*"), the records' links whose validUntil falls within the next
linkdates.WARNING_DAYS days raise the monitor's check "linkdates:<tenant id>" or "linkdates:*" (monitor._update(): the
alert alert-link-dates to the scope's administrators with the links and their ends in the installation's time zone, a
daily reminder while there are any, alert-link-dates-ok when none is left in that window — renewed, replaced or ended).

Its detail: {"count": links, "links": [{"record", "linktype", "href", "until", "safety"}] (the first MAX_LINES)}. A
summary that cannot be read is "unknown": nothing to say either way. The worker's monitoring runs run(read_summary)
with its other tasks (app.MONITORING), read_summary being app.summary_with_links.
"""
import logging
from datetime import datetime, timedelta, timezone

import gs1
import linkdates
import monitor
import requestlog
import timezones
import safetylinks
import store
import tenants

log = logging.getLogger("portal.linkalert")

KIND = "linkdates"
EVERY = timedelta(days=1)               # each scope checked once a day
MAX_LINES = 20                          # links in a message and in the check's detail


def doc_id(tenant_id: str | None) -> str:
    return f"{KIND}:{tenant_id or '*'}"


def due(tenant_id: str | None, now) -> bool:
    """Whether a scope's daily check is due: never checked, or checked a day ago or more."""
    doc = monitor._col().find_one({"_id": doc_id(tenant_id)}) or {}
    return not doc.get("checkedAt") or now - doc["checkedAt"] >= EVERY


def find(lines: list[dict], tenant_list: list[dict], now: datetime) -> dict:
    """The links ending within WARNING_DAYS per scope ({tenant id or "*": [link, …]}, the soonest first), from the data
    entry API's summary with links."""
    start = linkdates.stored(now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now)
    end = linkdates.stored((now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now)
                           + timedelta(days=linkdates.WARNING_DAYS))
    found: dict = {}
    for line in lines:
        anchor = line.get("anchor") or ""
        if not gs1.split_anchor(anchor):
            continue
        record = safetylinks.record_text(anchor, gs1.pairs_from(line.get("qualifiers")))
        for link in line.get("links") or []:
            until = link.get("validUntil") if isinstance(link, dict) else None
            if until and start <= until < end:
                found.setdefault(tenants.owner(anchor, tenant_list) or "*", []).append({
                    "record": record, "linktype": link.get("linktype"), "href": link.get("href"),
                    "hreflang": link.get("hreflang") or [], "until": until,
                    "safety": safetylinks.is_critical(link.get("linktype"))})
    for links in found.values():
        links.sort(key=lambda l: (l["until"], l["record"]))
    return found


def lines(links: list[dict], count: int, zone=None) -> str:
    """The links as the message lists them, ends in the organisation's time zone (zone; the installation's by default,
    ADR 0087); "(+N)" for those left out."""
    out = []
    for link in links[:MAX_LINES]:
        moment = datetime.strptime(link["until"], linkdates.STORED).replace(tzinfo=timezone.utc)
        when = moment.astimezone(zone or requestlog.zone()).strftime("%Y-%m-%d %H:%M")
        out.append(f"{link['record']} {link['linktype']} [{','.join(link['hreflang']) or '-'}] {link['href']} "
                   f"→ {when}{' (!)' if link['safety'] else ''}")
    if count > MAX_LINES:
        out.append(f"(+{count - MAX_LINES})")
    return "\n".join(out)


def check_scope(tenant_id: str | None, found: dict | None, now) -> str | None:
    """Stores one scope's result and sends what it calls for (monitor._update()); the message sent, or None.
    found: find()'s result (None: the summary could not be read)."""
    templates = ("alert-link-dates", "alert-link-dates-ok")
    if found is None:
        return monitor._update(doc_id(tenant_id), "unknown", {"count": 0, "links": []}, now, templates,
                               tenant=tenant_id)
    links = found.get(tenant_id or "*") or []
    detail = {"count": len(links), "links": links[:MAX_LINES]}
    zone = timezones.of_id(tenant_id)                   # the organisation's time zone (ADR 0087 §3.4)
    return monitor._update(doc_id(tenant_id), "alert" if links else "ok", detail, now, templates, tenant=tenant_id,
                           params={"count": len(links), "links": lines(links, len(links), zone),
                                   "zone": str(zone), "days": linkdates.WARNING_DAYS},
                           remind_hours=EVERY.total_seconds() / 3600)


def run(read_summary, now=None) -> dict:
    """The monitor's task: every scope whose daily check is due, checked; {check id: message sent} for those that sent
    one. One replica at a time; nothing when monitoring is off or no scope is due."""
    if not monitor.minutes():
        return {}
    now = now or store.now()
    try:
        with store.lock("link-dates", hold_seconds=600, wait_seconds=0):
            tenant_list = tenants.load()
            scopes = [None] + [t["id"] for t in tenant_list if not t.get("disabled")]
            todo = [s for s in scopes if due(s, now)]
            if not todo:
                return {}
            try:
                found = find(read_summary(), tenant_list, now)
            except Exception as exc:  # noqa: BLE001 — the data entry API unreachable or failing: "unknown"
                log.warning("Links about to end not checked, the records cannot be read: %s", exc)
                found = None
            out = {}
            for scope in todo:
                sent = check_scope(scope, found, now)
                if sent:
                    out[doc_id(scope)] = sent
            return out
    except store.LockTimeout:
        return {}
