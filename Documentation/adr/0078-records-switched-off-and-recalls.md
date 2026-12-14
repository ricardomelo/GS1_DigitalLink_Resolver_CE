# ADR 0078 — Records switched off and recalls started from the portal

| | |
|---|---|
| Status | **Delivered** (14 December 2026): decided, and the three deliveries of §10 made on the same day: the resolver and the data entry API (`ccc047b`), switching off in the portal (`8e5fed0`), recalls in the portal (`2e5534a`), each screen with its mock-ups |
| Backlog item | 12.2, *Products switched off, recalls and content past its date*; content past its date was delivered by 12.1 ([ADR 0077](0077-link-validity-dates.md)) and is not repeated here |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) a record is **switched off** without being deleted: an attribute of the record, `switchedOff` (the instant), kept by the data entry API; (2) a record switched off **keeps its safety-critical links** (the five types of ADR 0022 §2.1) and nothing else, always — there is no setting to switch those off: removing one is a change of a safety-critical link, told and approved as ADR 0073 says; its other links are set aside as links outside their dates are (ADR 0077 §3.1), so the walk-up and the `404` follow; (3) a browser that reaches nothing on a key switched off sees a page saying that the product is **no longer offered**, with the links kept; (4) a **recall** is started in the portal for a product (the key's own record) or for one batch (a record naming AI 10, created when it does not exist), with the address of its notice; the record keeps `recall` (`{since}`), the notice becomes its `gs1:recallStatus` link and the record's earlier ones end at that instant; (5) while a recall lasts, **a plain scan of anything it covers opens the notice** (hazard H-2), a request for `gs1:recallStatus` receives the notice even where a more specific record holds its own, the strict mode never withholds it, and the item's page shows it first; (6) starting and ending a recall are **safety-critical changes**: held for approval, asked for a reason and a signature where the organisation requires them (ADRs 0073, 0075), journalled, and told to the organisation's administrators by their own messages; (7) the request log keeps a record switched off as a third value of `dt` (`off`) and a request answered by a recall's notice in a new field `rc`; (8) **one ADR, three deliveries**: the resolver and the data entry API, then switching off in the portal, then recalls in the portal, each screen with its mock-ups. Not taken: a setting per organisation to switch the safety-critical links off with the record (a leaflet must stay reachable while the product is in people's homes); `410 Gone` for a record switched off (as in ADR 0077: the code on the pack is not an error, and GS1-Conformant Resolver 1.2.1 knows `404`); deleting a record to withdraw it (its history and its safety links would go); a recall as a link type alone, without the record's attribute (a plain scan would still open the default link: H-2 stays); the default link type of the key changed to `gs1:recallStatus` during a recall (the default link type is the key's, shared by every record, and a batch recall must not move the product's other batches); a recall of a single unit (serial number) or of a variant (the record of a unit may still hold its own `gs1:recallStatus` link); a recall that starts at a later date (a recall starts when it is decided; a notice prepared in advance is a link with a `validFrom`, ADR 0077); a recall exempt from the approval (an organisation that chose a second person for safety-critical changes chose it for the most far-reaching of them too); a new response header for a recall (an app asks `gs1:recallStatus`, which now always answers with the notice) |
| Related | [ADR 0022](0022-answering-level.md) (the safety-critical types, the walk-up, the strict mode, the notices on the pages), [ADR 0028](0028-language-fallback.md) (language and context), [ADR 0077](0077-link-validity-dates.md) (links set aside, versions that replace each other, the request log's `dt`), [ADR 0073](0073-safety-critical-links.md) (safety-critical changes told and approved), [ADR 0075](0075-reason-for-change-and-signature.md) (reason and signature), [ADR 0074](0074-safety-critical-hosts-and-recall-walk-ups.md) (the list of hosts, the alert on recall walk-ups), [ADR 0011](0011-item-page.md) (the item's page), [ADR 0006](0006-resolver-request-log.md) (the request log), [ADR 0018](0018-forwarding.md) (the resolver of last resort) |

## 1. Context

Two things an organisation does with a product have no place in the portal today.

- **A product leaves the market.** Its record can only be deleted, which loses its history and, with it, the leaflet,
  the instructions and the recall status that people who still hold the product need; or kept, which goes on sending
  every scan to a page that no longer sells it. Nothing in between says *no longer offered* while keeping what
  matters for safety.
