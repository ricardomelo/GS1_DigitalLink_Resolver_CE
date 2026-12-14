"""
The map of a record's answers (Documentation/adr/0082-answer-map.md): for a key's records as the data entry API gives
them, what the resolver answers to each kind of request — the levels a request passes, the one that answers, the
answer (307 and the link, 300, the linkset, a recall's notice, 404 with its reason, withheld by the strict mode) — and
the links no request of the map reaches.

The resolver's rules (web_server/src/web_logic.py read_document() and its helpers; Documentation/resolution-flow.md
sections 8 and 9) are mirrored here on the records as stored: a record's links become the linkset item the data entry
API stores (with the derived gs1:defaultLink), links outside their validity dates are set aside at one instant, a level
switched off keeps its safety-critical links, the levels are ordered most specific first, a recall in effect answers a
plain scan and the recall status, the default link and a link type's links are chosen by language, the strict mode
withholds a less specific level's safety-critical link. dev-tests/portal/test_answer_map.py compares every answer with
the resolver's own code.

  answer(entries, default, pairs, linktype, language, linkset, strict, now) -> one request's answer
  build(anchor, entries, default, pairs, strict, now) -> the map: levels, lines, unreached links
"""
from urllib.parse import quote

import gs1
import linkdates
from resolution import SAFETY_CRITICAL

VOC = "https://gs1.org/voc/"
DEFAULT, MULTI = VOC + "defaultLink", VOC + "defaultLinkMulti"
UNITS = ("21", "235")                       # a single unit: its record outranks a batch's (Resolver 2.5.9, rule 4)
STRICT_QUALIFIERS = ("10", "21", "235")
ENDED, SCHEDULED, OFF = "ended", "scheduled", "off"
RANK = {SCHEDULED: 1, ENDED: 2, OFF: 3}
# the value of a batch or serial number that has no record: "…" is outside the 82-character set, so it never equals a
# stored value (a template's variable still takes it, as the resolver does)
NONE_VALUE = "…"
MAX_LINES = 20
MAX_LANGUAGES = 3
# the columns of the map, most specific first, by the qualifiers a level names
TIERS = ("serial", "batch", "variant", "key")


# ------------------------------------------------------------------------------------------------ the levels
def short(linktype: str | None) -> str | None:
    """The bare term of a link type (gs1:pip, pip, the vocabulary's address)."""
    if not linktype:
        return None
    value = str(linktype).strip()
    for prefix in ("gs1:", "https://gs1.org/voc/", "https://ref.gs1.org/voc/", "http://gs1.org/voc/"):
        if value.lower().startswith(prefix):
            return value[len(prefix):]
    return value


def safety_term(linktype: str | None) -> str | None:
    wanted = (short(linktype) or "").lower()
    return next((term for term in SAFETY_CRITICAL if term.lower() == wanted), None) if wanted else None


def _find(item: dict, term: str) -> str | None:
    wanted = (VOC + term).lower()
    return next((key for key in item if key.lower() == wanted), None)


def stored_item(entry: dict, default: str | None) -> dict:
    """A v3 record's links as the linkset item the data entry API stores: a list per link type, gs1:defaultLink the
    first link of the default type ({href, title}) unless the record has links of that type itself (then the list),
    gs1:defaultLinkMulti the default type's link with several languages."""
    item = {}
    for link in entry.get("links") or []:
        term = short(link.get("linktype"))
        if not term:
            continue
        stored = {"href": link.get("href"), "title": link.get("title"), "type": link.get("type"),
                  "hreflang": link.get("hreflang")}
        for field in ("context", "validFrom", "validUntil"):
            if link.get(field):
                stored[field] = link[field]
        item.setdefault(VOC + term, []).append(stored)
        if link.get("linktype") == default:
            if isinstance(stored["hreflang"], list) and len(stored["hreflang"]) > 1:
                item[MULTI] = stored
            if "_default" not in item:
                item["_default"] = {"href": stored["href"], "title": stored["title"]}
    derived = item.pop("_default", None)
    if derived is not None and not isinstance(item.get(DEFAULT), list):
        item[DEFAULT] = derived
    return item


