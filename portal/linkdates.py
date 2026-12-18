"""
Validity dates on links in the portal (Documentation/adr/0077-link-validity-dates.md, second delivery).

A link's validFrom and validUntil are instants in UTC, stored by the data entry API in one form, YYYY-MM-DDTHH:MM:SSZ,
so that the texts compare in the order of time; a link is current when validFrom <= now < validUntil, a side absent
left open (the resolver's rule, web_server/src/web_logic.py link_state()).

The editor, the import and the tenant API give a date in any of these forms (parse()):

- an instant with its offset, RFC 3339: 2027-04-01T00:00:00-03:00, 2027-04-01T03:00Z (the tenant API, an export);
- a date and a time without an offset, in the time zone of the organisation the request reaches (zone():
  timezones.current(), ADR 0087; the installation's, PORTAL_TIME_ZONE, for the operator and an organisation without
  its own): 2027-04-01T00:00, 2027-04-01 00:00 (the editor, a spreadsheet);
- a date alone, in that time zone: the start of that day for validFrom, the end of that day (the next day's midnight)
  for validUntil, so that "until 31 March" answers through 31 March (ADR 0077 section 2.4).

local() gives an instant back in the same terms (a date alone for a midnight, the end of the previous day for an
end), so that a record read, edited and saved, or exported and imported, keeps its dates.
"""
import re
from datetime import datetime, timedelta, timezone

from gs1 import ValidationError
import timezones

FIELDS = ("validFrom", "validUntil")
STORED = "%Y-%m-%dT%H:%M:%SZ"
ENDED, SCHEDULED = "ended", "scheduled"
WARNING_DAYS = 14                       # a link ending within this many days is "ending soon" (ADR 0077 section 7)
_STORED = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_LOCAL = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?")
_OFFSET = re.compile(r"(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?([Zz]|[+-]\d{2}:\d{2})")


def zone():
    """The zone dates are read and written in: the organisation's of this request (ADR 0087)."""
    return timezones.current()


def stored(moment: datetime) -> str:
    """An aware datetime in the stored form."""
    return moment.astimezone(timezone.utc).strftime(STORED)


def now_instant() -> str:
    """Now, in the stored form."""
    return stored(datetime.now(timezone.utc))