- **A product or a batch is recalled.** An organisation can change a `gs1:recallStatus` link, but a plain scan — the
  camera of a phone, without a link type — still opens the default link, which says nothing about the recall (hazard
  H-2 of the threat model). A batch's own record, when there is one, hides the product's recall status from requests
  for that batch. And a recall is the most consequential change an organisation makes, done by hand like any other.

The official resolver and GS1-Conformant Resolver 1.2.1 define neither. RFC 9264 lets a record carry what this
project's documents need; the attributes below are this project's, recorded here and in the CHANGELOG as an extension
of the data entry format.

## 2. A record switched off

1. **The attribute**: a record (one entry of a key's document: the key's own record or a record with qualifiers)
   carries `switchedOff`, the instant it was switched off (UTC, `YYYY-MM-DDTHH:MM:SSZ`, the form of ADR 0077 §2.2).
   Absent, the record is on, as every record is today. The data entry API keeps and returns it, refuses any other form
   (400), and a `PUT` that does not name it leaves it as stored (the merge of ADR 0059); `null` removes it.
2. **What is kept**: the record's links of the five safety-critical types (ADR 0022 §2.1, recognised in any case as
   ADR 0073 does). Every other link, the default link included unless its type is one of the five, is **set aside**
   for the resolver as a link outside its dates is (ADR 0077 §3.1): not a candidate for a redirect, a choice, the
   linkset or the item's page. Their validity dates still apply to the links kept.
3. **One record**: switching off is a record's. The portal, switching off the key's own record, offers to switch off
   the key's other records with it (on by default: the product leaves the market), each recorded on its own record;
   a batch's record can be switched off alone (the batch's requests then reach the product's links, as ADR 0022's
   walk-up says).
4. **Switched on again**: removing the attribute restores the record as it was; nothing was removed.

## 3. What the resolver answers for a record switched off

