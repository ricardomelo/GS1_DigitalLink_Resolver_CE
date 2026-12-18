# The export format

The portal exports an organisation's data, and a person's own, as one ZIP file in a documented format: the *GS1
Digital Link Resolver Suite export*, version 1 ([ADR 0085](adr/0085-data-export-and-import.md)). This page describes
that format for anyone who reads or writes such an archive: another installation of the Suite, a script that checks an
archive before it is imported, a migration to other software. A JSON Schema describes each file
(`portal/export_schema/v1/`); the portal writes the archives with `portal/datatransfer.py`, and
`dev-tests/portal/test_data_export.py` checks every file it writes against its schema.

## 1. The archive

| | |
|---|---|
| Container | a ZIP file (deflate), named `<organisation or user>-<date>.gs1suite.zip` |
| Text | UTF-8, every file; JSON objects, most files *JSON Lines* (one object per line, each line ending in a newline; an empty file has no line) |
| Dates | ISO 8601 in UTC with a `Z`: `2026-12-15T12:23:50Z`; the journal's events keep their milliseconds (`2026-12-15T12:23:50.391Z`, §4) |
| Manifest | `manifest.json`, the last entry of the ZIP: the format, its version and every other file's lines, bytes and SHA-256 |
| Secrets | none, ever (§5) |

Two kinds of archive share the format:

| Kind | Made by | Holds | Imported |
|---|---|---|---|
| `organisation` | its administrators, or a server administrator (support access) | everything the organisation owns (§3); for the operator's codes, the installation's own | yes, by a server administrator, through a preview (delivery 2 of ADR 0085) |
| `account` | the person alone | what the installation keeps about that person (§6) | no: a copy for the person |

## 2. The manifest

`manifest.json` (schema `manifest.schema.json`):