def state(link, now: str) -> str | None:
    """None for a current link, else ENDED or SCHEDULED (ADR 0077; web_logic.link_state())."""
    if not isinstance(link, dict):
        return None
    until, start = link.get("validUntil"), link.get("validFrom")
    if isinstance(until, str) and until and now >= until:
        return ENDED
    if isinstance(start, str) and start and now < start:
        return SCHEDULED
    return None


def _worse(first, second):
    return first if RANK.get(first, 0) >= RANK.get(second, 0) else second


def current(item: dict, default: str | None, now: str) -> tuple[dict, dict]:
    """The item with its links outside their dates set aside, and the types set aside whole (web_logic.current_item())."""
    out, aside = {}, {}
    for key, value in item.items():
        links = value if isinstance(value, list) else [value]
        states = [state(link, now) for link in links]
        kept = [link for link, s in zip(links, states) if s is None]
        if len(kept) == len(links):
            out[key] = value
        elif kept:
            out[key] = kept if isinstance(value, list) else kept[0]
        else:
            worst = None
            for s in states:
                worst = _worse(worst, s)
            aside[key.lower()] = worst
    term = short(default)
    type_key = _find(item, term) if term else None
    default_key = _find(out, "defaultLink")
    if type_key and default_key and isinstance(out[default_key], dict) and type_key.lower() != default_key.lower():
        found = out.get(type_key)
        found = found if isinstance(found, list) else [found] if isinstance(found, dict) else []
        found = [link for link in found if isinstance(link, dict)]
        if not any(link.get("href") == out[default_key].get("href") for link in found):
            if found:
                out[default_key] = {"href": found[0].get("href"), "title": found[0].get("title")}
            else:
                del out[default_key]
    return out, aside


def switched_off(item: dict, default: str | None) -> tuple[dict, dict]:
    """A level switched off: its safety-critical links kept, every other set aside (web_logic.switched_off_item())."""
    default_safe = safety_term(default) is not None
    out, aside = {}, {}
    for key, value in item.items():
        term = key.rsplit("/", 1)[-1]
        if term.lower() in ("defaultlink", "defaultlinkmulti"):
            if default_safe:
                out[key] = value
        elif safety_term(term):
            out[key] = value
        else:
            aside[key.lower()] = OFF
    return out, aside


def with_multi(item: dict, default: str | None) -> dict:
    """gs1:defaultLinkMulti when the default type has several links (web_logic.with_default_multi())."""
    term = short(default)
    key = _find(item, term) if term else None
    links = item.get(key) if key else None
    multi = _find(item, "defaultLinkMulti")
    if isinstance(links, list) and len(links) > 1:
        item = {k: v for k, v in item.items() if k != multi}
        item[MULTI] = [dict(link) for link in links]
    elif multi and isinstance(item[multi], dict):
        item = dict(item)
        item[multi] = [item[multi]]
    return item


# ------------------------------------------------------------------------------------------------ choosing
def _language_match(links: list, ranges: list) -> list | None:
    def tags(link):
        return [str(t).lower() for t in (link.get("hreflang") or []) if t]
    for wanted in ranges:
        if wanted == "*":
            return list(links)
        candidate = wanted
        while candidate:
            hit = [link for link in links if candidate in tags(link)]
            if hit:
                return hit
            candidate = candidate.rpartition("-")[0]
        hit = [link for link in links if any(tag.startswith(wanted + "-") for tag in tags(link))]
        if hit:
            return hit
    return None


def choose(links: list, ranges: list) -> tuple[list, bool]:
    """The best match among links of one type by language (web_logic.choose_links(), no media type, no context)."""
    pool, decided = list(links), False
    by_language = _language_match(pool, ranges)
    if by_language:
        pool, decided = by_language, True
    else:
        neutral = [link for link in pool if not link.get("hreflang") or "und" in link.get("hreflang")]
        if neutral:
            pool = neutral
    return pool, decided