1. **The links kept** answer as before, by link type, language and context; **the others** do not exist for the
   resolver, and the usual rules choose among what remains: a less specific level (a batch switched off: the
   product's link), or `404` `noLink`. The key stays a key this resolver knows: never `unknown`, never sent to the
   resolver of last resort (ADR 0018).
2. **A plain scan** of a key whose answering levels are all switched off finds no default link: `404` `noLink` for an
   app; for a browser, the page of a `404` says that the product is **no longer offered by its brand owner** and lists
   the links that are still available (the links kept, as the page of a missing link type already lists them:
   GS1-Conformant Resolver 1.2.1, section 2.6.2). The default link type being one of the five, a plain scan goes on
   opening it.
3. **The linkset** lists the links kept only and says nothing of the attribute (the official linkset schema does not
   define it); **the item's page** shows the notice *no longer offered* above them.
4. **The request log**: `dt` (ADR 0077 §8) becomes *the reason a level that would have answered was set aside*: `off`
   when that level was switched off, which outranks `ended` and `scheduled`.

## 4. A recall

1. **What can be recalled**: a **product** — the key's own record, covering every record of the key — or a **batch**
   — a record naming AI 10 and no serial number, covering every record that names that batch (with a serial number, a
   variant, a date). A recall is started on a record that exists; for a batch without a record, the portal creates its
   record (§4.6).
2. **The attribute**: the record carries `recall`: `{"since": <instant>}`, when the recall started. The data entry API
   keeps it and refuses (400) a `recall` on a record that holds no link of `gs1:recallStatus` without an end
   (`validUntil`): while a recall lasts its notice answers, always.
3. **The notice**: the recall's notice is the record's `gs1:recallStatus` link — its address, a title, optionally its
   languages. Starting the recall writes, in one save: the notice as a link of `gs1:recallStatus` starting at `since`,
   every earlier current `gs1:recallStatus` link of the record ending at `since` (ADR 0077 §4: they stay in the record
   as its history), and the attribute. The notice obeys every rule of a target (the organisation's list of hosts and
   the operator's requirement, ADR 0074 §2; the public addresses of ADR 0037).
4. **Ending a recall** removes the attribute: plain scans open the default link again. The notice stays the record's
   `gs1:recallStatus` link — the organisation updates the page to say the recall is over, or replaces the link, as any
   other — and the portal refuses an end (`validUntil`) on it while the recall lasts.
5. **A product's recall and a batch's**: both may be in effect; the most specific recall that covers a request answers
   it (a batch's notice before the product's).
6. **A batch without a record**: the portal creates the batch's record with the notice only. The data entry API
   therefore accepts a **record with qualifiers without a link of the default link type** (it stores no
   `gs1:defaultLink` then, and a plain scan walks up to a less specific level, as for a record whose default link has
   ended: ADR 0077 §5); the key's own record still needs one. When the recall ends, the batch's record stays with its
   notice: requests for its recall status receive it, plain scans reach the product.

## 5. What the resolver answers during a recall

For a request whose levels include a record with a recall (the record itself, or for a product's recall any record of
the key, or for a batch's recall any record naming that batch):

1. **A plain scan** (no link type) is answered with the recall's notice — the recalled record's current
   `gs1:recallStatus` link, chosen by language and context as any link (ADR 0028) — instead of the default link,
   whichever level would have answered it. `Resolution-Anchor` names the recalled record and `Resolution-Match` says
   `exact` or `walk-up` as ADR 0022 §2.2 defines them.
2. **A request for `gs1:recallStatus`** receives the notice too, even where a more specific record holds its own link
   of that type (a batch's page saying *not recalled* never hides its product's recall), and **the strict mode does
   not withhold it** (ADR 0022 §2.4: a recall declared for the product is declared for each of its batches).
3. **Any other link type**, the linkset and `linkType=all` answer as usual (the leaflet, the instructions).
4. **The item's page** shows the recall first: a banner naming the product or the batch as recalled, and the notice's
   button above every other link (one new text in the twelve languages of ADR 0014, with the others of §3.2, §3.3).
5. **A record switched off and recalled**: the recall answers; `gs1:recallStatus` is one of the links kept.
6. **The request log**: a request answered with a recall's notice gets **`rc`**: `product` or `batch`, the recall that
   answered it, so the overview counts the people who reached a notice; `lvl` names the recalled record as usual.

## 6. Recalls in the portal

1. **Starting**: on the record's editor (the key's record or a batch's), or from the key's editor for a batch not yet
   registered (*Recall a batch…*: the batch's value, checked by the GS1 engine and against near duplicates as ADR
   0022 §2.5 says), **Start a recall…** asks for the notice's address, title and languages, shows what the recall
   covers (the product and its N records, or the batch and its records) and what a plain scan will open, and saves
   it as §4.3 says.
2. **A safety-critical change**: starting and ending a recall change what a recall status answers, so both are held for
   approval when the organisation requires a second person (ADR 0073 §4; the pending change's lines name the recall),
   ask for a reason and a signature where the organisation requires them (ADR 0075), and are refused while another
   safety-critical change of the record waits (`approval.pendingExists`).
3. **Told**: when a recall starts or ends (after the approval, when there is one), the organisation's administrators
   (the server administrators for the codes no organisation holds) receive **`recall-started`** or **`recall-ended`**
   in the *alerts* category — the record, what it covers, the notice, who, when — in place of the message of a changed
   safety-critical link (ADR 0073 §2) for that save. The journal records `recall-started` and `recall-ended` with the
   record's version.
4. **Where it shows**: the editor (a banner *Recall in effect since …* with **End the recall…**), the records list (a
   filter *Under recall* and a mark), the overview (recalls in effect, and requests answered by a notice in the
   period), the Requests screen (a filter and a mark from `rc`), the Alerts screen does not change.
5. **The tenant API**: the record carries `recall` (`since` or `null`) when read; a recall is started and ended with
   its own routes (`records:write`), with the same rules and answers (202 when held for approval) as the editor.
   Spreadsheets do not carry it: an import leaves a record's recall and its switch as they are.

## 7. Switching off in the portal

1. **The editor**: **Switch off…** (editors and administrators) says what will still answer (the safety-critical links,
   listed, or *nothing: a scan will show that the product is no longer offered*), offers the key's other records when
   it is the key's record, and asks an optional reason, journalled with the record's version (`record-off`,
   `record-on`). A record switched off shows a banner *Switched off since …* and **Switch on**. Its links stay editable.
2. **Not a safety-critical change**: the five types are kept, so switching off or on is not held for approval nor told
   as a change of them. The editor warns, as ADR 0022 §2.5 does, when a batch's record switched off will send its
   requests to the product's links.
3. **The records list**: a filter *Switched off* and a mark; **the overview**: records switched off, and requests that
   reached a record switched off (`dt` `off`).
4. **The tenant API** reads and sets `switchedOff` (`true`, `false`; answered as the instant or `null`).
5. **The link checker** checks the links kept and leaves the others out (their pages may rightly be gone), as for
   ended links (ADR 0077 §6.4).

## 8. Safety

- Hazard **H-2** (a plain scan says nothing of a recall) is met while a recall is in effect (§5.1). The organisation
  still has to start the recall in the portal: a `gs1:recallStatus` link changed by hand, without the attribute, keeps
  today's behaviour.
- A recall started by mistake or by someone who should not sends every scan of a product to an address: the approval,
  the reason, the messages, the journal and the list of hosts apply to it as to any safety-critical change (§6.2,
  §6.3); a new hazard row records it in the threat model with the first delivery.
- Switching off never removes a safety-critical link from the resolver.

## 9. Options settled in the deliveries

The names of the texts, routes and messages; the screens' layout from their mock-ups; what the data entry API's
summary adds for the records list and the overview (each record's `switchedOff` and `recall`); how the tenant API's
routes are named; how many records the dialog lists.

Settled in the deliveries: the attribute names `switchedOff` and `recall`; the portal's routes `POST
/portal/api/record/switch` and `POST /portal/api/record/recall` (`start` true or false), the tenant API's `switchedOff`
on a `PUT` and `POST` / `DELETE /v1/recalls/{key}/{value}`; the messages `recall-started` and `recall-ended`, whose
placeholders name the record, its description, the records covered, the notice, who, the approver and the reason; the
summary carries each record's `switchedOff` and `recall`; the dialogs list every safety-critical target kept and say
how many records a recall covers. A recall held for approval is written when approved, from then (its `since` the
approval's time), from the record as it is; a pending change keeps the recall's terms. Deleting a record under a recall
is refused (its recall is ended first, told as such). A record with qualifiers may be saved in the portal without a
target of the key's default type only when the key has a record of its own (§4.6).

## 10. Delivery

1. **The resolver and the data entry API** (§2, §3, §4.2, §4.6, §5): `data_entry_server` (the two attributes kept and
   checked, the record with qualifiers without a default link, the summary), `web_server` (`web_logic.py`: the links
   set aside, the recall's notice for a plain scan and for `gs1:recallStatus`, the strict mode; `web_pages.py`,
   `landing.py`: the notices of the `404` page and the item's page; `request_log.py`: `dt` `off`, `rc`),
   `portal/requestlog.py` (the columns), ADR 0006 §3.1, the threat model.
2. **Switching off in the portal** (§7), mock-ups first: the editor's dialog and banner, the records list, the
   overview, the tenant API and `openapi.json`, the journal, the texts in the twelve languages.
3. **Recalls in the portal** (§6), mock-ups first: the editor's dialog and banner, a batch's record created, the
   approval, the reason and the signature, the two messages, the records list, the overview, the Requests screen, the
   tenant API, the texts in the twelve languages.

Each delivery: its tests and mutations, the threat model where it applies, the guides, the CHANGELOG, `features.md`,
the inventory and a section of the test plan.

## 11. Consequences

- A product leaves the market without losing its history; people who still hold it keep its leaflet and its safety
  information, and a scan says it is no longer offered instead of opening a page that no longer sells it.
- A recall reaches the people who scan with a phone's camera, not only the apps that ask for the recall status; a
  batch's own page cannot hide its product's recall.
- A recall in an organisation that requires a second person waits for that person; the approvers are told at once.
- The data entry format gains two attributes of a record, and a record with qualifiers may have no default link.

## 12. Residuals

- The resolver answers from what the record says: a recall not started in the portal (or through the data entry API
  with the attribute) is a link like any other, and a plain scan opens the default link.
- Apps that cache a redirect, or a printed page, are outside the resolver's reach.
- The notice is a page the organisation runs: the scheduled checks of safety-critical links (ADR 0073 §3) watch it,
  but what it says is the organisation's.
- A record switched off with no safety-critical link answers `404` for a plain scan; a browser sees the page *no longer
  offered*, an app a `404` like any other.
