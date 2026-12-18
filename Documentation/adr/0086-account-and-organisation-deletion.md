# ADR 0086 — A person deletes their own account; the last administrator, the organisation too

| | |
|---|---|
| Status | **Decided** (15 December 2026); three deliveries (§11): 1 **delivered** (session 98, code `0cdf9e4`), 2 **delivered** (session 99, code `bf46620`; §12), 3 **delivered** (session 99, `9ed6aa4` and the documents): item 11.2 done |
| Backlog item | 11.2, *A user deletes their own account and the data related to it and to their organisation* |
| Decided by | the owner's item of 27 November 2026 and standing decision of 7 December 2026 (the recommended option on every question); mock-ups 66 to 70 (Drive folder *Mock-ups 11.2 account and organisation deletion (session 98)*, with the script that drew them on the real portal) taken as approved: (1) **anyone deletes their own account** from *Options* → *Your data*, after the archive of ADR 0085 is offered; (2) an organisation's **last enabled administrator** either makes someone else administrator first or **deletes the organisation with the account**; (3) the person confirms with **their password** (and a code of their app when they use two-step verification) and, when mail is on and the account has an address, by **a link sent by e-mail**; (4) a **grace period** of 30 days (`PORTAL_DELETION_GRACE_DAYS`) in which the account, or the organisation, is closed but can be restored; (5) at its end **everything the portal can delete is deleted**, and what it cannot — the sealed journal, the imported journal, the backups — **stays for its own retention**, which the dialog, the e-mail and the privacy notice say; (6) **records still on packs**: the administrator chooses to delete the organisation's records or to **leave them to the installation** (they keep answering scans); records under a **recall in force always stay** and pass to the installation; (7) e-mail at every step, to the person, and for an organisation to its other people and to the server administrators. Not taken: §9 |
| Related | [ADR 0001](0001-portal-state-in-mongodb.md) §3.5 (journal retention), [ADR 0002](0002-tenants.md) (organisations), [ADR 0004](0004-e-mail.md) (single-use links), [ADR 0017](0017-privacy-notice.md) (privacy notice), [ADR 0026](0026-journal-integrity.md) (the sealed journal), [ADR 0034](0034-session-records.md) (sessions), [ADR 0044](0044-encrypted-backups-and-sealed-secrets.md) (backups), [ADR 0072](0072-second-factor.md) (two-step verification), [ADR 0075](0075-reason-for-change-and-signature.md) (signatures), [ADR 0078](0078-records-switched-off-and-recalls.md) (recalls), [ADR 0085](0085-data-export-and-import.md) (the archives) |

## 1. Context

Today only an administrator removes an account (`DELETE /portal/api/users/<name>`), and only a server administrator
removes an organisation, and only one without users (`DELETE /portal/api/tenants/<id>`; its prefixes and records go back
to the operator). A person cannot leave on their own, and a company that stops using an installation has to ask its
operator. Privacy laws (LGPD, GDPR) give people the right to have their data erased, with exceptions for what a law or a
legitimate interest requires to keep — here, the audit trail of regulated records (ALCOA+, ADR 0026).

Three things make deletion more than a `delete_one`:

1. **What cannot be deleted by the portal.** The journal is sealed in hash chains and the portal's database user may
   only find and insert in it (ADR 0026 §2.5.2): its events, which name their authors, stay until their category's
   retention (ADR 0001 §3.5: sessions 180 days, records and administration kept for ever by default). The imported
   chains of ADR 0085 (`journal_imported`) likewise. The nightly backups keep everything for `RETENTION_DAYS` (14 by
   default), encrypted (ADR 0044).
2. **Records still printed on packs.** An organisation's records answer the codes on products already sold. Deleting
   them turns every scan into *not found*; a record under a recall (ADR 0078) would stop telling people to return the
   product.
3. **A mistake, or someone else's hand.** A session left open, or a stolen password, must not be enough to delete an
   organisation for good at once.

## 2. Who, and from where

1. **Any person, for their own account**, from *Options* → *Your data* → **Delete my account…**, below *Download my data*
   (ADR 0085 §7). Never in support access, never with an API key, never for someone else (administrators keep *Remove* in
   *Users*, unchanged but for §6.4).
2. **A server administrator** only while another enabled server administrator remains (the rule `users.lastAdmin`
   already kept by the removal). The operator's own codes, settings and chains are never deleted by this path.
3. **An organisation's last enabled administrator** (no other enabled administrator in the organisation) must choose:
   - **make someone else administrator first** (the dialog links to *Users*, and stops), or
   - **delete the organisation with the account**: every person in it, its records (§5), prefixes, domains, brands,
     forwarding rules, single sign-on, API keys, settings and request counts.

   Any other person deletes only their account.

## 3. The steps

1. **The dialog** (mock-ups 66 and 67) says what is deleted, what stays and for how long (§7), and offers the archives:
   *Download my data* and, for an organisation, *Export the organisation's data* (ADR 0085). For an organisation it gives
   the counts (people, records, records under a recall, domains, API keys) and the choice for the records (§5).
