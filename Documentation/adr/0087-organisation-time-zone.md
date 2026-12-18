# ADR 0087 — A time zone per organisation

| | |
|---|---|
| Status | **Delivered** (18 December 2026): decided, and the one delivery of §8 made on the same day (`6b80910`) |
| Backlog item | 11.4, *A time zone per organisation* (from [ADR 0079](0079-organisation-details.md); a residual of [ADR 0077](0077-link-validity-dates.md) §11) |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question); mock-ups 71 and 72 (Drive folder *Mock-ups 11.4 time zone per organisation (session 99)*, with the script that drew them on the real portal) taken as approved: (1) **an organisation's administrators choose its time zone** on its page, tab *Details*, from the IANA list, or keep the installation's (`PORTAL_TIME_ZONE`); (2) the zone is the one of **the records a request reaches**: the editor, the spreadsheets, the tenant API's dates without an offset, the daily messages about links that end and the deletion's day use it; (3) **the request log, *Requests* and the overview keep the installation's zone**, named beside them, because their days are counted once for the whole installation; (4) a change of zone **changes no stored instant**; (5) the zone travels in the organisation's archive (ADR 0085). Not taken: §7 |
| Related | [ADR 0002](0002-tenants.md) (organisations), [ADR 0006](0006-resolver-request-log.md) (the request log's days), [ADR 0077](0077-link-validity-dates.md) (validity dates), [ADR 0079](0079-organisation-details.md) (the organisation's details), [ADR 0085](0085-data-export-and-import.md) (the archives), [ADR 0086](0086-account-and-organisation-deletion.md) (the deletion's day) |

## 1. Context

Link validity dates (ADR 0077) are kept as instants in UTC and read and entered in the installation's time zone,
`PORTAL_TIME_ZONE`, named beside every date. An installation serves organisations in several countries: one in Lisbon
reads and types its dates in São Paulo's time, and a link meant to end at midnight in Lisbon ends at 03:00 there
unless someone does the arithmetic. ADR 0077 §11 left this as a residual; ADR 0079 made the organisation's details a
place to keep it.

Two things are not simple. The request log counts requests per day when it aggregates them (ADR 0006): its days are the
installation's, for every organisation at once. And a server administrator moves between organisations: which zone
should their screens show?

## 2. Who chooses, and where

1. **An organisation's administrators**, on the organisation's page, tab *Details* (ADR 0079), in a new group *Time
   zone* (mock-up 71): a list of the IANA time zones (`zoneinfo.available_timezones()`), each with its current offset,
   first **The installation's — <zone>**, the default. A server administrator may set it for any organisation outside
   support access (support access is read-only, as for every setting). The operator's codes keep `PORTAL_TIME_ZONE`:
   the operator's page shows it, read only, with where to change it.
2. **Stored** on the tenant: `timeZone` (an IANA name; absent for the installation's), `timeZoneUpdated`,
   `timeZoneBy`. Saving journals `time-zone` (category `admin`) with the zone before and after. An unknown name is
   refused (422 `timeZone.unknown`).
3. **The Organisations list** shows each organisation's zone under its name when it is not the installation's, so a
   server administrator sees across organisations which ones differ.

## 3. Where it applies

The zone of a request is the zone of the organisation whose records it reaches (`g.tenant`: the person's
organisation, or the organisation in support access), else the installation's. In it:

1. **The editor** shows and takes the validity dates, naming the zone beside them, and that it is the organisation's
   (mock-up 72: *Time of Europe/Lisbon, the organisation Acme's*); the record list's states and the warnings count the
   days in it (`CONFIG.timeZone`).
2. **The spreadsheets**: an import reads a date without an offset in it; an export writes dates in it, so that a file
   exported and imported again keeps its dates (ADR 0077 §6).
3. **The tenant API**: a date without an offset is read in the zone of the key's organisation; answers keep the stored
   instants in UTC, as now.
4. **The daily check of links about to end** (ADR 0077 §7.3): an organisation's message gives the ends in its zone and
   names it.
5. **The deletion's day** (ADR 0086) of an account of the organisation, shown on its pages and in its messages.

## 4. What stays the installation's

1. **The request log's days**, *Requests* and *Overview*: the aggregation counts each day once for the whole
   installation (ADR 0006 §3); counting them per organisation would mean aggregating each organisation apart, for a
   difference of a few hours at the edges of a day. The pages keep naming the installation's zone (they already do),
   so a person in another zone knows which days they read.
2. **The operator's codes**, and a server administrator's screens outside support access.
3. **Instants already in UTC** stay so: the journal, the API's answers, the messages' times marked *(UTC)*.

## 5. Changing the zone

No stored instant changes. A link that ended at midnight in the old zone shows, after the change, at the hour that
instant has in the new one (00:00 in São Paulo is 03:00 in Lisbon). The field's note says so; the journal keeps the
change. An organisation that changes zone and wants its whole-day ends at its own midnight edits them (or exports,
changes the zone, and imports again: the spreadsheet's dates without an offset are then read in the new zone).

## 6. The archives

The organisation's archive (ADR 0085) carries `timeZone` in `organisation.json` (`null` for the installation's); an
import into a new organisation sets it when this installation knows the name, and otherwise lists it among the settings
refused (`timeZone.unknown`), the organisation keeping the installation's. A name stored that the installation no longer
knows counts as the installation's.

## 7. Not taken

- **A time zone per person**: people of one organisation agree on the dates of its links; two people of the same
  organisation reading the same end at different hours would be a source of mistakes. The browser's own zone is not
  used for the same reason.
- **Request log days per organisation**: §4.1.
- **Converting stored dates when the zone changes**: an instant is what the resolver compares; moving it would change
  when links start and end on packs already printed.

## 8. Delivery

One delivery: the setting and its route (`PUT /portal/api/organisation/time-zone`), the zone of a request (the editor,
the spreadsheets, the tenant API, the daily check, the deletion's day), the Organisations list, the archive's field,
texts in the twelve languages, tests (a mutation check per place the zone applies), and the documents (user guide,
operator's guide, developer guide, the export format, CHANGELOG, `features.md`).
