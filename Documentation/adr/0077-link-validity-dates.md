# ADR 0077 — Validity dates on links: campaigns and superseded content

| | |
|---|---|
| Status | **Delivered** (7 and 14 December 2026): decided on 7 December; the first delivery (§9.1: the resolver and the data entry API) and the second (§9.2: the portal's editing, with its mock-ups) on 7 December; the third (§9.3: the warnings, with its mock-ups of the records list, the overview, the alert message and the Requests screen) on 14 December |
| Backlog item | 12.1, *Validity dates on links: campaigns and expired content*; 12.2 (records switched off, recalls) builds on it |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) **a start and an end per link**, both optional, kept as instants in UTC and entered in the portal in the installation's time zone (`PORTAL_TIME_ZONE`); (2) a link outside its dates **does not exist for the resolver**: the usual rules then choose among the links that remain — another link of the type at the same level, a less specific level, or `404` — never `410` and never a redirect to the ended link; (3) **a superseded version is replaced by the next one**: links of one type, language and context may coexist when their periods do not overlap, so the leaflet's next version can wait, saved, for the moment the current one ends; (4) the **published linkset and the item's page omit** the links outside their dates and never show the dates; (5) the **key's own record always answers a plain scan**: its links of the default link type must cover every moment from now on; (6) **warnings** in the editor, the records list and the overview from 14 days before a link ends, and a daily alert with an e-mail to the organisation's administrators; (7) the request log keeps whether a request **missed a link because of its dates** (a new field); (8) **one ADR, three deliveries**: the resolver and the data entry API, then the portal's editing, then the warnings, each screen with its mock-ups. Not taken: dates per record instead of per link (a campaign is one link; the record's other links go on); a time zone per organisation (it may come with the organisation's attributes, item 11.3); answering `410 Gone` (GS1-Conformant Resolver 1.2.1 knows `404` for a link that is not there, and an ended campaign is not an error of the code printed on the pack); a redirect to the ended link with a notice; publishing the dates in the linkset (the official linkset schema does not define them, and a campaign's end is the organisation's business); removing ended links automatically (they are the record's history and may be renewed) |
| Related | [ADR 0022](0022-answering-level.md) (the answering level, the walk-up, the strict mode), [ADR 0028](0028-language-fallback.md) (the language and context fallback), [ADR 0006](0006-resolver-request-log.md) (the request log's event), [ADR 0011](0011-item-page.md) (the item's page), [ADR 0059](0059-save-in-one-write.md) (the save in one write and `removeLinks`), [ADR 0073](0073-safety-critical-links.md) (safety-critical links), [ADR 0008](0008-monitoring-and-alerts.md) (alerts) |

## 1. Context

A link today answers from the moment it is saved until it is removed. Two common needs do not fit:

- **Campaigns**: a promotion's page should answer from its launch to its end, and the product's usual page before and
  after, without someone editing the record at midnight on both days.
- **Superseded content**: a leaflet's or an instruction's new version is approved for a date; the old one must stop
  answering then, and the new one must not answer before. In healthcare, a superseded leaflet still answering is the
  hazard; an editor forgetting the switch is the cause.

Neither GS1-Conformant Resolver 1.2.1 nor the official linkset schema defines dates on a link; RFC 9264 allows target
attributes beyond its own, and the data entry API's documents are this project's. The decision is therefore the
project's, recorded here and in the CHANGELOG as an extension of the data entry format.

## 2. The dates

1. **Two optional attributes per link**: `validFrom` (the first instant the link answers) and `validUntil` (the first
   instant it no longer answers). A link is **current** when `validFrom ≤ now < validUntil`, a missing attribute
   leaving that side open. A link with neither is current always, as every link is today: existing records are
   unchanged.
2. **Stored as instants in UTC**, in one form, `YYYY-MM-DDTHH:MM:SSZ` (RFC 3339, seconds, no fraction), so that the
   texts compare in the order of time. The data entry API accepts only that form; the portal and the tenant API accept
   any RFC 3339 date-time with an offset and write it in that form.
3. **`validFrom` before `validUntil`**: a link whose start is not before its end is refused (the data entry API: 400;
   the portal: 422 `link.validityOrder`). An end already past is accepted with a warning (a record may keep a
   version's history), a start long past too.
4. **The portal's time zone**: the editor, the import and the screens show and take dates in the installation's time
   zone, `PORTAL_TIME_ZONE` (already the time zone of the request log's days; UTC when empty), always named beside
   them. A date given without a time means the start of that day for `validFrom` and the end of that day (the next
   day's midnight) for `validUntil`: *until 31 March* answers through 31 March.
5. **The clock**: the resolver compares with its own clock in UTC; the containers take the host's time.

## 3. What the resolver answers

1. **A link outside its dates is set aside** before anything else is chosen at a level: it is not a candidate for the
   redirect (`307`), not offered in a choice (`300`), not part of the linkset nor of the item's page. Then the rules
   of today apply to what remains, unchanged: language, context and media type (ADR 0028), the walk-up to a less
   specific level (ADR 0022 §2), the strict mode for safety-critical types (ADR 0022 §2.4: a link held only by a less
   specific level stays withheld), and `404` with `noLink` when no level holds a current link of the type.
2. **The default link**: the data entry API stores `gs1:defaultLink` as the first link of the key's default link type
   (target and title only). When that link is set aside, the first current link of the default link type at that level
   takes its place; when none is current, the level has no default link and a plain scan walks up, as for a level
   without one. `gs1:defaultLinkMulti` is built from the current links only.
3. **Never `410`, never the ended link**: an ended campaign is a link that is no longer there. A key whose links have
   all ended is still a key this resolver knows (`404` `noLink`, not `unknown`): it is not sent to the resolver of
   last resort (ADR 0018).
4. **The page of a `404`** (a browser) says that the content asked for is no longer available when the level's links of
   that type were set aside for their dates (one new text in the twelve languages); it gives no date.
5. **The linkset** (`linkType=all`, `Accept: application/linkset+json`) lists the current links only, and its links
   carry no dates; a request whose levels hold no current link answers `404` `noLink`.
6. **Nothing is cached**: the resolver's answers carry no `Cache-Control` that would let a client keep a redirect past
   the link's end (as today).

## 4. Versions that replace each other

1. **Link identity**: the data entry API matches links by link type, languages and context (the merge of a `PUT`, a
   `DELETE`'s and `removeLinks`' names; ADR 0059). With dates, `validFrom` joins that identity: the leaflet's current
   version (no start, ends 1 April) and its next one (starts 1 April) are two links of one type, language and context.
   A `DELETE` or a `removeLinks` entry that names no `validFrom` names the link without one, as before.
2. **No overlap**: two links of the same type, languages and context whose periods overlap are refused (the data entry
   API: 400; the portal: 422 `link.validityOverlap`, naming the two). So at each moment at most one version of each is
   current, and *what replaces an expired link* is simply the version whose period begins when the other's ends.
3. **Ended links are kept** until someone removes them: the editor shows them as ended, the history keeps every
   change. Nothing is removed automatically.

## 5. The key's own record answers a plain scan

The record of the key without qualifiers is what a plain scan of the code reaches when no other level answers. Its
links of the default link type must **cover every moment from now on** — at least one current now, and each one that
ends followed by another without a gap: otherwise 422 `link.defaultGap` (with the first instant uncovered). A record
with qualifiers (a batch, a serial number) may have no current default link for a while: the scan then walks up to the
key's record. The rule is the portal's (the editor, the import, the tenant API); the data entry API stores what it is
given, and the resolver answers `404` at a level with no current default link, as for any record without one.

## 6. Where the portal shows them

1. **The editor**: each link has *Starts* and *Ends* (date and optional time, in the time zone named beside them); a
   link shows *Scheduled*, *Ending in N days* (from 14 days before) or *Ended*. The record's form warns when it saves a
   link already ended, and when a safety-critical link (ADR 0073) has an end.
2. **Safety-critical links**: a change of the dates of a safety-critical link is a change of that link — told, held for
   approval, asked for a reason and a signature where the organisation requires them (ADRs 0073, 0075), like a change
   of its target.
3. **The tenant API, the import and the export** carry the two attributes (`validFrom`, `validUntil`; two new columns of
   the spreadsheet, in the portal's time zone when given without an offset).
4. **The link checker** checks current and scheduled links, not ended ones (their targets may rightly be gone).
5. **The records list and the overview** (§7).
6. **Settled in the delivery**: the editor shows each date as a date and an optional time, the box open when the link
   has dates and a summary otherwise; an end at midnight is shown as the day before, whose end it is, and a chip says
   *Scheduled*, *Ends …* (within 14 days, by the browser's clock) or *Ended*, an ended target dimmed and left out of the
   editor's link check. Two dated links of one identity are refused as overlapping, not as duplicates. The portal names
   a version's start in `removeLinks` and sends every link's two dates, `null` for none, because the data entry API
   merges a link's fields. The warnings are `warning.linkEnded` (a target already ended) and `warning.safetyEnds` (a
   safety-critical target with an end ahead), with the editor, the tenant API's answer and the import's preview. A
   message's instant (`link.defaultGap`, the warnings) is sent in UTC and shown in the time zone. The spreadsheet's two
   columns come last; an Excel date cell is read as a date (the whole day). The tenant API answers the dates in UTC.

## 7. Warnings before a link ends

1. **The records list**: a filter and a mark for records with a link *ending within 14 days*, *ended* or *scheduled*.
2. **The overview**: how many links end within 14 days and how many ended in the last 14, each opening the records list
   filtered; and how many requests of the last 30 days missed a link because of its dates (§8).
3. **A daily alert per organisation** (the monitoring of ADR 0008, a scoped kind like the recall walk-ups of ADR 0074):
   links ending within 14 days raise an alert to the organisation's administrators with the records and dates, reminded
   daily while it lasts and resolved when none is left in that window (renewed, replaced or ended). One message and
   its resolution, in the twelve languages.
4. **Settled in the delivery**: the data entry API's summary gives each record's dated links (`dates`), so that the
   list and the overview count without reading every link; the records list's filter *Status* offers *Links ending
   within 14 days*, *With ended links* and *With scheduled links*, and marks a record whose link ends soon; the
   overview's tiles count links (and records) ending within 14 days and ended in the last 14, and the period's requests
   that missed a link because of its dates (people's only); the alert reads the summary with links once a day, marks
   safety-critical links with (!), gives the ends in the installation's time zone and is the monitor's scoped kind
   `linkdates`; the Requests screen's filter *Link outside its dates* and its mark beside the outcome.

## 8. The request log

The event of a resolution request gets a field `dt` (*dates*), present only when a level that would have answered held
links of the type asked for (the default link type when none was asked) **only outside their dates**, so that the
answer came from a less specific level or was `404`: `ended` when one of them had ended, otherwise `scheduled`. A
version replaced by its successor at the same level sets nothing (that is the plan working). The portal's *Requests*
screen and its CSV show it (`dates`); the overview counts it (§7.2).

## 9. Delivery

1. **The resolver and the data entry API** (§2, §3, §4, §8): `data_entry_server` (the two attributes kept, checked, the
   identity, the overlap), `web_server` (`web_logic.py`: the links set aside, the default link replaced, the linkset;
   `web_pages.py`: the page of a `404`; `request_log.py`: `dt`), `portal/requestlog.py` (the column), ADR 0006 §3.1.
2. **The portal's editing** (§2.4, §5, §6), mock-ups first: the editor's fields and marks, `build_document()` (the
   order, the overlap, the default's coverage, the warnings), the tenant API and `openapi.json`, the import and the
   export, the safety-critical changes, the link checker, the texts in the twelve languages.
3. **The warnings** (§7), mock-ups first: the records list's filter and marks, the overview, the daily alert and its
   message.

Each delivery: its tests and mutations, the threat model where it applies (a link scheduled to answer later is a
change made now: the journal, the approval and the link checker see it when it is saved), the guides, the CHANGELOG,
`features.md`, the inventory and a section of the test plan.

## 10. Consequences

- A campaign starts and ends on its own; the product's usual page answers before and after.
- The next version of a leaflet is saved and approved in advance and replaces the current one at the stated moment.
- A plain scan of the key always reaches a page.
- An organisation learns two weeks ahead that links are about to end, and afterwards whether people still ask for them.

## 11. Residuals

- The resolver trusts its host's clock: a wrong clock answers the wrong version (the operator's NTP).
- The time zone is the installation's: an organisation in another zone reads and enters times in it (named beside
  every field) until a zone per organisation (backlog 11.4, from ADR 0079).
- Requests that the log does not keep (an organisation's log off, automated clients counted only) do not show in `dt`.