def unserved(links: list, ranges: list) -> list[str]:
    ranges = [r for r in ranges if r != "und"]
    declared = lambda link: [t for t in (link.get("hreflang") or []) if t and str(t).lower() != "und"]  # noqa: E731
    if links and ranges and "*" not in ranges and all(declared(link) for link in links) \
            and _language_match(links, ranges) is None:
        return ["language"]
    return []


def _described(item: dict, default: str | None, link: dict) -> dict:
    if link.get("hreflang") or link.get("context"):
        return link
    for key in (_find(item, short(default) or ""), _find(item, "defaultLinkMulti")):
        found = item.get(key) if key else None
        for candidate in (found if isinstance(found, list) else [found] if isinstance(found, dict) else []):
            if isinstance(candidate, dict) and candidate.get("href") == link.get("href"):
                return candidate
    return link


def level_answer(linktype: str | None, default: str | None, item: dict, ranges: list) -> dict:
    """One level's answer to a link type, or to none (the default): 307, 300 or 404 (web_logic._answer_link_type())."""
    item = with_multi(item, default)
    if linktype is None:
        default_key = _find(item, "defaultLink")
        default_link = item.get(default_key) if default_key else None
        if isinstance(default_link, list):
            default_link = default_link[0] if default_link else None
        multi_key = _find(item, "defaultLinkMulti")
        if multi_key:
            pool, decided = choose(item[multi_key], ranges)
            if decided and pool:
                hrefs = [link.get("href") for link in pool]
                chosen = default_link if default_link and default_link.get("href") in hrefs else pool[0]
                return {"status": 307, "link": _described(item, default, chosen),
                        "fallback": unserved([_described(item, default, chosen)], ranges)}
        if not default_link:
            return {"status": 404}
        described = _described(item, default, default_link)
        return {"status": 307, "link": described, "fallback": unserved([described], ranges)}
    key = _find(item, short(linktype))
    if key is None:
        return {"status": 404}
    links = item[key] if isinstance(item[key], list) else [item[key]]
    pool, _ = choose([link for link in links if isinstance(link, dict)], ranges)
    if not pool:
        return {"status": 404}
    if len(pool) == 1:
        return {"status": 307, "link": pool[0], "fallback": unserved(pool, ranges)}
    return {"status": 300, "links": pool, "fallback": unserved(pool, ranges)}


# ------------------------------------------------------------------------------------------------ one request
def _qualifiers(entry: dict) -> list[tuple[str, str]]:
    return gs1.pairs_from(entry.get("qualifiers"))


def applies(request: list, record: list) -> bool:
    """A record applies when each of its qualifiers is in the request with the same value (a template's variable,
    {…}, any value): web_logic._entry_applies()."""
    asked = dict(request)
    for ai, value in record:
        if ai not in asked:
            return False
        if not (str(value).startswith("{") and str(value).endswith("}")) and value != asked[ai]:
            return False
    return True


def templates(request: list, record: list) -> list[tuple[str, str]]:
    """The record's template variables ({0}, {lotnumber}) and the request's values for them."""
    asked = dict(request)
    return [(value, asked[ai]) for ai, value in record
            if str(value).startswith("{") and str(value).endswith("}") and ai in asked]


def substituted(node, replacements: list, key: str | None = None):
    """A record's links with its template variables replaced by the request's values: percent-encoded in an address,
    as written elsewhere (web_logic._substituted())."""
    if isinstance(node, dict):
        return {k: substituted(v, replacements, k) for k, v in node.items()}
    if isinstance(node, list):
        return [substituted(v, replacements, key) for v in node]
    if isinstance(node, str):
        for template, value in replacements:
            if template in node:
                node = node.replace(template, quote(value, safe="") if key == "href" else value)
    return node


def match(request: list, record: list) -> str:
    asked, named = {ai for ai, _ in request}, {ai for ai, _ in record}
    return "exact" if asked <= named or asked & named & set(UNITS) else "walk-up"


