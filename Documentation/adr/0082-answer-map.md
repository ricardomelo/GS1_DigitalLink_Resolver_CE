# ADR 0082 — A map of a record's answers in the portal

| | |
|---|---|
| Status | **Delivered** (14 December 2026): decided, and the one delivery of §9 made on the same day (`ea9cbfb`), its screen with the mock-ups 59 to 61 |
| Backlog item | 12.5, *A graphic map of a record's answers in the portal*, evaluated and taken; it builds on 12.4 ([ADR 0081](0081-resolution-flow-map.md)) |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question), with the mock-ups 59 to 61 (Drive folder *Mock-ups 12.5 answer map (session 95)*) taken as approved: (1) the editor gains a button **Answer map** (*Mapa de respostas*) beside *History*, which opens under the actions a panel **How the resolver answers this code**: a metro-style map, one **line per kind of request**, the **levels as stations** (serial number, batch, variant, product, as the key has them), each line entering at the level its request names and running towards the product until a level answers, ending at its **answer** (307 and the link, 300, 200 linkset, 404 with its reason, withheld, a recall's notice); (2) the map is **computed by the portal** from the key's records as saved, with the resolver's rules mirrored in `portal/answers.py`, and a development test **compares it with the resolver's own code** on every kind of request; (3) the **kinds of request** drawn are bounded (§3): the key alone, the record open, a batch or a serial number that has no record, each link type the levels hold, the linkset, and the key alone in the other languages of its links; (4) below the map, the **links no line reaches** with the reason (outside their validity dates, a level switched off, or answered for every request of the map by a more specific level); (5) above it, chips with the **strict mode**, a **recall** in effect and the number of records; (6) on a phone each line becomes a list of stations; (7) anyone who can open the record sees the map (it changes nothing), in the twelve languages. Not taken: asking the resolver over HTTP (§7), computing in the browser (§7), the map in the tenant API (§8), every batch of a key with thousands of records (§3) |
| Related | [ADR 0022](0022-answering-level.md) (the answering level, the strict mode), [ADR 0028](0028-language-fallback.md) (language), [ADR 0077](0077-link-validity-dates.md) (validity dates), [ADR 0078](0078-records-switched-off-and-recalls.md) (switched off, recalls), [ADR 0081](0081-resolution-flow-map.md) (the resolution flow) |

## 1. Context

The editor shows a record's targets and warns when a safety-critical link would come from another level
(ADR 0022 §2.5), but nothing shows, for a key with several records, what each kind of scan actually receives: a batch
without its own record walks up to the product, a serial number to its batch, a recall replaces the default link, the
strict mode withholds a leaflet, a link past its end date answers nobody. 12.4 wrote these rules down; 12.5 shows them
for one key, in the portal, where the records are edited.

## 2. The screen

1. **Where**: the editor's actions gain **Answer map**; it opens (and closes) a panel under the actions, as *History*
   does. The map is of the key's records **as saved**: the panel says so, and a save draws it again.
2. **The map** (mock-up 59): the levels as columns (stations) from the most specific to the key; one line per kind
   of request, its label at the left (what is asked: the code, a batch, a link type, a language); the line starts at
   the station of the level its request names, passes the levels that have nothing to answer (a hollow station, with
   why: *no record*, *no link of this type*), and stops at the level that answers (a filled station); its answer at
   the right, coloured by kind: a redirect (307, the link's title, host, language and whether exact or walk-up), a
   choice (300), the linkset (200), the recall's notice, 404 (no link, or withheld by the strict mode, or every link
   outside its dates or switched off) with a red end.
3. **Chips** above the map (mock-up 60): the strict mode (on or off, and whose), a recall in effect (which level,
   since when), the number of records of the key.
4. **Links no line reaches** (mock-up 60): the links of the levels shown that no line of the map ends on, each with
   its reason: outside its validity dates (ended, or not yet started: from when), its level switched off (and not
   safety-critical), or answered at every request of the map by a more specific level's link of the same type.
5. **The legend** and a note: the instant the dates were read at; requests in a language without a link of its own
   receive another language's (`Resolution-Fallback`).
6. **On a phone** (mock-up 61): each line as a list of stations, the passed ones struck through, then its answer.