2. **Confirmation by the person**: the user name typed, the password and, with two-step verification, a code of the
   app (not a recovery code), checked as an electronic signature is (`signatures.sign()`, the sign-in throttle). An
   account that signs in by single sign-on only confirms with a single sign-on sign-in made within the last 15 minutes
   (the dialog sends the person to sign in again otherwise).
3. **Confirmation by e-mail**, when mail is on and the account has an address: a single-use link (purpose `delete`,
   24 hours, ADR 0004) to a page that shows what was asked and a button *Confirm the deletion*; nothing changes until it
   is pressed. Without mail or without an address, step 2 schedules it at once.
4. **Scheduled**: the account (and the organisation) is **closed** for the grace period (§4); a message says when it
   will be deleted and how to cancel it (mock-up 68).

## 4. The grace period

1. `PORTAL_DELETION_GRACE_DAYS`, default **30**, from 0 to 90 (0: deleted at the worker's next hourly round). The date
   is fixed when the deletion is scheduled and shown everywhere in the reader's time zone.
2. **A closed account**: its sessions end; the person may still sign in (password or single sign-on, second factor) and
   then sees only a page with the date, *Download my data*, **Cancel the deletion** and *Sign out* (mock-up 68). Every
   other route of the portal answers 403 `account.closing`. Single-use links already sent stop working; API keys keep
   working until the end (an integration is the organisation's).
3. **A closed organisation**: disabled as a server administrator's *Disable* does (its people's sessions end; they
   cannot sign in), except the administrator who asked, who signs in to the page of 2. Its **records keep answering
   scans** and its API keys keep working, so nothing on the packs changes before the end.
4. **Cancelling**: the person on that page; an organisation's administrator for an account of the organisation (*Users*
   shows *Deletion on <date>* with *Cancel the deletion*); a server administrator for any account and for an
   organisation (*Organisations*, mock-up 70). Everything returns as it was (the organisation enabled again unless it
   was disabled before). The person is told by e-mail.

## 5. Records still on packs

1. The administrator chooses, in the dialog: **delete the records** (the default), or **leave them to the
   installation**: the prefixes and their records pass to the operator, keep answering scans, and the server
   administrators decide later (delete them, or give them to another organisation, ADR 0002).
2. **Records under a recall in force always stay** (ADR 0078 §5: the notice must keep reaching people who hold the
   product), with the record of their key; their prefix passes to the operator. The dialog says how many.
3. Deleting the records is a worker job, a key at a time, each record journalled before the data entry API is called
   (ADR 0026 §2.1), with the reason *Organisation deleted* and the requester as author (`byOperator` false).
4. The server administrators are told by e-mail when an organisation is scheduled for deletion, with the choice made
   and the counts, so that an operator can cancel it during the grace period when it should not happen.

## 6. At the end of the grace period

The worker's hourly housekeeping (`deletion.due()`), one account or organisation at a time, under a lock.

1. **An account**: the user (with its second factor, preferences, single sign-on binding), its session records,
   single-use tokens, sign-in throttle entries, its archives and uploads (`export_files`), its jobs not finished; its
   pending changes awaiting approval withdrawn (ADR 0073 §4); the **API keys it created revoked** (the organisation's
   administrators were told when the deletion was scheduled). The journal records `account-delete` (category
   `admin`, by the person, the counts in `detail`). A last e-mail says it is done; the address is then forgotten.
2. **An organisation**: its records as §5 says, their `record_meta`; its domains and claims (their sites on the host
   are listed by `scripts/custom-domains.sh list` for removal, as today), brands, forwarding rules of its prefixes,
   single sign-on, API keys, request counts of its keys (`request_daily`), its alerts and their history, safety checks,
   link check budget, pending changes, jobs, archives, every person in it as 1, and the tenant. The journal records
   `tenant-remove` with the counts and the choice for the records. The server administrators are told.