def tier(pairs) -> str:
    named = {ai for ai, _ in pairs}
    if named & set(UNITS):
        return "serial"
    if "10" in named:
        return "batch"
    if "22" in named:
        return "variant"
    return "key"


def _recall_since(entry: dict, now: str) -> str | None:
    recall = entry.get("recall")
    since = recall.get("since") if isinstance(recall, dict) else None
    return since if isinstance(since, str) and since and since <= now else None


def levels_for(entries: list, default: str | None, request: list, now: str) -> list[dict]:
    """The records that apply to a request, their links as the resolver holds them at now, most specific first."""
    found = []
    for position, entry in enumerate(entries):
        pairs = _qualifiers(entry)
        if not applies(request, pairs):
            continue
        filled = templates(request, pairs)
        item = substituted(stored_item(entry, default), filled) if filled else stored_item(entry, default)
        item, aside = current(item, default, now)
        if entry.get("switchedOff"):
            item, off = switched_off(item, default)
            aside = {**aside, **off}
        found.append({"entry": entry, "position": position, "pairs": pairs, "item": item, "aside": aside,
                      "specificity": (any(ai in UNITS for ai, _ in pairs), len(pairs))})
    found.sort(key=lambda level: level["specificity"], reverse=True)
    return found


def answer(entries: list, default: str | None, request: list, linktype: str | None = None,
           language: str | None = None, linkset: bool = False, strict: bool = False, now: str | None = None) -> dict:
    """What the resolver answers to one request on a key's records: {status, kind, link, links, level (the qualifiers of
    the level that answered), position (its index in entries), match, fallback, recall, dates, passed: [{position,
    reason}]} (web_logic.read_document(), for an application: no browser's choice page)."""
    now = now or linkdates.now_instant()
    ranges = [language.lower()] if language else ["und"]
    levels = levels_for(entries, default, request, now)
    if not levels:
        return {"status": 404, "kind": "unknown", "passed": []}
    recalled = next((level for level in levels if _recall_since(level["entry"], now)), None)
    if linkset:
        if not any(level["item"] for level in levels):
            return {"status": 404, "kind": "noLink", "passed": []}
        return {"status": 200, "kind": "linkset", "levels": [level["position"] for level in levels],
                "position": levels[0]["position"], "level": levels[0]["pairs"],
                "match": match(request, levels[0]["pairs"]), "passed": []}
    if recalled and (linktype is None or (short(linktype) or "").lower() == "recallstatus"):
        result = level_answer("gs1:recallStatus", default, recalled["item"], ranges)
        if result["status"] in (300, 307):
            passed = [{"position": level["position"], "reason": "recall"} for level in levels
                      if level["specificity"] > recalled["specificity"]]
            return {**result, "kind": "recall" if result["status"] == 307 else "choice",
                    "position": recalled["position"], "level": recalled["pairs"],
                    "match": match(request, recalled["pairs"]), "recall": "batch" if recalled["pairs"] else "product",
                    "passed": passed}
    stops = strict and safety_term(linktype) is not None and any(ai in STRICT_QUALIFIERS for ai, _ in request)
    wanted = (VOC + (short(linktype) or short(default) or "")).lower()
    dates, passed = None, []
    for level in levels:
        result = level_answer(linktype, default, level["item"], ranges)
        if stops and result["status"] in (300, 307) and \
                not ({ai for ai, _ in request} & set(STRICT_QUALIFIERS) & {ai for ai, _ in level["pairs"]}):
            return {"status": 404, "kind": "withheld", "position": level["position"], "level": level["pairs"],
                    "match": "withheld", "dates": dates, "passed": passed}
        if result["status"] == 404:
            reason = level["aside"].get(wanted)
            dates = _worse(dates, reason)
            passed.append({"position": level["position"], "reason": reason or "noLink"})
            continue
        return {**result, "kind": "redirect" if result["status"] == 307 else "choice", "position": level["position"],
                "level": level["pairs"], "match": match(request, level["pairs"]), "dates": dates, "passed": passed}
    return {"status": 404, "kind": "noLink", "dates": dates, "passed": passed}