| Field | Content |
|---|---|
| `format` | `gs1-resolver-suite-export` |
| `version` | `1`. A reader refuses a version later than the ones it knows, and ignores fields it does not know |
| `kind` | `organisation` or `account` |
| `madeAt`, `madeBy` | when, and by which user name |
| `suiteVersion` | the Suite's version that wrote it (as its *About* page shows it), or null |
| `installation` | the host name of the source installation's resolver, or null |
| `organisation` | `{id, name}`: the organisation's id in the source installation (`operator` for the operator's codes) and its name |
| `account` | `{username}` (an account's archive) |
| `files` | one entry per other file of the ZIP: `name`, `bytes`, `sha256` (hexadecimal) and, for a JSON Lines file, `lines` |

A reader checks, before anything else, that the ZIP holds a manifest of this format and a version it knows, that every
listed file is in the ZIP, and that each one's SHA-256 and number of lines are the manifest's. Anyone can check an
archive the same way with ordinary tools:

```
unzip -p acme-foods-2026-12-15.gs1suite.zip records.jsonl | sha256sum
```

## 3. An organisation's archive

| File | One line (or the file) is | Schema |
|---|---|---|
| `organisation.json` | the organisation: `id`, `operator`, `name`, `prefixes`, `disabled`, `created`, `createdBy`; `details` (`values`: legal name, GLN, registration, address, contact, website, `published`; `updated`, `updatedBy`); `requestLogDays`; `timeZone` (its own IANA time zone, `null` for the installation's; ADR 0087); `exportLimits`; `strictMode`, `safetyChecks`, `targetHosts`, `secondFactorRequired`, `approvalRequired`, `reasonRequired`, `signatureRequired`, each with the value and who set it when | `organisation.schema.json` |
| `records.jsonl` | one record (a key and one qualifier set) as the data entry API returns it — `anchor`, `qualifiers`, `informativeQualifiers`, `itemDescription`, `defaultLinktype`, `links` (with their validity dates), `switchedOff`, `recall` — and its `revision` (ADR 0058), for every key of the organisation's prefixes | `records.schema.json` |
| `record-meta.jsonl` | who made and last changed a record through the portal, and when: `anchor`, `qpath`, `createdAt`, `createdBy`, `updatedAt`, `updatedBy` | `record-meta.schema.json` |
| `users.jsonl` | a user of the organisation: `username`, `email`, `role`, `prefixes`, `language`, `notify`, `disabled`, `created`, `lastLogin` | `users.schema.json` |
| `domains.jsonl` | a domain of its QR codes, or a claim of one: `name`, `mode`, `stem`, `defaultFor`, `verified`, `created`, `createdBy` | `domains.schema.json` |
| `brands.jsonl`, `brands/` | a brand of the item's page: `prefix` (`*` for the installation's default, in the operator's archive), `name`, `colour`, `accent`, `verified`, `updated`, `updatedBy`, and `logo` `{file, type, width, height}` naming its image in `brands/` (`brands/<prefix>.png`, `.jpg` or `.webp`; `brands/default.<ext>` for `*`) | `brands.schema.json` |
| `forwarding.jsonl` | a forwarding rule of one of its prefixes: `prefix`, `target`, `mode`, `enabled`, `note`, who made and changed it when | `forwarding.schema.json` |
| `sso.json` | its single sign-on configuration — `issuer`, `clientId`, `domains`, `enabled`, `passwordOff`, `emailVerifiedOptional`, `updated`, `updatedBy` — or `null` without one | `sso.schema.json` |
| `api-keys.jsonl` | an API key: `id`, `name`, `scopes`, `prefixes`, `created`, `createdBy`, `expiresAt`, `lastUsed`, `revoked`, `revokedBy`, `addresses` | `api-keys.schema.json` |
| `request-counts.jsonl` | one day's counts of one key's requests (`request_daily`): `day`, `ai`, `v`, `cp`, `total`, `automated`, `ms`, `msMax` and the day's counts per outcome, device, form, browser, country, language, link type and place | `request-counts.schema.json` |
| `journal.jsonl` | an event of its journal's chains, sealed (§4) | `journal.schema.json` |
| `journal-heads.jsonl` | each chain's head: `chain`, `seq`, `hash`, `at` | `journal-heads.schema.json` |

What belongs to an organisation is decided as in the portal: a record, a brand and a forwarding rule by the
organisation's prefixes (ADR 0002), a user, a domain, an API key and a single sign-on configuration by their
organisation; the operator's archive holds what no organisation holds.

## 4. The journal

The journal's events travel with their seals (ADR 0026): `chain` (`<organisation id or operator>/<category>`), `seq`,
`prev` (the previous event's hash in its chain), `hash` (SHA-256 of the event's canonical JSON), `kid` and `mac`
(HMAC-SHA-256 of the hash with the installation's journal key, when it has one). Every other field is the event as it
was sealed: `at`, `user`, `action`, `category`, `tenant`, `byOperator`, `anchor`, `qpath`, `doc`, `detail`, `reason`,
`signatures`, `ref`. Dates keep their milliseconds, as the seal hashed them.

So each chain can be checked from the archive alone: the hash of every event is the SHA-256 of its fields but `hash`
and `mac`, written as JSON with sorted keys, no spaces (`","` and `":"`) and characters not escaped; each event's `prev`
is the previous event's `hash`, and the sequence numbers follow one another. A chain may start after its first event
(the installation's retention removes a chain's beginning); `journal-heads.jsonl` gives each chain's last number and
hash at the time of the export. The `mac` cannot be checked without the source installation's key.

## 5. What never leaves

No archive holds: password hashes, second factors (their secrets and recovery codes), sessions' identifiers,
invitation and recovery tokens, API keys or their hashes, the single sign-on client secret, the proof tokens of domains
and of single sign-on domains, or single requests of the request log (only the daily counts). The portal writes each
file from an allow-list of fields, never a stored document as it is, so a field added to the portal later stays out of
the archives until this page and the schemas list it.

## 6. An account's archive

| File | One line (or the file) is | Schema |
|---|---|---|
| `profile.json` | the person: `username`, `email`, `role`, `prefixes`, `language`, `notify`, `disabled`, `created`, `lastLogin`, `organisation` `{id, name}` or null, `secondFactor` (on or off), `singleSignOn` (bound to a provider or not) | `profile.schema.json` |
| `sessions.jsonl` | an open session: `via`, `browser`, `system`, `created`, `seen` | `sessions.schema.json` |
| `api-keys.jsonl` | an API key the person created, as in §3 | `api-keys.schema.json` |
| `journal.jsonl` | an event the person made, as the audit trail shows it: `at`, `user`, `action`, `tenant`, `byOperator`, `anchor`, `qpath`, `detail`, `reason`, `signatures` (no record's content, no seal) | `account-journal.schema.json` |

## 7. Reading an archive

What the Suite checks before it imports an archive (ADR 0085 §5.2), and what another reader should check too:

- the archive is a ZIP of at most the reader's limit (the Suite's `PORTAL_IMPORT_MAX_MB`, 50 MB by default), with at
  most 50,000 entries, each a relative path inside the archive (no `..`, no drive, no backslash, never twice), none
  expanding more than 100 times once larger than 64 kB;
- `manifest.json` names the format `gs1-resolver-suite-export` and a version the reader knows; every file it lists is
  there, with the SHA-256 and, for JSON Lines, the number of lines it gives; an organisation's archive lists every file
  of §3 and no other (logos under `brands/`);
- every file holds to its JSON Schema (a JSON Lines file line by line); the schemas refuse the fields of secrets
  (`hash`, `token`, `totp`…), so an archive that carries one is refused;
- the journal's chains are checked from their own hashes (§4); the HMAC (`mac`) can only be checked with the source's
  key, which never leaves it.

The Suite then previews and imports it as ADR 0085 §5 and §13 describe; an account's archive is a copy for its person
and is not imported.

## 8. Versions

Version 1 is the first. A later version adds fields freely (a reader of version 1 ignores them); a change that a
reader of version 1 would misread (a field renamed, a meaning changed, a file removed) makes the next version, with its
schemas in `portal/export_schema/v<n>/` and this page describing both.
