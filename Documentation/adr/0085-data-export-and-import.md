# ADR 0085 — Export and import of an account's and an organisation's data

| | |
|---|---|
| Status | **Decided** (15 December 2026); three deliveries (§10): 1 **delivered** (session 96, code `15559f9`), 2 and 3 to come |
| Backlog item | 11.1, *Export and import of an account's and an organisation's data* |
| Decided by | the owner's item of 27 November 2026 and standing decision of 7 December 2026 (the recommended option on every question); mock-ups 62 to 65 (Drive folder *Mock-ups 11.1 data export and import (session 95)*, with the script that drew them on the real portal) taken as approved: (1) two archives — **an organisation's** (everything it owns, for a move to another installation or a restore into this one) and **an account's** (a person's own data, a copy for them, not imported); (2) one documented format: a ZIP of JSON Lines files with a manifest naming its format, version, contents and their SHA-256, described in `Documentation/export-format.md` with a JSON Schema per file; (3) **no secret ever leaves**: password hashes, second factors, API keys' hashes, sessions, single-use tokens, the single sign-on client secret, domain proof tokens; (4) an organisation's archive is made by its administrators or a server administrator (support access, recorded and told to its administrators), an account's by the person alone; (5) **import by server administrators only**, always through a preview, into a new organisation or into an existing one; it **adds, and never overwrites** unless the administrator chooses to replace records that differ; every value passes the checks it would pass when typed; (6) users arrive without a password (an invitation or a link to set one), API keys and the single sign-on secret are made again, domains are proved again; (7) the journal travels with the organisation as a **read-only archive chain**, verifiable but never merged into the live one. Not taken: §9 |
| Related | [ADR 0002](0002-tenants.md) (organisations), [ADR 0012](0012-single-sign-on.md) §8 (limits on exports), [ADR 0026](0026-journal-integrity.md) (the journal's chains and seals), [ADR 0035](0035-domain-claims-and-lapsed-proofs.md) (domain proofs), [ADR 0044](0044-encrypted-backups-and-sealed-secrets.md) (sealed secrets), [ADR 0058](0058-record-revision.md) (revisions), [ADR 0079](0079-organisation-details.md) (an organisation's details) |

## 1. Context

An organisation's data lives in several places: its records in the data entry API's store, their authorship in
`record_meta`, its settings on its tenant, its users, domains, brands, forwarding rules, allowed target hosts, single
sign-on, API keys, its daily request counts and its chains of the journal. Today the only way to take it elsewhere is
the whole installation's backup, which holds every other organisation too; the spreadsheet export carries records only.
An organisation moving to another installation, or one restored after a mistake, needs its own copy; a person needs a
copy of what the installation keeps about them (privacy laws call it portability).

## 2. The two archives

| | An organisation's archive | An account's archive |
|---|---|---|
| Made by | its administrators; a server administrator for any organisation (support access, §6) or for the operator's own codes | the person alone, from *Options* |
| Holds | §3 | the profile (user name, e-mail, role, prefixes, language, notifications chosen, created, last sign-in, second factor on or off), the sessions' list (browser, system, start, last seen), the API keys the person created (names, scopes, dates), and the journal's events the person made |
| Imported | yes, by a server administrator (§5) | no: a copy for the person |

## 3. What an organisation's archive holds

| File | Content | Left out |
|---|---|---|
| `manifest.json` | format `gs1-resolver-suite-export`, version 1, kind, made at, by whom, the Suite's version, the source installation's name, the organisation's id and name, each file's lines and SHA-256 | — |
| `organisation.json` | name, prefixes, details (ADR 0079), request log days, export limits, the strict mode, safety checks' settings, allowed target hosts, second factor required | internal markers |
| `records.jsonl` | every record of its prefixes, as the data entry API returns it, with its revision | — |
| `record-meta.jsonl` | who made and changed each record, and when | — |
| `users.jsonl` | user name, e-mail, role, prefixes, language, notifications, disabled, created, last sign-in | password hashes, second factors, sessions, tokens |
| `domains.jsonl` | name, mode, stem, default prefixes | proof tokens, proof times |
| `brands.jsonl`, `brands/` | each brand's name, colours, verified mark; its logo as a file | — |
| `forwarding.jsonl` | the rules of its prefixes | the installation's resolver of last resort |
| `sso.json` | issuer, client id, domains, options | the client secret |
| `api-keys.jsonl` | id, name, scopes, prefixes, created, expires, revoked | the hash |
| `request-counts.jsonl` | the daily counts of its keys (`request_daily`) | single requests (`resolver_log`) |
| `journal.jsonl`, `journal-heads.jsonl` | its chains' events with their hashes and seals | other organisations' chains |

Everything is UTF-8 JSON, one object per line; dates in ISO 8601 UTC. The archive is written by the job worker (an
organisation may hold many thousands of records), kept on the server for 24 hours for the person who asked for it, and
downloaded from a link in the screen and in the e-mail that says it is ready.

## 4. The format

`Documentation/export-format.md` describes every file and field; `portal/export_schema/` holds a JSON Schema per file
and version. A reader of version 1 refuses a later major version and ignores fields it does not know. The manifest's
SHA-256 of each file lets anyone check an archive before importing it.