# ------------------------------------------------------------------------------------------------ the map
def _languages(entries: list, default: str | None, pairs: list) -> list[str]:
    """The languages of the key's own default-type links other than the first, for lines of their own."""
    own = next((e for e in entries if not _qualifiers(e)), None)
    found = []
    for link in (own or {}).get("links") or []:
        if link.get("linktype") != default:
            continue
        for tag in link.get("hreflang") or []:
            if tag and str(tag).lower() != "und" and tag not in found:
                found.append(tag)
    return found[1:1 + MAX_LANGUAGES]


def requests(key_ai: str, entries: list, default: str | None, pairs: list) -> list[dict]:
    """The kinds of request the map draws (ADR 0082 section 3), at most MAX_LINES."""
    pairs = [tuple(p) for p in pairs]
    lines = [{"kind": "key", "qualifiers": []}]
    lines += [{"kind": "language", "qualifiers": [], "language": tag} for tag in _languages(entries, default, pairs)]
    if pairs:
        lines.append({"kind": "record", "qualifiers": pairs})
    takes_batch = gs1.is_valid_qualifier_set(key_ai, [("10", "X")])
    takes_serial = gs1.is_valid_qualifier_set(key_ai, [("21", "X")])
    named = {ai for ai, _ in pairs}
    if takes_batch and "10" not in named and not named & set(UNITS):
        lines.append({"kind": "otherBatch", "qualifiers": [("10", NONE_VALUE)]})
    elif takes_batch and "10" in named and not named & set(UNITS):
        lines.append({"kind": "otherBatch", "qualifiers": [p if p[0] != "10" else ("10", NONE_VALUE) for p in pairs]})
    if takes_serial and not named & set(UNITS):
        base = [p for p in pairs if p[0] in ("22", "10")] if gs1.is_valid_qualifier_set(key_ai, pairs + [("21", "X")]) \
            else []
        lines.append({"kind": "serial", "qualifiers": base + [("21", NONE_VALUE)]})
    chain = [e for e in entries if applies(pairs, _qualifiers(e))]
    types = []
    for entry in sorted(chain, key=lambda e: len(_qualifiers(e)), reverse=True):
        for link in entry.get("links") or []:
            term = short(link.get("linktype"))
            if term and term.lower() not in ("defaultlink", "defaultlinkmulti") and term not in types:
                types.append(term)
    for term in types:
        lines.append({"kind": "type", "qualifiers": pairs, "linkType": "gs1:" + term})
        if safety_term(term) and takes_batch and not named & set(UNITS):
            other = [p if p[0] != "10" else ("10", NONE_VALUE) for p in pairs] if "10" in named \
                else pairs + [("10", NONE_VALUE)]
            lines.append({"kind": "typeOtherBatch", "qualifiers": other, "linkType": "gs1:" + term})
    lines.append({"kind": "linkset", "qualifiers": pairs, "linkset": True})
    return lines[:MAX_LINES - 1] + lines[-1:] if len(lines) > MAX_LINES else lines


def _public(link: dict | None, linktype: str | None) -> dict | None:
    if not link:
        return None
    return {"linkType": linktype, "title": link.get("title") or "", "href": link.get("href"),
            "hreflang": [t for t in (link.get("hreflang") or []) if t]}


def _type_of(entry: dict, link: dict, default: str | None) -> str | None:
    """The link type of an answered link: the record's link with its target (the default link names no type)."""
    for stored in entry.get("links") or []:
        if stored.get("href") == link.get("href") and stored.get("linktype") != gs1.LANDING_TYPE:
            return stored.get("linktype")
    return default