3. **Not deleted** (§7): the journal's events, `journal_imported`, the backups, the request log's single requests (no
   person in them, and they expire with the installation's `logDays`, ADR 0006 §8), `api_requests` (expire by TTL).
4. **One clean-up for every removal**: an administrator's *Remove* in *Users* uses the same function for the person's
   sessions, tokens, archives, jobs and pending changes (today it leaves archives and jobs to expire), but keeps the
   API keys the person created: there the administrator decides.

## 7. What stays, and for how long

| Data | Kept | Why it cannot be deleted here |
|---|---|---|
| Journal events naming the person or the organisation | session events 180 days; record and administration events for ever, or `PORTAL_JOURNAL_RECORD_DAYS` / `PORTAL_JOURNAL_ADMIN_DAYS` | sealed, insert-only for the portal (ADR 0026); the audit trail of regulated records |
| `journal_imported` (ADR 0085 §5.5) | its events' `expiresAt` (the same retention) | the same |
| `record_meta` of records left to the installation | while the record exists | the record's authorship |
| Nightly backups | `RETENTION_DAYS` (14 by default), encrypted | written before the deletion; a restore brings the data back (§10) |
| The portal's container logs | as the host keeps them | outside the database |

The dialog, the e-mail and the default privacy notice (`privacy.default`, ADR 0017) say this in the reader's language.

## 8. Messages, events, routes

- **E-mail** (twelve languages, `mailtexts.py` and `mail_languages.json`; category `account`, which a person cannot
  switch off): `deletion-confirm` (the link), `deletion-scheduled` (the date, how to cancel), `deletion-cancelled`,
  `deletion-done`, `organisation-closing` (to the organisation's other people and to the server administrators, with the
  date and the choice for the records), `organisation-deleted` (to the server administrators).
- **Journal** (`admin`): `deletion-request`, `deletion-scheduled`, `deletion-cancel`, `account-delete`, and the existing
  `tenant-remove`.
- **Routes** under `/portal/api`: `GET /account/deletion` (what would be deleted, whether the person is the last
  administrator, the counts, the grace days), `POST /account/deletion` (`{username, password, code, organisation,
  records}`), `GET` and `POST /account/deletion/confirm` (the link's token), `DELETE /account/deletion` (the person
  cancels), `DELETE /users/<name>/deletion` and `DELETE /tenants/<id>/deletion` (administrators cancel).
- **Stored**: `users.deletion` `{requested, at, organisation, records}`, `tenants.deletion` `{at, by, records,
  wasDisabled}`; nothing new elsewhere.
- **Screens** (mock-ups 66 to 70): *Options* → *Your data* (66); the dialog for an organisation's last administrator
  (67); the closed account's page (68); *Users* with an account closing (69); *Organisations* with an organisation
  closing (70). Every text in the twelve languages.

## 9. Not taken

- **Deletion at once**, without a grace period: a stolen session could delete an organisation, and a company's records
  on packs would stop answering the same minute.
- **Rewriting or removing journal events** (pseudonymising the author): it breaks the chains by design (ADR 0026);
  retention is the way events leave, and an installation that must forget authors sooner shortens it.
- **Keeping the records always**, or **deleting them always**: the first keeps a departed company's data against its
  will; the second breaks packs and recalls. The administrator chooses; recalls always stay.
- **An organisation without administrators** left behind by its last one: no one could manage it but the operator.
- **E-mail confirmation only**: without mail the installation could not delete at all; the password is the first
  proof, the link a second where there is one.
- **Deleting through the tenant API**: an API key is not a person (ADR 0075 §3).

## 10. Residuals

- A backup restored after a deletion brings the account or organisation back; the operator deletes it again (the
  portal's log has a line `deletion:` for each, and the journal's `account-delete` / `tenant-remove` events stay).
- Copies outside the installation (archives the person or the organisation downloaded, e-mails already sent, the host's
  logs) are outside its reach.
- The domains' sites and certificates on the host are removed by hand, as for any domain removed (ADR 0009 §7).

## 11. Delivery

1. **An account**: the dialog and its checks, the e-mail link, the grace period with the closed account's page,
   cancelling (the person, administrators), the worker's deletion, the shared clean-up of §6.4; messages, events,
   routes, tests (the authorisation matrix, mutation checks).
2. **An organisation**: the last administrator's choice, the closed organisation, the records' choice and recalls, the
   job that deletes the records journalled, cancelling by server administrators, the messages to its people and to the
   server administrators, tests.
3. **The documents**: user guide, operator's guide (the grace period, backups, restores), privacy notice's default
   text, threat model, developer guide, CHANGELOG, `features.md`.

## 12. Delivery notes

Delivery 2 (session 99, code `bf46620`) made three choices the sections above left open:

1. **The closed organisation is not marked disabled.** §4.3 compares it with a server administrator's *Disable*, but a
   disabled organisation's API keys stop working (`app.tenant_blocked()`), which §4.3 does not want. The organisation
   keeps its own state instead: `tenants.deletion` `{at, requested, by, records}` (§8 said `{at, by, records,
   wasDisabled}`: with nothing disabled there is nothing to restore, and `requested` is kept as on the account).
   `tenant_blocked()` refuses its people but the one who asked, and ignores the closing for API keys. Its people's
   sessions end when it is closed, as on a *Disable*.
2. **A recall keeps its whole key.** §5.2 keeps "records under a recall in force, with the record of their key". The
   job keeps every record of a key that has any record under a recall in force (a product's, or a batch's): the
   notice, the key's own record and the other batches' records answer as they did, and the dialog's count of records
   that stay is the count of those keys' records. The key is read again just before it is deleted, so a recall
   started during the grace period, or during the job, keeps it too.
3. **The choice travels with the link.** The single-use link (`tokens.data`) carries `{organisation, records}`, so
   the confirmation does what the password confirmed. A link for the account alone is refused (409
   `deletion.lastAdmin`, the link kept) when its person has since become the organisation's last administrator.

The job (`organisation-delete`) is queued by the hourly housekeeping once the day has passed, one per organisation;
it ends quietly when the deletion was cancelled, checks for a cancellation between keys, and goes back to the queue
for 10 minutes when the resolver or the journal does not answer, the next run going on from the records left. Its
events are by the administrator who asked, with the reason *Organisation deleted*, in the organisation's trail.