def parse(text, end: bool) -> str | None:
    """A date as given (see the module's text) in the stored form; None for none (empty, null). ValueError when it
    cannot be read."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise ValueError("not a text")
    text = text.strip()
    if not text:
        return None
    found = _OFFSET.fullmatch(text)
    if found:
        year, month, day, hour, minute, second, offset = found.groups()
        tz = timezone.utc if offset in ("Z", "z") else timezone(
            (1 if offset[0] == "+" else -1) * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6])))
        return stored(datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0), tzinfo=tz))
    found = _LOCAL.fullmatch(text)
    if found:
        year, month, day, hour, minute, second = found.groups()
        return stored(datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0),
                               tzinfo=zone()))
    found = _DATE.fullmatch(text)
    if found:
        day = datetime(*(int(part) for part in found.groups()), tzinfo=zone())
        if end:
            # the next day's midnight in the time zone: arithmetic on the wall clock (an aware datetime with a ZoneInfo),
            # not 24 hours later, which a change of summer time would move
            day = day + timedelta(days=1)
        return stored(day)
    raise ValueError("not a date")


def local(instant: str | None, end: bool) -> str:
    """A stored instant in the installation's time zone, as parse() reads it back: "YYYY-MM-DD" for a midnight (an end
    at midnight as the day before, whose end it is), else "YYYY-MM-DD HH:MM" ("" for none)."""
    if not instant:
        return ""
    moment = datetime.strptime(instant, STORED).replace(tzinfo=timezone.utc).astimezone(zone())
    if moment.hour == moment.minute == moment.second == 0:
        if end:
            moment = moment - timedelta(days=1)
        return moment.strftime("%Y-%m-%d")
    return moment.strftime("%Y-%m-%d %H:%M") + (moment.strftime(":%S") if moment.second else "")


def read(row: dict, position: int) -> dict:
    """The dates of a link as sent ({"validFrom", "validUntil"} of the editor, the import or the tenant API) in the
    stored form, only those given: link.validFromInvalid / link.validUntilInvalid {position} when one cannot be read,
    link.validityOrder {position} when the start is not before the end."""
    out = {}
    for field in FIELDS:
        try:
            value = parse(row.get(field), end=field == "validUntil")
        except (ValueError, OverflowError):
            raise ValidationError(f"link.{field}Invalid", position=position)
        if value:
            out[field] = value
    if len(out) == 2 and out["validFrom"] >= out["validUntil"]:
        raise ValidationError("link.validityOrder", position=position)
    return out


def state(link: dict, now: str | None = None) -> str | None:
    """None for a current link, else ENDED or SCHEDULED (the resolver's link_state())."""
    now = now or now_instant()
    if link.get("validUntil") and now >= link["validUntil"]:
        return ENDED
    if link.get("validFrom") and now < link["validFrom"]:
        return SCHEDULED
    return None


def _identity(link: dict) -> tuple:
    return (link.get("linktype"), tuple(sorted(link.get("hreflang") or [])), tuple(sorted(link.get("context") or [])))


def _overlap(a: dict, b: dict) -> bool:
    return ((not a.get("validFrom") or not b.get("validUntil") or a["validFrom"] < b["validUntil"])
            and (not b.get("validFrom") or not a.get("validUntil") or b["validFrom"] < a["validUntil"]))


def check_overlap(links: list[dict]) -> None:
    """link.validityOverlap {first, second} (positions from 1) for two links of the same type, languages and context
    whose periods overlap — the data entry API's rule, said first in the portal's words (ADR 0077 section 4.2). Two
    undated ones are the duplicate check's (link.duplicate)."""
    for i, first in enumerate(links):
        for j in range(i + 1, len(links)):
            second = links[j]
            if _identity(first) == _identity(second) and _overlap(first, second) \
                    and any(link.get(f) for link in (first, second) for f in FIELDS):
                raise ValidationError("link.validityOverlap", first=i + 1, second=j + 1)


def coverage_gap(links: list[dict], linktype: str, now: str | None = None) -> str | None:
    """The first instant from now on at which no link of linktype is current (None: always one, from now on) — the
    rule of the key's own record (ADR 0077 section 5)."""
    at = now or now_instant()
    periods = sorted(((l.get("validFrom") or ""), (l.get("validUntil") or None)) for l in links
                     if l.get("linktype") == linktype)
    while True:
        # the period current at `at` that runs the longest; none → `at` is uncovered
        ends = [until for start, until in periods if start <= at and (until is None or until > at)]
        if not ends:
            return at
        if None in ends:
            return None
        at = max(ends)


def warnings(rows: list[dict], safety_types, now: str | None = None) -> list[dict]:
    """The date warnings of a record about to be saved (rows as the editor or the tenant API send them, dates as they
    give them; unreadable dates are left to the save's refusal): "warning.linkEnded" {position, at} for a link that has
    ended already, "warning.safetyEnds" {position, type, at} for a safety-critical link with an end still ahead
    (ADR 0077 section 6.1)."""
    now = now or now_instant()
    found = []
    for position, row in enumerate(rows or [], start=1):
        if not isinstance(row, dict):
            continue
        try:
            until = parse(row.get("validUntil"), end=True)
        except (ValueError, OverflowError):
            continue
        if not until:
            continue
        linktype = row.get("linkType") or row.get("linktype")
        if now >= until:
            found.append({"code": "warning.linkEnded", "params": {"position": position, "at": until}})
        elif linktype in safety_types:
            found.append({"code": "warning.safetyEnds", "params": {"position": position, "type": linktype,
                                                                    "at": until}})
    return found


def summary(pairs, now: str | None = None, days: int = WARNING_DAYS) -> dict | None:
    """A record's dated links as the records list and the overview count them (ADR 0077 section 7), from the data entry
    API's summary ("dates": [[validFrom, validUntil], ...]): {"ending": links ending within `days` days, "nextEnd": the
    first of those ends, "ended": links ended, "endedRecent": ended within the last `days` days, "scheduled": links not
    started}; None for a record without dated links."""
    if not pairs:
        return None
    now = now or now_instant()
    moment = datetime.strptime(now, STORED).replace(tzinfo=timezone.utc)
    ahead, behind = stored(moment + timedelta(days=days)), stored(moment - timedelta(days=days))
    ends = [until for _, until in pairs if until and now <= until < ahead]
    ended = [until for _, until in pairs if until and until <= now]
    return {"ending": len(ends), "nextEnd": min(ends) if ends else None, "ended": len(ended),
            "endedRecent": sum(1 for until in ended if until > behind),
            "scheduled": sum(1 for start, until in pairs if start and now < start)}

