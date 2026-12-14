# ADR 0083 — Keeping in step with the official project: its PostgreSQL back end

| | |
|---|---|
| Status | **Decided** (14 December 2026); one delivery (§8) |
| Backlog item | 8.2, *Keeping in step with the official project* |
| Decided by | the owner's question of 14 December 2026 (whether the official project's new pull requests must be brought in before this fork's pull request) and standing decision of 7 December 2026 (the recommended option on every question): (1) the official `master` (`46df062`, 10 December 2026) is **brought into** `gs1br/develop` as one commit — its changes since `bf885fd`, never a rebase nor pull request by pull request — and **merged** into `upstream` (§2); (2) its **back-end split** is adopted as it is (`DB_BACKEND`, `db_init.py`, the `*_db_mongo.py`, `*_db_postgres.py` and `*_db_ids.py` modules), and this fork's changes to the database code are **carried into the new modules** (§3); (3) in the Suite, **PostgreSQL may hold the records** (the data entry API's and the resolver's `gs1resolver` documents); **MongoDB stays required** for everything else (the portal, its settings the resolver reads, the request log); the installer keeps MongoDB only; (4) `docker-compose.postgres.yml` becomes an **override** of `docker-compose.yml` for the Suite; (5) a development test program runs the real data entry and resolver code **against a real PostgreSQL** (the CI with a PostgreSQL service, locally when one is installed); (6) a release then merges into `upstream`, which brings pull request #134 up to date. Not taken: §7 |
| Related | [ADR 0030](0030-least-privilege-services.md) (the services' own database users), [ADR 0049](0049-data-entry-anchors.md) (document ids), [ADR 0050](0050-error-answers.md) (error answers), [ADR 0051](0051-records-unavailable.md) (records unavailable), [ADR 0052](0052-database-time-budget.md) (the time budget), [ADR 0021](0021-data-entry-api-closed.md) |

## 1. Context

The fork's `upstream` branch, offered to the official project as pull request #134, was made from the official `master`
of 29 March 2026 (`bf885fd`). Since then the official project merged five pull requests: #106 (the query string
appended with `&` when the target has one), #129, #131 and #132 (dependabot: werkzeug 3.1.9, pymongo 4.18.3) and #133
(PostgreSQL as an alternative store of the records). The first four are already so in this fork (`_append_query()`,
werkzeug 3.1.9, pymongo 4.19.0). #133 split the data entry API's and the resolver's database code by back end, the very
files this fork changed most; a trial merge conflicts in ten files, so #134 can no longer be merged as it is.

## 2. Bringing the official changes in

1. `gs1br/develop` and the official `master` have no common history (this fork's branch began from a copy), so
   `git merge` refuses them. The official changes since `bf885fd`, the commit `upstream` was made from, come in as one
   commit (`git diff bf885fd 46df062` applied with a three-way merge), whose message names the official pull requests
   and the commit `46df062`.
2. `upstream` does share the official history: after the release, the official `master` is **merged** into it (a merge
   commit, never a rebase), then the release tag, as after every release. The next official changes then merge
   into a common base there.
3. Conflicts are resolved by keeping this fork's behaviour and the official structure: what this fork changed in
   `data_entry_db.py` and `web_db.py` moves into `data_entry_db_mongo.py` and `web_db_mongo.py`; `__init__.py` of
   each service initialises the database through `db_init.py` and this fork's own connection (ADR 0030); the README and
   `.env.example` keep this fork's text and gain the official PostgreSQL settings; `.github/copilot-instructions.md`
   takes the official text, with this fork's own lines on the database users and the override file.
4. The official unit tests (`data_entry_server/tests`, `web_server/tests`) and their workflow come with the merge and
   run in this fork's CI as in the official one, their workflow pinned as every workflow here (actions by commit,
   the image by digest, read-only permissions; ADR 0033). Where an official test asserted the behaviour this fork
   changed on purpose (ids with every slash replaced, the driver's message in the error text), the test follows this
   fork's behaviour, with a comment naming the finding.

## 3. This fork's changes, in both back ends

| Change | MongoDB | PostgreSQL |
|---|---|---|
| Document ids: only the slash right after the AI's digits becomes `_` (finding U-004, ADR 0049) | `*_db_ids.py`, shared | the same |
| Errors: the exception to the log, a fixed text to the caller (finding U-006, ADR 0050) | kept | `psycopg.Error` handled the same way |
| Records unavailable: a failed read answers 500, the resolver 503 with `Retry-After` (ADR 0051) | kept | the same (a pool timeout or a lost connection is a failed read) |
| The time budget of a request (ADR 0052) | `pymongo.timeout()` | a connection waited for at most the budget, each statement limited to it (`statement_timeout`) |
| The services' own users (ADR 0030) | kept: `RESOLVER_DB_*`, `DATA_ENTRY_DB_*` | `DATABASE_URL` as the official project names it; the operator gives each service a user with only what it needs (the resolver reads; the data entry API reads and writes); the resolver no longer creates the table |
| Example secrets refused at start-up ([ADR 0021](0021-data-entry-api-closed.md) §2.7, [ADR 0062](0062-example-secrets-watched.md)) | kept | `DATABASE_URL` with `.env.example`'s password refused outside development |

The resolver in the Suite always connects to MongoDB as well: the portal's settings it reads (domains, forwarding, the
strict mode, brands, appearance) and the request log live there, whatever `DB_BACKEND` says.