## 3. The kinds of request

For the key and the record open in the editor, at most **20 lines**, in this order:

1. a scan of the **key alone** (no link type);
2. the key alone in each **other language** of its default-type links (up to three);
3. a scan of the **record open** (when it has qualifiers);
4. a scan of **a batch that has no record** (when the key takes a batch: GTIN, ITIP), and **a serial number that has
   no record** — of the batch open, or of the key;
5. each **link type** held by a level on the record open's chain, asked at the record open; a safety-critical type
   also at *a batch that has no record* (where the strict mode decides);
6. the **linkset** of the record open.

A key with thousands of batch records shows the batch open and the generic *batch that has no record*, not every
batch: the map explains the rules on the record being edited.

## 4. The rules

`portal/answers.py` applies the resolver's rules (12.4, sections 8 and 9) to the key's records as the data entry API
gives them: the levels that apply (a qualifier with the same value; a template's variable any value), the links outside
their dates set aside at one instant, a level switched off keeping its safety-critical links, the order (a serial
number or TPX first, then by number of qualifiers), the linkset, a recall in effect answering a plain scan and the
recall status, the default link (`gs1:defaultLinkMulti` decided by the request's language, else `gs1:defaultLink`, else
the key's default type), a link type's links chosen by language and context (one → 307, several → 300), the strict mode
withholding a safety-critical link of a less specific level from a batch or serial number, and the walk-up. The
strict mode is the organisation's setting (`resolution.strict`), as the resolver reads it.

## 5. The answer of the portal

`GET /portal/api/record/answers?key=…&value=…&<qualifiers>` (reader and above, within the user's prefixes):
`{levels: [{qualifiers, label, exists, switchedOff, recall}], lines: [{request: {qualifiers, linkType, language,
kind}, stations: [{level, state: "pass"|"answer"|"withheld", reason}], answer: {status, kind, link: {linkType, title,
href, hreflang}, match: "exact"|"walk-up", fallback}}], unreached: [{level, link, reason, from}], strict, recall,
records, now}`. It reads the key's records once (the editor's GET /record already does).

## 6. Languages

The labels, kinds, reasons, chips and legend in the twelve languages (ADR 0014); links' titles as written.

## 7. Not taken

- **Asking the resolver over HTTP** for each line: every request would be logged as a scan (the request log and the
  overview would count the portal's own map), pass through the proxy's limits, and need a route from the portal to the
  resolver that installations do not have.
- **Computing in the browser**: the rules would live in JavaScript, which the development tests cannot compare with
  the resolver's Python as directly.
- The map **in the tenant API**: an application can resolve the code itself.

## 8. Kept in step

`dev-tests/resolver/test_answer_parity.py` authors records with the real data entry code, asks the real resolver code
(`web_logic.read_document()`) every request of every record's map, with the strict mode on and off, and compares
status, link, choice, the level that answered, the match, the recall, the language not served, the outcome and the
dates with `answers.py`'s; a change to the resolver's rules that `answers.py` does not follow fails it. (It runs in the
resolver's group: the portal's and the resolver's modules share names, so the portal's tests could not import the
resolver's code.) `dev-tests/portal/test_answer_map.py` tests the route and the map's shape,
`dev-tests/portal/test_answer_map_e2e.py` the screen. The resolution flow (12.4) cites the module.

## 9. Delivery

One delivery: `portal/answers.py`, the route, the button and the panel (`app.js`, `index.html`, `app.css`), the texts
in the twelve languages, the parity test and a Chromium test, their mutations, the developer and user guides, the
threat model (a new read route), the CHANGELOG, `features.md`, the inventory and a section of the test plan.

## 10. Consequences

- An editor sees, before printing a code, what a scan of each kind will open, and which links nobody will reach.
- The strict mode, recalls, validity dates and switching off become visible where they are decided.

## 11. Residuals

- The map is drawn from the records as saved and the moment it was asked: a link that starts or ends later changes
  the answers; the note gives the instant.
- `answers.py` mirrors the resolver's rules: the parity test covers the kinds of request of the map; a request the map
  does not draw (a media type in `Accept`, a `context`) is not compared.
- Forwarding by prefix and an organisation's own domain are not drawn: they act before the records (12.4, section 6).