## 5. Import

1. **Who**: server administrators, from *Organisations* → *Import an organisation…*. An organisation's administrators may
   not: prefixes, users' names and domains are the installation's to give.
2. **Checks before anything**: the archive at most `PORTAL_IMPORT_MAX_MB` (50 MB); at most 50,000 entries, none outside
   the archive's root, none expanding more than 100 times (zip bombs); the manifest's format, version and SHA-256 of
   every file; each line against its schema.
3. **Preview**, nothing written: into a new organisation (its name, prefixes not owned by another) or into an existing
   one (its prefixes must hold the archive's); per file, what would be added, what is already identical, what differs,
   what is refused and why (a prefix owned elsewhere, a user name taken, a target the rules refuse, a logo refused).
4. **Apply**, as a job with progress: records added through the data entry API with `If-None-Match`; records that differ
   kept as they are, unless *replace the records that differ* was chosen (then written with `If-Match` on the revision
   the preview read, so a record changed meanwhile is not overwritten); every record through the same checks as the
   editor (the target rule, the data attributes); users created without a password, invited by e-mail when mail is on,
   else listed for a link; domains as claims to prove again; brands, forwarding rules, settings as typed; the single sign-on
   configuration switched off until its secret is entered; API keys not created (listed for the organisation to make
   new ones); request counts added for the days absent here.
5. **The journal**: the archive's chains imported as `imported:<source>/<tenant>/<category>`, read-only, verifiable from
   their own hashes, shown in *Audit trail* under their origin; the live chain records the import itself (who, from
   which archive, what was added, refused, replaced) with the reason for change asked as for a spreadsheet import.

## 6. Who may export, and what it tells

- An organisation's export is a journal event; one made by a server administrator is support access and is told to the
  organisation's administrators by e-mail, as support access is today.
- The export limits of ADR 0012 §8 do not apply (it is an administrators' operation, not a reader's or an API key's); one
  export at a time per organisation.
- An account's export is the person's own; it is a journal event in the person's chain.

## 7. Screens (mock-ups 62 to 65)

- *Options* → **Your data**: *Download my data* (the account's archive).
- The organisation's page → a new tab **Export everything** (its *Details* tab keeps its name): *Export the organisation's
  data*, the last exports (by whom, when, size, the link while it lasts).
- *Organisations* → **Import an organisation…**: the file, the target (new or existing), the preview, *Apply*.

Every text in the twelve languages.

## 8. Tests

The archive's round trip: an organisation exported, imported into an empty installation and into itself, every file
compared; secrets absent from every byte; refusals (a later version, a wrong SHA-256, a zip bomb, a path outside the
archive, a prefix owned elsewhere, a taken user name, a refused target); the preview's numbers equal to what *Apply*
does; the journal's imported chain verifiable and the live chain's import event; the screens in Chromium; the
authorisation matrix's rows for the new routes. Each check proved able to fail.

## 9. Not taken

- **Importing an account's archive**: a person is imported with their organisation; an account alone would need a
  decision on prefixes and roles that belongs to an organisation's administrator.
- **Organisation administrators importing**: prefixes, user names and domains are the installation's to give.
- **Encrypting the archive**: it is downloaded over HTTPS by an administrator; an encrypted copy (age, as the backups)
  may follow if an organisation asks.
- **Raw request-log events**: the daily counts carry the statistics; single requests stay where they were made.
- **The tenant API**: an export by API key, later, if organisations ask.

## 10. Delivery

1. The format and the two exports: `portal/datatransfer.py`, the job, the routes, the *Export everything* tab and *Your data*, the
   format's document and schemas, tests.
2. The import: checks, preview, apply, the journal's imported chains, the *Import an organisation…* dialog, tests.
3. The documents: user guide, operator's guide, developer guide, threat model, CHANGELOG, `features.md`.

## 11. Residuals

- Users imported need a link or an invitation before they can sign in.
- Domains imported need their proof again, and their sites and certificates on the new installation.

## 12. Delivery 1 (session 96, code `15559f9`)

As decided, with these details settled in the code:

- **Where an archive waits.** In the portal's database, collection `export_files`, in chunks of 4 MB under a TTL index
  of 24 hours, so that every replica of the portal can hand it out without a shared volume; the date is checked on
  reading too (MongoDB's TTL monitor runs about once a minute). The export's job keeps its row 30 days, so the tab lists
  expired exports as such (mock-up 62).
- **An account's archive** is small and made at once by `POST /portal/api/account/export`, without a job.
- **E-mail.** `data-export-ready` to who asked is of the category *account* (always sent: the person asked for it);
  `data-export-support` to the organisation's administrators is an alert, as `support-open`.
- **Allow-lists.** Every file is written from listed fields (`datatransfer.py`), never from a stored document as it is:
  a field added later stays out until the format lists it. The development test looks for every secret in every byte.
- **The reader** of version 1 (`read_manifest()`, `check_chain()`) is in place for delivery 2: not an archive, a later
  version, a missing file and a wrong SHA-256 are refused; the journal's hashes and links checked from the archive alone.

