"""
Recalls started from the portal (Documentation/adr/0078-records-switched-off-and-recalls.md, sections 4 and 6).

A recall is the record's attribute "recall": {"since": <instant>}, on the key's own record (a product) or on a record
naming a batch (AI 10) and no serial number. Starting one writes, in one save: the notice as a link of
gs1:recallStatus starting at "since", every earlier gs1:recallStatus link of the record that is current then ending at
"since" (ADR 0077: they stay as the record's history), and the attribute; ending one removes the attribute and leaves
the notice. Both are safety-critical changes (ADR 0078 §6.2): app.store_record() holds them for approval and asks for
a reason and a signature as for a changed safety-critical link, from the change lines of changes().
"""
import copy

import gs1
import linkdates

TYPE = "gs1:recallStatus"
BATCH_AI = "10"
ACTIONS = {True: "recall-started", False: "recall-ended"}


def is_notice(link: dict) -> bool:
    """Whether a link is of gs1:recallStatus (in any case, as the resolver reads it)."""
    return str(link.get("linktype") or "").lower() == TYPE.lower()


def covers(pairs) -> str | None:
    """What a recall of a record covers: "product" (the key's own record), "batch" (AI 10 alone), or None for a
    record that cannot be recalled (a serial number, a variant, a date: ADR 0078 §4.1)."""
    pairs = list(pairs or [])
    if not pairs:
        return "product"
    if len(pairs) == 1 and pairs[0][0] == BATCH_AI:
        return "batch"
    return None


def in_effect(entry: dict | None) -> str | None:
    """When the record's recall started (UTC), or None."""
    recall = (entry or {}).get("recall")
    return recall.get("since") if isinstance(recall, dict) and recall.get("since") else None


def has_open_notice(links) -> bool:
    """Whether links hold a gs1:recallStatus link without an end: what a recall needs while it lasts (ADR 0078 §4.2)."""
    return any(is_notice(l) and not l.get("validUntil") for l in links or [] if isinstance(l, dict))


def covered(entries: list[dict], pairs) -> int:
    """How many records a recall of the record of pairs covers: every record of the key for a product, every record
    naming the batch for a batch."""
    pairs = list(pairs or [])
    if not pairs:
        return len(entries)
    lot = pairs[0][1]
    return sum(1 for e in entries if (BATCH_AI, lot) in gs1.pairs_from(e.get("qualifiers")))


def entry_document(anchor: str, entry: dict, default: str | None) -> dict:
    """A record as read from the data entry API, as a document store_record() writes back unchanged."""
    doc = {"anchor": anchor, "itemDescription": entry.get("itemDescription") or "",
           "defaultLinktype": default, "links": copy.deepcopy(entry.get("links") or [])}
    for field in ("qualifiers", "informativeQualifiers"):
        if entry.get(field):
            doc[field] = copy.deepcopy(entry[field])
    return doc


def started(anchor: str, pairs, entries: list[dict], target: dict | None, default: str | None, notice: dict,
            since: str) -> dict:
    """The record's document with the recall started at since: notice ({"href", "title", "hreflang"}, checked by the
    caller) a link of gs1:recallStatus from since, the current ones ending then, the scheduled ones of the notice's
    languages and context dropped (they would overlap it). A batch without a record gets one with the notice only,
    named as the key's own record is, without a link of the default type (ADR 0078 §4.6)."""
    if target is None:
        own = next((e for e in entries if not e.get("qualifiers")), None) or {}
        doc = {"anchor": anchor, "itemDescription": own.get("itemDescription") or anchor, "defaultLinktype": default,
               "links": [], "qualifiers": gs1.qualifier_list(list(pairs))}
    else:
        doc = entry_document(anchor, target, default)
    link = {"linktype": TYPE, "href": notice["href"], "title": notice["title"], "type": gs1.guess_media_type(notice["href"]),
            "hreflang": list(notice["hreflang"]), "validFrom": since}
    identity = linkdates._identity(link)
    links = []
    for old in doc["links"]:
        if is_notice(old):
            state = linkdates.state(old, since)
            if state == linkdates.SCHEDULED and linkdates._identity(old) == identity:
                continue
            if state is None:
                old = {**old, "validUntil": since}
        links.append(old)
    doc["links"] = links + [link]
    doc["recall"] = {"since": since}
    return doc


def ended(anchor: str, target: dict, default: str | None) -> dict:
    """The record's document with its recall ended: the attribute removed (null), its links unchanged."""
    return {**entry_document(anchor, target, default), "recall": None}


def changes(target: dict | None, doc: dict | None, pairs) -> list[dict]:
    """The change line of a recall started or ended by a save (doc naming "recall"), as safetylinks.changes() gives the
    others: [{"change": "recall-started" | "recall-ended", "linktype", "hreflang", "context", "before", "after",
    "covers"}]; [] for a save that does not name it."""
    if not isinstance(doc, dict) or "recall" not in doc:
        return []
    before, after = bool(in_effect(target)), bool(doc.get("recall"))
    if before == after:
        return []
    notice = next((l.get("href") for l in reversed(doc.get("links") or []) if is_notice(l) and not l.get("validUntil")),
                  None)
    return [{"change": ACTIONS[after], "linktype": TYPE, "hreflang": [], "context": [], "before": None,
             "after": notice, "covers": covers(pairs) or "product"}]


def line(change: dict) -> str:
    """A recall's change as the messages show it: "! recall-started (batch) https://…"."""
    return f"! {change['change']} ({change.get('covers') or 'product'}) {change.get('after') or ''}".rstrip()
