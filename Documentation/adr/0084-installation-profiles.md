# ADR 0084 — Two installations: the resolver alone (core) or the whole Suite (full)

| | |
|---|---|
| Status | **Decided** (15 December 2026); one delivery in two steps (§9) |
| Backlog item | 8.3, *Two installations: the resolver alone, or the whole Suite* |
| Decided by | the owner (15 December 2026): **installation profiles in one repository, not separate projects**; and the standing decision of 7 December 2026 (the recommended option on every other question): (1) two profiles, `full` (the default, everything as today) and `core` (what the official project has: the resolver, the data entry API, the proxy and the database, with this fork's changes to them); (2) `docker-compose.yml` stays the whole Suite; `core` is an override, `docker-compose.core.yml`, named by one line of `.env`, `COMPOSE_FILE`, so `docker compose` commands need no `-f` and no installation changes by itself on an update; the override gives the services `SUITE_PROFILE=core`; (3) the one-shot `portal-db-init` stays in both, making in `core` only the users of the resolver and the data entry API; (4) in `core` the proxy answers 404 under `/portal`, the home page leaves out the portal, and the request log is off unless the operator sets `RESOLVER_LOG_DAYS`; (5) the installer asks which profile, `full` first; (6) a change of profile is a change of `.env` and a `docker compose up -d --remove-orphans`, with no data lost. Not taken: §8 |
| Related | [ADR 0030](0030-least-privilege-services.md) (each service's own database user), [ADR 0006](0006-resolver-request-log.md) (the request log), [ADR 0021](0021-data-entry-api-closed.md) (the data entry API behind the proxy), [ADR 0057](0057-portal-own-host-name.md) (where the portal answers), [ADR 0083](0083-official-postgresql-backend.md) (the records in PostgreSQL, another override) |

## 1. Context

The Suite began as the official resolver with a portal beside it, and grew a home page, a request log, monitoring,
forwarding, organisations' domains and more, all in one `docker-compose.yml`. Some operators want only what the official
project offers — a conformant resolver fed through the data entry API by systems of their own — with this fork's
corrections and hardening, but without the portal, its worker, its database user, its secrets and its routes. The same
split helps the contribution to the official project (backlog item 8.4): `core` is the part that maps onto the official
repository.

The resolver already reads the portal's settings (domains, forwarding, the strict mode, brands, appearance, the request
log's retention) as optional: when none are stored it answers with the defaults and keeps answering.

## 2. The profiles

| | `full` (default) | `core` |
|---|---|---|
| database-service (MongoDB) | yes | yes |
| portal-db-init (one-shot) | the users of the portal, the resolver and the data entry API; the journal's upkeep | the users of the resolver and the data entry API only |
| data-entry-service, web-service | yes | yes |
| frontend-proxy-service | resolver, `/api`, `/swaggerui`, home page, `/portal` | resolver, `/api`, `/swaggerui`, home page; `/portal` answers 404 |
| portal-service, portal-worker | yes | no |
| request log (`resolver_log`) | on (90 days, then the portal's setting) | off unless `RESOLVER_LOG_DAYS` is set: nothing reads it |
| monitoring and alerts by e-mail | the portal's worker | none: the operator's own (the health of each container, `/.well-known/gs1resolver`) |

PostgreSQL for the records (ADR 0083) combines with either: `COMPOSE_FILE` lists `docker-compose.postgres.yml` too.

## 3. How `core` is selected

1. `docker-compose.core.yml` gives `portal-service` and `portal-worker` the Compose profile `full`, which no command
   activates, so they are neither built nor started; it replaces the proxy's `depends_on` with the resolver and the data
   entry API (`!override`), passes `SUITE_PROFILE=core` to the proxy, to `portal-db-init` and to `web-service` (whose
   pages then link no privacy notice of a portal), and gives `web-service` the request log's `core` default
   (`RESOLVER_LOG_DAYS` 0 unless `.env` sets it).
2. `.env` holds one line, `COMPOSE_FILE=docker-compose.yml:docker-compose.core.yml`. Compose reads `COMPOSE_FILE` from
   `.env`, so `docker compose up -d --build`, the scripts and the guides' commands work unchanged; the scripts know the
   profile from that line. `SUITE_PROFILE` is not written to `.env`: the override gives it to the services, so the two
   cannot disagree (every service reads `.env` too, and `SUITE_PROFILE=core` there without the override would close the
   proxy to a portal that runs).
3. Without these settings an installation is `full`, as every installation is today. Compose profiles in
   `docker-compose.yml` itself were not chosen: an existing `.env` without `COMPOSE_PROFILES` would lose its portal at
   the next update.
4. A service reads the setting it is given (`full` or `core`); any other value is read as `full`, with a warning, so a
   typing error never takes the resolver down.

## 4. The proxy and the home page

- In `core`, `api-access.sh` writes a rule that answers 404 to `/portal` and every path under it, before the portal's
  locations; the proxy no longer waits for the portal.
- The home page stays (it is the resolver's front page, with the description file and the operator), and reads
  `/home/suite.json`, written by `api-access.sh`: with `"portal": false` it leaves out the portal's menu entry and card
  and does not ask the portal for the installation's appearance.

## 5. The database users

`portal-db-init` keeps the resolver's role as it is (the records, the portal's settings it may read, the request log),
so a later change to `full` needs nothing more than the portal's user, which `portal-db-init` then makes. In `core` it
neither makes the portal's user nor touches the journal, and does not require the portal's settings (`PORTAL_DB_*`,
`PORTAL_*_KEY`). The installer still generates every secret, so a change to `full` is a change of profile only.

## 6. The scripts

- `install.sh` asks *Installation: the whole Suite (full) or the resolver alone (core)*, `full` first (`INSTALL_PROFILE`
  without questions); in `core` it asks nothing about the portal's first user, mail or the location of scans, writes
  `COMPOSE_FILE` (keeping other overrides it lists, such as PostgreSQL's), and checks `/.well-known/gs1resolver` and a resolution through the proxy instead of `/portal/healthz`.
- `resolver-backup.sh` and `restore-rehearsal.sh` copy the databases in both; in `core` the backup does not record its
  run in the portal's database, and the rehearsal does not look for the portal's users.
- `rotate-secrets.sh` rotates the services' passwords and the data entry API's token in both; the portal's secrets
  only in `full`.
- `upgrade-from-official.sh` offers `core` as the closest to the installation it upgrades, `full` first as today.

## 7. Tests

A new program, `dev-tests/install/test_profiles.py`, without Docker: `docker compose config` of both profiles (the
services each starts, the proxy's dependencies, the settings each service receives, the override found through
`COMPOSE_FILE`), `api-access.sh` in `core` (the 404 rule, `suite.json`), `db_init.py` in `core` on mongomock (the two
users, no portal user, no journal), the resolver without any portal setting stored (it answers, with the defaults), and
the installer without questions in `core` (`.env`'s settings, no portal question). The home page's program checks
the page in `core` through the real nginx (`/portal` 404, no portal entry). Each check is proved able to fail.

## 8. Not taken

- **Separate projects or repositories** for the core and the Suite (the owner, 15 December 2026): two histories, two
  releases and two CI to keep in step for one product.
- **Compose profiles in `docker-compose.yml`** (§3.3): existing installations would lose their portal on update.
- **A database initialiser of its own for `core`**: `portal-db-init` already holds the least-privilege rules and their
  tests; a second copy would drift.
- **A core without the home page**: the home page is the resolver's front page (the description file, the operator,
  the languages).
- **PostgreSQL in the installer** stays a residual of ADR 0083.

## 9. Delivery

1. The profiles: `docker-compose.core.yml`, `SUITE_PROFILE` in the services that need it (`portal-db-init`,
   `api-access.sh`, the home page), the request log's default in `core`, `test_profiles.py` and the home page's checks.
2. The scripts: the installer's question, the backup, the rotation, the upgrade from the official project; then the
   documents (README, operator's and developer's guides, threat model, CHANGELOG, `features.md`) and a test plan.

## 10. Consequences

- An operator can run the resolver as the official project does, with this fork's corrections, a smaller attack
  surface and fewer secrets, and add the portal later without moving data.
- The CI checks both profiles' composition on every push; the browser tests stay on `full`.

## 11. Residuals

- `core` has no monitoring or alerts of its own: the operator's monitoring watches the containers and the resolver.
- The portal's image is still built in `core`, for `portal-db-init`.