def build(anchor: str, entries: list, default: str | None, pairs: list, strict: bool, now: str | None = None) -> dict:
    """The map of the record pairs of key anchor (ADR 0082 section 5)."""
    now = now or linkdates.now_instant()
    key_ai = gs1.split_anchor(anchor)[0]
    pairs = [tuple(p) for p in pairs]
    lines, reached = [], set()
    for request in requests(key_ai, entries, default, pairs):
        result = answer(entries, default, request["qualifiers"], request.get("linkType"), request.get("language"),
                        request.get("linkset", False), strict, now)
        entry = entries[result["position"]] if result.get("position") is not None else None
        links = [result["link"]] if result.get("link") else result.get("links") or []
        for link in links:
            if entry is not None:
                reached.add((result["position"], link.get("href"), (short(_type_of(entry, link, default)) or "").lower()))
        answered = result.get("level")
        lines.append({
            "request": {"kind": request["kind"], "qualifiers": [list(p) for p in request["qualifiers"]],
                        "linkType": request.get("linkType"), "language": request.get("language"),
                        "tier": tier(request["qualifiers"])},
            "stations": _stations(request["qualifiers"], result, entries),
            "answer": {"status": result["status"], "kind": result["kind"],
                       "link": _public(result.get("link"), _type_of(entry, result["link"], default)
                                       if entry is not None and result.get("link") else None),
                       "count": len(result.get("links") or []) or None,
                       "level": [list(p) for p in answered] if answered is not None else None,
                       "tier": tier(answered) if answered is not None else None,
                       "match": result.get("match"), "fallback": result.get("fallback") or [],
                       "recall": result.get("recall"), "dates": result.get("dates")}})
    shown = {i for i, e in enumerate(entries) if applies(pairs, _qualifiers(e)) or not _qualifiers(e)}
    unreached = []
    for position in sorted(shown, key=lambda i: len(_qualifiers(entries[i])), reverse=True):
        entry = entries[position]
        for link in entry.get("links") or []:
            term = short(link.get("linktype"))
            if not term or link.get("linktype") == gs1.LANDING_TYPE or "{" in str(link.get("href")):
                continue                    # a template's link is filled by each request: not one target
            if (position, link.get("href"), term.lower()) in reached:
                continue
            reason, since = _why(entry, link, now)
            unreached.append({"level": [list(p) for p in _qualifiers(entry)], "tier": tier(_qualifiers(entry)),
                              "link": _public(link, link.get("linktype")), "reason": reason, "since": since})
    used = {line["request"]["tier"] for line in lines} | {"key"}
    records = {}
    for entry in entries:
        records.setdefault(tier(_qualifiers(entry)), []).append(_qualifiers(entry))
    return {"tiers": [{"tier": t, "records": len(records.get(t, [])),
                       "open": [list(p) for p in pairs] if pairs and tier(pairs) == t else None}
                      for t in TIERS if t in used],
            "lines": lines, "unreached": unreached, "strict": strict, "records": len(entries), "now": now,
            "recalls": [{"level": [list(p) for p in _qualifiers(e)], "since": _recall_since(e, now)}
                        for e in entries if _recall_since(e, now)]}


def _why(entry: dict, link: dict, now: str) -> tuple[str, str | None]:
    """Why a link of the map reaches no line: outside its dates, its level switched off, else another link answers."""
    s = state(link, now)
    if s == ENDED:
        return ENDED, link.get("validUntil")
    if s == SCHEDULED:
        return SCHEDULED, link.get("validFrom")
    if entry.get("switchedOff"):                # its safety-critical links still answer: never unreached for it
        return OFF, entry.get("switchedOff")
    return "other", None


def _stations(request: list, result: dict, entries: list) -> list[dict]:
    """The stations of a line, from the request's own level towards the key: each level the request names (and the
    key), passed (with why), answering, or withholding."""
    named = [t for t in TIERS if t == "key" or t in {tier([p]) for p in request}]
    by_tier = {}
    for item in result.get("passed") or []:
        by_tier.setdefault(tier(_qualifiers(entries[item["position"]])), item["reason"])
    stations, answered = [], result.get("level")
    stop = tier(answered) if answered is not None else None
    for t in named:
        if t == stop:
            stations.append({"tier": t, "state": "withheld" if result["kind"] == "withheld" else "answer"})
            break
        stations.append({"tier": t, "state": "pass", "reason": by_tier.get(t, "noRecord")})
    return stations