## 4. Support in the Suite

- **Supported**: `DB_BACKEND=postgres` on `web-service` and `data-entry-service` with `DATABASE_URL`, the records in
  PostgreSQL; the portal works unchanged (it writes records through the data entry API).
- **Not offered by the installer**: `scripts/install.sh` keeps MongoDB; a PostgreSQL deployment is made by hand with
  `docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d`, described in the operator's guide.
- **Backups**: the backup scripts copy MongoDB; a PostgreSQL store is backed up with `pg_dump` by the operator (the
  guide gives the command). Moving records: the official `migrate_mongo_to_postgres.py`.

## 5. `docker-compose.postgres.yml`

The official file is a whole stack without the portal. In the Suite it becomes an override: a `postgres-service`, and
`DB_BACKEND=postgres` with `DATABASE_URL` for `web-service` and `data-entry-service`; MongoDB and the portal stay as
`docker-compose.yml` defines them. A deliberate change of the official file, recorded in the CHANGELOG.

## 6. Tests

`dev-tests/resolver/test_postgres_backend.py` (group `database`, with the portal's MongoDB program): the real data entry
code writes records through the PostgreSQL back end, the real resolver code reads them and answers (redirect, batch,
linkset, 404); ids with `_` and `/`, the guarded write (409 on a stale record), the fixed error text, 503 within the
time budget when the database cannot be reached, `statement_timeout`, the read-only resolver, the example password
refused. It runs in the CI's *database* job, which has a PostgreSQL service, and locally when `DEV_TESTS_POSTGRES_URL`
names a server; without one it says so and checks nothing, as `test_store_mongodb.py` does.

## 7. Not taken

- **Pull request by pull request**: #106 and the dependency updates are already in this fork; only #133 changes code.
- **Rebasing this fork on the official `master`**: pushed commits are never rewritten, and #134 follows a branch.
- **The portal on PostgreSQL**: its data model (users, journal, request log, jobs) is MongoDB's; a large item of its own.
- **PostgreSQL in the installer**: once the back end has run in production somewhere.

## 8. Delivery

One delivery: the commit with the official changes, the conflicts resolved and this fork's changes carried (§3), the override file, the
requirements with their hashes (psycopg and psycopg-pool, LGPL-3.0, in the third-party list), the test program and its
CI job, the threat model (a second possible store of the records), the operator's and developer's guides, the
CHANGELOG, `features.md`, the inventory; then a release and the merge of its tag into `upstream`.

## 9. Consequences

- #134 can be merged again once `upstream` has merged the official `master`; the next official changes merge there.
- An operator may keep the records in PostgreSQL; the Suite still needs MongoDB.

## 10. Residuals

- A PostgreSQL store is not set up by the installer nor copied by the backup scripts.
- The least-privilege users of PostgreSQL are the operator's to create; the guide says which rights each service needs.
