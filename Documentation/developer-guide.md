# Developer guide

How the GS1 Digital Link Resolver Suite CE is built: the services, every source file written or
changed by the fork, the portal's API and data files, the tests, and how to extend it. Read it together
with the docstrings in the code, which describe each function, and with the
[extensions documentation](extensions/README.md), which records the detailed rules and design decisions.

For installation and configuration see the [README](../README.md); for using the portal, the
[user guide](portal-user-guide.md).

## Contents

1. [Architecture](#1-architecture)
2. [Repository layout](#2-repository-layout)
3. [Services and configuration](#3-services-and-configuration)
4. [Request flows](#4-request-flows)
5. [Portal back end (`portal/`)](#5-portal-back-end-portal)
6. [Portal front end (`portal/static/`)](#6-portal-front-end-portalstatic)
7. [Portal API](#7-portal-api)
8. [Portal data files](#8-portal-data-files)
9. [Changes to the resolver (`web_server/`)](#9-changes-to-the-resolver-web_server)
10. [Changes to the data entry API (`data_entry_server/`)](#10-changes-to-the-data-entry-api-data_entry_server)
11. [Proxy and home page (`frontend_proxy_server/`)](#11-proxy-and-home-page-frontend_proxy_server)
12. [Scripts (`scripts/`)](#12-scripts-scripts)
13. [Development tests (`dev-tests/`)](#13-development-tests-dev-tests)
14. [How to extend](#14-how-to-extend)
15. [Conventions](#15-conventions)

## 1. Architecture

```
 Browser ─── HTTPS ───► host nginx (TLS) ──► 127.0.0.1:8080
                                               │
                     frontend-proxy-service (nginx)
                       ├─ = /, /home/…            → home page (static, in the proxy image)
                       ├─ /                       → web-service:4000         resolution (public)
                       ├─ /api, /swaggerui        → data-entry-service:3000  data entry API (token; listed
                       │                                                     addresses only, ADR 0021)
                       └─ /portal/                → portal-service:8000      link management portal
                                                        │ Bearer SESSION_TOKEN, internal network
                                                        ▼
                                              data-entry-service:3000/api
 web-service ─┐
 data-entry ──┼──► database-service (MongoDB 27017): resolver_ce (records), resolver_portal (portal)
 portal ──────┘    the portal and portal-worker with its own user, readWrite on resolver_portal only
```

- **web-service** (official, changed) answers GS1 Digital Link URIs: redirects, linksets, HTML pages.
- **data-entry-service** (official, changed) is the JSON API that writes records into MongoDB.
- **portal-service** (new) is a Flask application behind gunicorn. It serves the portal's pages and is the
  only client of the data entry API used by people: the browser talks to `/portal/api/*` with a simple
  JSON document and never sees the API token. The portal validates, reads the current state, chooses a
  safe sequence of API calls, and records who changed what. Its own data (users, record metadata, journal,
  sign-in failures, caches) is in a database of its own, `resolver_portal`, reached with its own user
  ([ADR 0001](adr/0001-portal-state-in-mongodb.md)).
- **portal-db-init** (new, one-shot) creates or updates that user, then exits; the portal starts after it.
- **portal-worker** (new) runs the portal's background jobs (spreadsheet imports, link checks) from the
  `jobs` collection: the portal's image with `python worker.py`. The web process only queues jobs and reads
  their state, so no job depends on the process that accepted it.
- **frontend-proxy-service** (official, changed) routes the paths above and serves the home page.
- **database-service** (official) is MongoDB.

**Replicas.** web-service, data-entry-service, portal-service and portal-worker keep no state of their own, so
each runs as `*_REPLICAS` containers (`.env`, default 1; Compose's `deploy.replicas`), without a fixed
`container_name`. The three web services run gunicorn with `WEB_CONCURRENCY` processes and eight threads
each (`*_PROCESSES` in `.env`, default 2). The proxy finds every replica through Docker's DNS, asked again
every 10 seconds (`resolve` in the upstream blocks of `nginx.conf`, nginx 1.30); the database and the proxy
run once, under their official container names ([ADR 0001](adr/0001-portal-state-in-mongodb.md), step 4).

Both the resolver and the portal validate with the **GS1 Barcode Syntax Engine**: the resolver through the
official Node package `gs1encoder` (every request), the portal through the C library and GS1's Python
binding (data attributes). **One release for all of them**, written once in `docker-compose.yml`
(`x-gs1-syntax-engine`) and given to every image as the build argument `GS1_SYNTAX_ENGINE_RELEASE`
([ADR 0003](adr/0003-gs1-rules-from-the-dictionary.md)); the data entry API installs the same package. The
portal's own key and qualifier rules mirror the engine and are compared with it by the tests.

## 2. Repository layout

Files added by the fork are marked **new**; the others are official files with changes.

```
.env.example                     configuration defaults (committed); .env holds installation values
docker-compose.core.yml          new: the resolver alone, an override named in .env by COMPOSE_FILE:
                                 no portal or worker, the proxy waiting for the resolver and the data entry API only,
                                 SUITE_PROFILE=core for portal-db-init, the resolver and the proxy (ADR 0084)
docker-compose.postgres.yml      the records in PostgreSQL: an override adding postgres-service and DB_BACKEND,
                                 DATABASE_URL to the resolver and the data entry API (ADR 0083 §5)
docker-compose.yml               seven services (four with replicas), plus mailpit in the mail-test profile; .env loaded by every service; bind addresses; named volumes; the five Python services read only with /tmp in memory (ADR 0061)
data_entry_server/src/
  data_entry_namespace.py        /summary, token on /index, BearerAuth in Swagger
  data_entry_logic.py            read_summary(); target_problem() (ADR 0048); anchor_problem(), one document id per
                                 anchor (ADR 0049); fixed texts in error answers (INTERNAL_ERROR, ADR 0050)
  target_rule.py                 new: the portal's target rule for every target the API is sent (ADR 0048)
  bodies.py                      new: the kind of each field of a request body, checked before the logic (ADR 0067)
  revision.py                    new: a record's revision and the If-Match / If-None-Match headers (ADR 0058); the
                                 same code as portal/revision.py
  data_entry_db.py               the official facade: the back end chosen by DB_BACKEND (mongo by default, postgres;
                                 ADR 0083)
  data_entry_db_mongo.py         the MongoDB back end: read_all_documents(); write_document_if_unchanged(), the
                                 guarded write (F-009); DATABASE_ERROR, INTERNAL_ERROR, INVALID_ID: fixed texts, the
                                 exception in the log (ADR 0050)
  data_entry_db_postgres.py      the official PostgreSQL back end (table gs1resolver, a JSONB document per id), with
                                 this fork's read_all_documents(), guarded write and fixed texts (ADR 0083 §3)
  data_entry_db_ids.py           ids split at their first "_", only the slash right after the AI's digits replaced
                                 (U-004, ADR 0049); both back ends
  db_init.py, mongo_db_init.py,  the official start-up of the chosen back end; postgres_db_init.py creates the table
  postgres_db_init.py            and keeps a connection pool (psycopg-pool)
  example_secrets.py             new: the example token and the example password of the service's own database user
                                 refused, MongoDB's example root password warned about, outside development (ADR 0021,
                                 ADR 0030; the same file in web_server/src and portal)
  service_db.py                  new: the service's own MongoDB connection, DATA_ENTRY_DB_* (ADR 0030; the same file in
                                 web_server/src)
web_server/src/
  web_logic.py                   walk-up, linkType forms, choice of a link, 404 rules, linkset; INTERNAL_ERROR, a fixed
                                 text in every error answer, the exception in the log (ADR 0050); _read(),
                                 RecordsUnavailable: the records' database not read answered 503 (ADR 0051);
                                 records_retry_after(): Retry-After of the time budget (ADR 0052)
  db_budget.py                   new: one time budget for all the database reads of a request, RESOLVER_DB_TIMEOUT_MS
                                 (pymongo.timeout(), 5 s by default; ADR 0052)
  settings_age.py                new: the age of the portal's settings in the six caches, RESOLVER_SETTINGS_MAX_AGE_S
                                 (Age, state(); 900 s by default; ADR 0053)
  gs1_syntax.py                  new: the GS1 Barcode Syntax Engine in the resolver's process (Node.js only as a fallback)
  service_db.py                  new: the resolver's own MongoDB connection, RESOLVER_DB_* (ADR 0030)
  web_db.py                      the official facade: read_document() from the back end chosen by DB_BACKEND (ADR 0083)
  web_db_mongo.py, web_db_ids.py the MongoDB back end within the time budget; the ids as the data entry API's
  web_db_postgres.py             the official PostgreSQL back end: a connection waited for within the time budget, a
                                 failed read answered as records unavailable (ADR 0051, ADR 0083 §3)
  postgres_db_init.py            read only: no table created; autocommit, statement_timeout and connect_timeout from
                                 RESOLVER_DB_TIMEOUT_MS
  web_namespace.py               raw request path, HTML or JSON answers, description file, query string,
                                 /eh… and /ex… requests; _records_unavailable(): 503 with Retry-After (ADR 0051)
  epc_binary.py                  new: EPC binary strings (eh/ex) decoded to GS1 Digital Link
  request_log.py                 new: the log of resolver requests: what is kept, a queue and a writer thread, the
                                 retention set in the portal (ADR 0006)
  geoip.py                       new: the approximate location of a request from a GeoIP database file (ADR 0006 §8)
  domains.py                     new: organisations' own domains: stem removed, keys limited to their prefixes (ADR 0009)
  forwarding.py                  new: prefix rules and the resolver of last resort, read from the portal (ADR 0018)
  resolution.py                  new: the strict mode for safety-critical link types, read from the portal (ADR 0022)
  landing.py                     new: the item's page, its clicks (/_click) and the brands' logos (/_brand) (ADR 0011)
  tdt/                           new: EPC Tag Data Translation 2.2 artefacts (GS1's files, unchanged)
  web_pages.py                   new: HTML pages (errors, linkset) in twelve languages (page_texts.json, ADR 0014),
                                 with the installation's appearance read from the portal (ADR 0019)
  page_texts.json                new: the texts of the pages and the item's page, and link type names, per language
  country_names.json             new: the countries' names in the twelve languages, for the item's page (ADR 0079 §5)
  public/gs1resolver.json        description file template
frontend_proxy_server/
  nginx.conf                     routes for /, /home/, /portal/, /api, /swaggerui; request limits per address (ADR 0031)
  api-access.sh                  new: who may use /api and /swaggerui, the trusted proxies, the request limits,
                                 the access log's choice and where the portal answers, written when the container
                                 starts (ADR 0021, 0031, 0043, 0057)
  home/                          new: index.html, home.css, home.js, images
portal/                          new: the link management portal
  app.py                         Flask application: pages, API, sessions, jobs
  example_secrets.py             the example SESSION_TOKEN and database users' passwords refused outside development (ADR 0021)
  gs1.py                         keys, qualifiers, prefixes, link types, languages, Digital Link URIs
  syntax.py                      data attributes through the GS1 Barcode Syntax Engine
  label.py                       labels: QR code and an EAN/UPC beside it, sizes; SVG, PNG, PDF, ZIP (ADR 0010)
  linear.py                      EAN-13, UPC-A, EAN-8 and UPC-E encoding (ADR 0010)
  sheet.py                       spreadsheet import and export
  linkcheck.py                   link checker: HTTPS only, every hop checked, 2 requests per host at once (ADR 0029)
  linkdates.py                   validity dates on links: reading, the time zone, overlaps, the default's cover (ADR 0077)
  linkalert.py                   links about to end: the daily alert per organisation (ADR 0077 §7.3)
  outbound.py                    requests to addresses users choose: resolved once, connected to the address checked (ADR 0029)
  store.py                       the portal's database: connection, indexes, settings, shared lock
  users.py                       user store and roles
  tenants.py                     tenants: organisations that own GS1 Company Prefixes (ADR 0002)
  exportlimits.py                limits on exports: the installation's maximum, each organisation's per role (ADR 0012 §8)
  failcount.py                   failed sign-ins naming no account, counted per hour, journalled once an hour (ADR 0031)
  meta.py                        who created and last changed each record
  journal.py                     history of records and audit trail, retention, hash chains and their verification
  migrate.py                     one-off move of the files of earlier versions into the database
  jobs.py                        background jobs: states, claim, heartbeat, the worker's announcement
  worker.py                      the job worker (portal-worker service, or a thread with PORTAL_WORKER=embedded)
  mail.py                        outgoing e-mail through an SMTP relay; "python mail.py test <address>" (ADR 0004)
  mailtexts.py                   the texts of the e-mail messages in pt-BR and en-GB; mail_languages.json the others
  sessions.py                    server-side session records, ended at sign-out, by account changes (ADR 0034) and from the list of one's sessions (ADR 0066)
  totp.py                        time-based one-time passwords (RFC 6238) and recovery codes for the second factor (ADR 0072)
  secondfactor.py                an account's second factor (sealed secret, last step, recovery codes) and its requirement (ADR 0072)
  breached.py                    passwords found in public lists of breached passwords: the list, the check (ADR 0076 §2)
  breached_passwords.txt.gz      that list (tools/build_breached_list.py builds it from SecLists' files, SHA-256 pinned)
  safetylinks.py                 safety-critical links as a class: every change told, the scheduled checks of their addresses (ADR 0073)
  recalls.py                     recalls started from the portal: what a recall covers, the record's document started or ended, its change line (ADR 0078 §6)
  recallwalk.py                  the daily check of recall walk-ups: requests for gs1:recallStatus answered by a less specific record (ADR 0074)
  answers.py                     the map of a record's answers: the resolver's rules mirrored on the key's records (ADR 0082)
  datatransfer.py                an organisation's and an account's archives: the export format, its manifest, kept a day; an archive's checks before an import (ADR 0085)
  dataimport.py                  an organisation's archive imported: the target, each part's preview and import, the journal kept apart (ADR 0085 §5)
  deletion.py                    a person deletes their own account, the last administrator the organisation too: the grace period, scheduling and cancelling, what is due, the clean-ups (ADR 0086)
  export_schema/v1/              a JSON Schema per file of the export format (Documentation/export-format.md)
  approvals.py                   approval by a second person: the setting, the approvers, the pending changes (ADR 0073 §4)
  reasons.py                     a reason for change on safety-critical links: the setting, the cleaning (ADR 0075 §2)
  signatures.py                  an electronic signature on safety-critical links: the setting, signing (ADR 0075 §3)
  details.py                     an organisation's details: legal name, GLN (AI 417), address, contact, publication (ADR 0079)
  timezones.py                   a time zone per organisation: the zone of a request, of an organisation, the choices (ADR 0087)
  tokens.py                      single-use links: invitations and password recovery
  notify.py                      notifications: categories, the user's choices, the "mail" job
  apikeys.py                     API keys of the tenant API: creation, hash, revocation, request limit (ADR 0005)
  api_v1.py                      the tenant API, /portal/api/v1 (imported at the end of app.py), its calls logged
  requestlog.py                  the request log as the portal reads it: scope, listing, daily counts, API calls (ADR 0006)
  overview.py                    the overview's indicators and their exports (ADR 0007)
  monitor.py                     monitoring: the checks, their states and the alerts by e-mail (ADR 0008)
  domains.py                     organisations' own domains: rules, DNS proof, defaults, label address, checks (ADR 0009)
  branding.py                    brands of the item's page per prefix: rules, logo upload (ADR 0011)
  sso.py                         single sign-on per organisation, OpenID Connect (ADR 0012)
  sealed.py                      secrets the portal stores and uses again, sealed with the data key (ADR 0044)
  epc.py                         the EPC of every key the Tag Data Standard encodes, for RFID and NFC tags (ADR 0010 §8)
  epc_schemes.json               the TDT levels epc.py reads, generated from web_server/src/tdt by tools/gen_epc_schemes.py
  gcp.py                         GS1's GCP length table: checked, stored, looked up; a command line (ADR 0015)
  legacy.py                      records outside the rules: anchors and targets the data entry API now refuses (ADR 0056)
  revision.py                    a record's revision (ETag) and the If-Match / If-None-Match headers (ADR 0058)
  privacy.py                     the installation's privacy notice, by version (ADR 0017)
  about.py                       the About page's facts: the version written at the build, the repository (ADR 0024)
  third_party.json               the About page's components: name, group, licence, address (ADR 0024 §2.3)
  forwarding.py                  forwarding by prefix and the resolver of last resort; the overview's figures (ADR 0018)
  resolution.py                  the strict mode for safety-critical link types per organisation (ADR 0022 §2.4)
  targets.py                     the hosts an organisation's targets may point to (ADR 0037 §2.2)
  bodies.py                      the shape of every JSON body, checked before its route (ADR 0040)
  appearance.py                  the installation's title, logo, tab icon and colours; its style sheet and pages (ADR 0019)
  openapi.json                   its OpenAPI 3.1 description, served at /portal/api/v1/openapi.json
  db_init.py                     creates the database users of the portal, the resolver and the data entry API (ADR 0030),
                                 moves and seals the journal (portal-db-init)
  create_user.py                 command-line user administration
  static/                        index.html, login.html, app.js, login.js, password.js, i18n.js, app.css,
                                 appearance.js (the installation's title and logo on every page, ADR 0019)
  static/locales/                the catalogues of the nine languages besides pt-BR and en-GB (ADR 0014)
  tools/i18n_catalogue.py        exports the English catalogue, checks every language's (ADR 0014)
  gs1dict.py                     the GS1 Barcode Syntax Dictionary: parser, gs1_dictionary.json reader (ADR 0003)
  gs1_dictionary.json            the dictionary of the engine release in docker-compose.yml, generated
  engine_messages.py             recognises the engine's messages as message codes (translated in i18n.js)
  engine_messages.json           the engine's message templates and linters' messages, generated
  tools/build-syntax-engine.sh   builds the engine (C library + Python binding, dictionary, message sources)
  tools/gen_dictionary.py        writes (or --check) gs1_dictionary.json from an engine build
  gs1_link_types.json            every link type of the GS1 Web Vocabulary, generated (item 9.4)
  tools/gen_link_types.py        writes (or --check) gs1_link_types.json from the vocabulary's .jsonld
  tools/gen_engine_messages.py   writes (or --check, --summary) engine_messages.json from an engine build
  tools/dictionary_diff.py       what changes between two generated dictionaries (the weekly issue)
  tools/gen_country_names.mjs    writes web_server/src/country_names.json from the CLDR of Node.js (ADR 0079 §5)
  assets/fonts/                  Liberation Sans for the label text (OFL)
  Dockerfile                     the image; pip installs requirements.txt with --require-hashes (ADR 0033)
  requirements.in                the portal's direct dependencies (ranges); requirements.txt locks them with hashes
scripts/                         new: install.sh, templates/, resolver-backup.sh, resolver-backup.cron,
                                 restore-rehearsal.sh, rotate-secrets.sh, custom-domains.sh (+ .cron),
                                 geoip-update.sh (+ .cron), upgrade-from-official.sh, access-log-off.awk,
                                 resolver-log-trim.sh (+ .cron)
dev-tests/                       new: development tests, their pytest layer and the screenshot script
  requirements.in, .txt          the tests' environment (the three services + test tools), locked with hashes
  lock-dependencies.sh           writes every Python lock file with uv: the tests' first, each service's inside it (ADR 0033)
.github/workflows/dev-tests.yml  new: continuous integration (development tests on GitHub Actions)
.github/actions/dev-tests-setup/ new: runner set-up for the tests, with the pinned versions
.github/dependabot.yml           new: weekly update proposals for the locks, image digests and actions (ADR 0033)
.github/workflows/supply-chain.yml new: known vulnerabilities of the locks and the five images, SBOMs (ADR 0033)
.github/supply-chain/            new: audit.py (reads pip-audit's and npm audit's reports), accepted.yaml (reviewed
                                 exceptions), install-trivy.sh (Trivy by version and SHA-256), requirements.in/.txt
                                 (pip-audit, locked with hashes)
SECURITY.md                      new: how to report a vulnerability privately (ADR 0033)
Documentation/                   README index, user guide, features, history, this guide,
                                 extensions/ (detailed documentation, changelog), images/,
                                 upstream-README.md
tests/, useful_external_python_scripts/   official
```

## 3. Services and configuration

| Service | Build | Port | Volumes | Containers |
|---|---|---|---|---|
| `database-service` | `database_server/` | `${DATABASE_BIND_ADDRESS:-127.0.0.1}:27017` | database data | 1 (`database-server`) |
| `data-entry-service` | `data_entry_server/` (two stages: Node.js and `gs1encoder`, application; gunicorn) | internal 3000 | — | `DATA_ENTRY_SERVICE_REPLICAS` |
| `web-service` | `web_server/` (three stages: syntax engine, Node.js and `gs1encoder`, application; gunicorn) | internal 4000 | — | `WEB_SERVICE_REPLICAS` |
| `portal-db-init` | `portal/` (`python db_init.py`, runs once at each start) | — | — | 1 |
| `portal-service` | `portal/` (two stages: syntax engine, application; gunicorn) | internal 8000 | `resolver-portal-config:/app/config` | `PORTAL_SERVICE_REPLICAS` |
| `portal-worker` | `portal/` (`python worker.py`) | — | `resolver-portal-config:/app/config` | `PORTAL_WORKER_REPLICAS` |
| `frontend-proxy-service` | `frontend_proxy_server/` (nginx 1.30) | `${PROXY_BIND_ADDRESS:-127.0.0.1}:8080` | — | 1 (`frontend-proxy-server`) |
| `mailpit` | image `axllent/mailpit`, profile `mail-test` only (a test relay, [ADR 0004](adr/0004-e-mail.md)) | `127.0.0.1:8025` (its pages and API) | — | none unless started with `--profile mail-test` |

**Two installations ([ADR 0084](adr/0084-installation-profiles.md)).** `docker-compose.yml` is the whole Suite
(`full`). The resolver alone (`core`) is the override `docker-compose.core.yml`, which one line of `.env` names,
`COMPOSE_FILE=docker-compose.yml:docker-compose.core.yml` (Compose reads it from `.env`, so no command needs `-f`; the
scripts know the profile from it; `SUITE_PROFILE` is never written to `.env`): `portal-service` and `portal-worker` get a Compose profile nothing activates, the
proxy waits for the resolver and the data entry API only (`depends_on: !override`), and `SUITE_PROFILE=core` reaches
`portal-db-init` (the two services' users only: `suite_profile()`), the resolver (`web_pages.PORTAL`: no link to the
portal's privacy notice; `RESOLVER_LOG_DAYS` 0 unless `.env` sets it) and the proxy (`api-access.sh` writes
`suite-profile.conf`, whose `$portal_off` makes nginx answer 404 under `/portal` before any location, and the home
page's `suite.json`, from which `home.js` removes the elements marked `data-suite="portal"`). Any other value is read
as `full`, with a warning.

Every service reads `.env.example` and then `.env` (Compose ≥ 2.24, `required: false`), so `.env` holds
only what an installation changes. The bind addresses, the replica counts (`*_REPLICAS`) and the process
counts (`*_PROCESSES`, passed to the containers as `WEB_CONCURRENCY`) are read by Compose itself, from `.env`
only. The
variables are described in `.env.example` and in the README's *Configuration* section; the portal also
reads `PORTAL_DB_NAME`, `PORTAL_DB_USERNAME`, `PORTAL_DB_PASSWORD`, `PORTAL_DB_HOST` (or `PORTAL_DB_URI`),
`PORTAL_JOURNAL_*_DAYS`, `PORTAL_SESSION_IDLE_MINUTES`, `PORTAL_SESSION_MAX_HOURS`, `PORTAL_SECRET_KEY`,
`PORTAL_COOKIE_SECURE`, `PORTAL_LINKCHECK_TIMEOUT`, `PORTAL_LINKCHECK_DAILY_LIMIT`, `PORTAL_IMPORT_PREVIEWS`, `PORTAL_IMPORT_MAX_MB`, `PORTAL_DELETION_GRACE_DAYS`, `PORTAL_DOMAIN_CLAIM_DAYS`, `PORTAL_DOMAIN_LAPSE_DAYS`, `PORTAL_SSO_APPROVAL_DAYS`, `PORTAL_NAME_REFUSALS`, `PORTAL_NAME_REFUSALS_DAY`, `PORTAL_TARGET_HOSTS_MAX`, `TARGET_PRIVATE_NAMES`, `PORTAL_WORKER`, `PORTAL_CONFIG_DIR` (and
`PORTAL_*_FILE`, the files the migration reads) and, for e-mail, `PORTAL_MAIL_HOST`, `PORTAL_MAIL_PORT`,
`PORTAL_MAIL_SECURITY`, `PORTAL_MAIL_USERNAME`, `PORTAL_MAIL_PASSWORD`, `PORTAL_MAIL_FROM`,
`PORTAL_MAIL_REPLY_TO`, `PORTAL_MAIL_CA_FILE`, `PORTAL_MAIL_TIMEOUT`, `PORTAL_INVITE_HOURS` and
`PORTAL_RESET_MINUTES`, for the tenant API `PORTAL_API_RATE_PER_MINUTE` and `PORTAL_API_KEY_MAX_DAYS`, for the
request log `RESOLVER_LOG_DAYS`, `PORTAL_TIME_ZONE` and `PORTAL_STATS_DAYS`, and for monitoring `PORTAL_MONITOR_*` and
`PORTAL_ALERT_404_*` (ADR 0008). The resolver reads `RESOLVER_LOG_DAYS`, `RESOLVER_LOG_COUNTRY_HEADER`,
`RESOLVER_LOG_ADDRESS_HEADER` and `RESOLVER_GEOIP_DB` (the GeoIP database, `/geoip` mounted read only from the
repository's `geoip/` folder; ADR 0006, section 8) and writes its log with its own database user; it reads
the retention set in the portal from the portal's database with the same connection. `portal-db-init` alone
receives the root `MONGO_URI` ([ADR 0030](adr/0030-least-privilege-services.md)); every other service's is blanked
and the resolver, the data entry API and the portal connect as their own users (`RESOLVER_DB_*`, `DATA_ENTRY_DB_*`,
`PORTAL_DB_*`: user, password, host, or a complete `*_DB_URI`), after `portal-db-init` has finished well. The
resolver's, the data entry API's and the portal's images run as unprivileged users (uid 10001). Every base image is
named by tag and digest and every Python package comes from the service's `requirements.txt` with its file hashes;
the resolver's and the data entry API's images take `node` from a stage built on the official `node:24-bookworm-slim`,
where `gs1encoder` is installed from the toolkit's `package-lock.json` with `npm ci --ignore-scripts` and refused when
it is not `x-gs1-syntax-engine`'s release ([ADR 0033](adr/0033-supply-chain.md)). The worker has the portal's settings (it imports `app.py` and runs the
same start-up, which is safe under the shared locks).

## 4. Request flows

The whole resolution flow — every kind of request from the proxy to the answer, a diagram per stage, each step with
the function that decides it and the checks that prove it — is in [the resolution flow](resolution-flow.md)
([ADR 0081](adr/0081-resolution-flow-map.md)); this section summarises it.

**A scan.** `GET /01/09506000134352/10/L2026A` → proxy → web-service. The engine checks the URI; the
resolver reads the document of `/01/09506000134352`, sets aside the links outside their validity dates
([ADR 0077](adr/0077-link-validity-dates.md) §3), chooses the entry of the qualifier set (walking up to
a less specific entry when there is none), picks the link by `linkType`, language, media type and context,
and answers `307` to it with the scan's query string appended exactly as sent. A 307 or 300 names the record that
answered in `Resolution-Anchor` and whether the request walked up to it in `Resolution-Match` (`exact` or `walk-up`;
[ADR 0022](adr/0022-answering-level.md) §2.2). With the strict mode of the key's organisation on, a request for a
safety-critical link type that names a batch or serial number is answered only by a record naming it; a link held
only by a less specific level is withheld: `404` with `Resolution-Match: withheld` (§2.4). When the links given do
not serve the request's `Accept-Language` or `context`, the answer carries `Resolution-Fallback` (`language`,
`context`); a browser asking for one of the five safety-critical types then receives the page of a choice (300)
instead of the redirect ([ADR 0028](adr/0028-language-fallback.md)).

**The request's event** ([ADR 0006](adr/0006-resolver-request-log.md)). Every resolution route calls
`request_log.note()` with what it knows (form, key, qualifiers, query string, link type asked, languages, the level
that answered and, for a 404, whether no record applied or no link of the type); `web_logic.read_document()` passes
the last two in the private keys `_level` and `_outcome`, which `_process_response()` removes before answering, and
`_dates` (`ended`, `scheduled`: a level that would have answered held the type asked for only outside its validity
dates, the event's `dt`; [ADR 0077](adr/0077-link-validity-dates.md) §8). The
application's `after_request` hook (`request_log.record()`) adds status, target host, time taken, device class,
browser family, referrer host and the approximate location (`geoip.LOCATOR.locate()` on the address of
`RESOLVER_LOG_ADDRESS_HEADER`, which goes no further), dates the event's expiry by its company part's owner
(`request_log.RETENTION`), and puts the event in the process's queue; the writer thread inserts batches into
`resolver_log.requests` — except an automated client's request and one without a GS1 key, which it adds to their
quarter of an hour's count in `resolver_log.request_counts` (ADR 0006 §11). The worker's hourly housekeeping counts each
day's events and counts into `request_daily` (`requestlog.aggregate()`), deletes the automated events and those
without a key of the days counted that a resolver before §11 stored (`requestlog.fold_noise()`), deletes what a shortened retention no longer keeps (`requestlog.apply_retention()`) and
the oldest events of a log beyond its most space (`requestlog.apply_size_limit()`).

**An NFC tag with an EPC.** `GET /eh30164596f40c0e5cbe991a83` (or `/exMBZFlvQMDly-mRqD`) → proxy →
web-service. The single segment matches RE3 of URI Syntax 1.7, so `epc_binary.decompress()` turns it into
`/01/09528765123457/21/123456789123` (plus a query string when the tag carries data attributes); from
there the request is resolved like the scan above, with the decoded attributes in front of the request's
own query string.

**Saving a record in the portal.** The browser sends `POST /portal/api/record` with `key`, `value`,
`qualifiers`, `description` and `links`. `app.py`:

1. checks the session, the role (editor) and the GS1 Company Prefix of the identifier;
2. `build_document()` validates everything with `gs1.py` and builds the Resolver CE v3 document;
3. `store_record()` reads the current document (`GET /api/01/…`) and chooses the calls:
   new entry → `POST /api/new`; existing entry → one `PUT` that merges the targets sent and removes, in the same
   write, those the user removed (`removeLinks`, ADR 0059), so the record is never without targets nor half saved;
4. each data entry call that changes the record runs inside `journal_first()` (ADR 0026 §2.1): the version (`create`,
   `update`) is written to the journal **before** the call, and the save refused with 503 `journal.unavailable`,
   nothing changed, when it cannot be; a call that then fails adds `change-failed` (`ref`: the attempt's chain and
   sequence number, `detail`: the action and the message code); a success updates the record's metadata
   (`record_meta`). The records `turn_to_explicit_defaults()` changes are journalled the same way, one `update` each;
5. answers a message code (`save.created`, `save.updated`), translated by the browser.

**Deleting one record of a key.** `remove_record()` (the editor's `delete_record()` and the tenant API) reads the
key's records to find it (`record.notFound`), then `delete_one_record()` sends the data entry API's record-level
delete, `DELETE /api/{ai}/{value}` with `{"removeRecord": true, "qualifiers": [...]}`: one atomic write of the key's
document, the other records untouched ([ADR 0023](adr/0023-record-level-delete.md)); a failure is
`upstream.deleteFailed` with every record in place. The official API deletes whole documents only, so the portal used to
delete the document and write the other records back: a window in which the key answered 404, for good when the second
call failed.

**Another writer at the same moment.** Every write of the data entry API is conditional on the key's document as it
read it, and applied again on top of another writer's change ([ADR 0027](adr/0027-conditional-writes.md)); when the
key keeps changing it answers 409 and writes nothing. `refused_upstream()` turns that 409, for `POST /new`, `PUT`, the
record-level delete, fixing serial numbers and the explicit default links, into 409 `upstream.conflict` (open the record
again and repeat the change) instead of the operation's 502 code; the journal adds `change-failed` as for any failure.

**A save over a change not seen** ([ADR 0058](adr/0058-record-revision.md)). `GET /record` and the tenant API's read
give the record's revision (`revision.of()`: a hash of its qualifiers, description, links and informative qualifiers
as the data entry API gives them; `revision` and `ETag`). The editor sends it back as `If-Match` with the save and the
delete (`If-None-Match: *` for a record that did not exist). `request_precondition()` reads the headers;
`check_precondition()` refuses on the portal's own read (412 `record.changed`, before any journal entry or write; in
`save_record()` also before the key's own record is written); `precondition_headers()` passes them to the data entry
API with the record's write (`POST /new`, `PUT`, the record-level delete), which checks them again inside its
conditional write. The data entry
API's 412 is `record.changed` too (`refused_upstream()`). `store_record(..., precondition, saved)` puts the new
revision in `saved`; `with_etag()` adds the header. Without the headers nothing changes.

**A change that waits for a second person** ([ADR 0073](adr/0073-safety-critical-links.md) §4). With the setting on
for the key's owner (`approvals.required()`), `store_record()` and `remove_record()` call `hold_for_approval()` after
the precondition and before anything is written (in `store_record()` also before the explicit default links are
taken); `save_record()` calls it first with the key's own record it would create, so both wait together. A write that
changes a safety-critical link (`safetylinks.changes()` against the record as read) is kept whole in `pending_changes`
(`approvals.create()`: the doc, the key's doc, the record's revision, the author, `via` from `write_via()`, the
lines), journalled (`approval-requested`), told to the approvers (`tell_approvers()`) and ends the request with
`approvals.Held`: the error handler answers 202 `approval.pending` (`pending`, `expiresAt`, `url`, `changes`), the
import's worker catches it (result `pending`). While the record has one (`approvals.find_open()`), another change of
its safety-critical links is refused (409 `approval.pendingExists`); others are written as before. `approve_change()`
checks the scope (`pending_for_action()`: 404 for another scope's, 409 `approval.closed` when no longer open), refuses
the author (403 `approval.ownChange`), checks the approver's prefixes, claims it (`approvals.claim()`: state
`approving`), and writes it with `g.approving` set (no hold) and `g.approval_detail` (the journal's record event
carries `approval=<id> author=<user>`), the record's revision as precondition (`If-None-Match: *` for a new record);
`record.changed` or `record.notFound` closes it as `conflict` (409 `approval.recordChanged`), any other refusal gives
it back (`approvals.release()`). `reject_change()`, `withdraw_change()` and the housekeeping task
`expire_approvals()` close it (`approvals.close()`); `tell_author()` sends the four messages to an author who is a
user (not to `api:<key id>`).

**A save in one write** ([ADR 0059](adr/0059-save-in-one-write.md)). For an existing record `store_record()` sends one
`PUT` whose `removeLinks` names the links the user removed (the record's links as read, less those sent); the data entry
API removes them in the same conditional write. No `DELETE` of links follows, so a refused save leaves the record as it
was. An answer without `removedLinks` to a `PUT` that named links (a data entry API without ADR 0059) is answered
`upstream.partialUpdate`.

**A spreadsheet import.** `POST /import/preview` reads the file (`sheet.py`), validates every row with the
editor's rules, compares with the resolver and keeps the plan as a `prepared` job (30 minutes). It runs in
`preview_turn()` ([ADR 0064](adr/0064-import-preview-in-turn.md)): the organisation's turn (`store.lock`
`import-preview:<tenant or ->`), then one of `preview_slots()` slots (`import-preview-slot:<n>`,
`PORTAL_IMPORT_PREVIEWS`, `PREVIEW_SLOTS` 2, 0 for none), waiting `PREVIEW_WAIT` (10 s) before `import.busy`; a turn
older than `PREVIEW_HOLD` (120 s) is broken. The key's records are looked up by `_qualifier_set()` and read once per
key for the warnings (`safety.KeyRecords`); `describe_entries()` names the first `SHOWN_ENTRIES` (10) other records of
a `default.sharedMismatch`, then `{kind: "more", value}`.
`POST /import/apply` queues it; a worker claims it and `run_import_job()` writes the records one by one with
`store_record()`, storing each result as it goes; the browser polls `GET /import/status`. Before each record the worker
reads the account again and sets the scope from it, as a request does: `import_refusal()` stops the import (failed,
`import.accountChanged`, journalled as `import-refused` in the trail of the job's organisation) when the account was
removed, replaced (the job keeps the organisation, `uid` and creation date of the account that prepared it), disabled,
its organisation disabled, no longer an editor, or the session that applied it (`session`, a digest, and `appliedAt`)
was ended other than by signing out (`sessions.ended()` on the account's `sessionsEnded`, written by
`sessions._record_end()` in `end_user()` and `end_ref()`; ADR 0041 §2.4); the user then receives `import-stopped`
([ADR 0041](adr/0041-queued-import-account.md)). `POST /import/cancel`
stops it after the record in hand (the records written stay).

**A link check.** `POST /links/check` checks the few targets of one record at once. `POST /links/jobs` (every
record, import preview) queues a job; the worker's `run_link_job()` checks each address once with
`linkcheck.check_many()`; `GET /links/jobs/{token}` reports progress and problems; the last full check is
kept in the database (settings `lastFullCheck`) for `GET /links/last`. `POST /links/jobs/{token}/cancel` stops a
check within a second, with no result. One link check is queued or running per organisation at a time (`jobs.active()`;
a second one answers 422 `linkcheck.busy`, [ADR 0029](adr/0029-outbound-requests.md) §2.3).

**A background job** ([ADR 0001](adr/0001-portal-state-in-mongodb.md), section 3.3). States `prepared` →
`queued` → `running` → `finished`, `failed` or `cancelled` (stopped by its user, section 3.3.1: a queued job at once,
a running one marked `cancelRequested` and stopped by its worker at its next write, which raises `Cancelled`). The worker gives the jobs of silent workers back to the queue
(`requeue_stale()`: heartbeat older than two minutes; after three attempts the job fails with
`job.interrupted`), claims the oldest queued job atomically (`claim()`), and runs it while a thread renews the
heartbeat every 10 seconds. Every write of a running job (`Reporter`) is conditional on the job still being
that worker's; otherwise `JobLost` and the worker lets go. An import continues from the first record not
done (writing a record again is safe); a link check starts again, its cache answering what was done. On
SIGTERM the worker finishes the record in hand and hands the job back at once (`release()`). A queued job
that has waited 15 seconds with no worker announced in the last 30 is reported `stalled`, and the browser
says that the job worker is not running. With `PORTAL_WORKER=embedded` a worker thread runs inside the
portal process (development tests, a minimal installation); the portal wakes it when it queues a job.

## 5. Portal back end (`portal/`)

### `app.py` — the application

Organised in sections (comment lines `# ---- …`):

| Section | Contents |
|---|---|
| configuration | environment, Flask settings (session cookie `gs1resolver_portal`, HttpOnly, SameSite=Lax, Secure over HTTPS, sliding expiry), loggers (`portal`, `portal.audit`); at start-up `migrate.run()`, `journal.apply_retention()`, `journal.seal_unsealed()` (a warning without `PORTAL_JOURNAL_KEY`), then the first user from `PORTAL_ADMIN_*` |
| authentication | `LoginThrottle` in the `login_failures` collection: per user name and address a delay after 3 failures (15 seconds, doubling up to 15 minutes, `delay()`), per address 20 failures → 15 minutes (`retry_after()`), never a lock by user name alone (finding F-005); failed sign-ins naming no account counted by `failcount.note()` instead of journalled one by one (ADR 0031); `login_keys()`, `wait_answer()`, `current_user()` with the password fingerprint, the session record (`session_valid()`, ADR 0034) and `tenant_blocked()`, `open_session()` and `new_session_id()`, `set_scope()` and `require_login`, `role_required()`, `admin_required`, `server_admin_required`, `allowed()` / `check_access()` (owner of the identifier = scope of the request, then the user's prefixes), `log_event()` (tenant and `byOperator` of each event), same-origin check for writes, security headers (`security_headers()`: `CONTENT_SECURITY_POLICY`, `Cross-Origin-Opener-Policy: same-origin`, `nosniff`, `X-Frame-Options: DENY`, `same-origin` referrer, `no-store`; [ADR 0038](adr/0038-browser-hardening.md) §2.1), error handlers |
| resolver API client | `resolver()` (one API call with the token), `read_entries()`, `find_entry()`, `describe_entry()` (product, qualified or other), `record_change()` |
| form → Resolver CE v3 | `request_key()`, `request_qualifiers()`, `build_document()` |
| pages and assets | `/portal/`, `/portal/login`, static files (`PUBLIC_ASSETS` before sign-in — among them `logo.svg`, the project's logo —, `PRIVATE_ASSETS` after) |
| portal API | sign-in, sign-out, password, health, `/config`, `/record` (GET, POST, DELETE) with `store_record()`, `/records` |
| spreadsheets | `/export`, `/import/preview`, `/import/apply`, `/import/status`, `/import/cancel`, `run_import_job()` (run by the worker) |
| link checker | `/links/check`, `/links/jobs`, `/links/jobs/{token}`, `/links/jobs/{token}/cancel`, `/links/last`, `run_link_job()` (run by the worker) |
| governance | `/users` (GET, POST, PUT, DELETE, reset) with `managed_account()`; `/tenants` (GET, POST, PUT, DELETE) with `record_owners()`; `/support` (POST, DELETE); `/history`, `/audit`, `/audit.csv` |
| labels | `qr_version()`, `qr_error_level()`, `/digital-link`, `/qrcode` |
| background jobs | `JOB_RUNNERS` (job type → function for `worker.py`); the embedded worker when `PORTAL_WORKER=embedded` |

Errors are exceptions carrying a message code: `gs1.ValidationError` (422), `AccessDenied` (403),
`users.UserError` (422), `UpstreamError` (502/503, detail logged only; 409 `upstream.conflict` when the data entry
API refused a write because the key kept changing under other writers, `refused_upstream()`, [ADR
0027](adr/0027-conditional-writes.md)). Since step 3 of ADR 0001 nothing in
the portal depends on the memory of one process: gunicorn runs `WEB_CONCURRENCY` processes (two by default)
with eight threads each, in every replica. `_secret_key()` writes the fallback `secret.key` with
`sealed.key_file()`: to a file of its own, linked to the final name, so processes starting together all read one
complete key. At start-up `sso.seal_stored()` seals the client secrets stored in clear by earlier versions (and those
of an earlier data key), and a warning names `data.key` when `PORTAL_DATA_KEY` is not set and secrets are stored.

### `sealed.py` — sealed secrets

[ADR 0044](adr/0044-encrypted-backups-and-sealed-secrets.md). `seal(text, place)` gives `{"sealed": 1, "kid", "nonce",
"data"}`: AES-256-GCM (`cryptography`, in the image through `pyjwt[crypto]`) under `keys()[0]`, with `place` (e.g.
`sso:<scope>:clientSecret`) as associated data. `keys()`: the current key — `PORTAL_DATA_KEY`, else `data.key` of the
configuration volume (`key_file()`, created like `secret.key`) — stretched with HKDF-SHA256, then
`PORTAL_DATA_KEY_PREVIOUS` and, with `PORTAL_DATA_KEY` set, `data.key` when it exists. `open_value(value, place)` tries
the key named by `kid` first, then the others; a text (stored before sealing) is returned as it is; `None` when nothing
opens it. `needs_resealing()`: a text, or a `kid` that is not the current key's. `key_id()`: 16 hexadecimal digits of
SHA-256 over `kid:` and the key.

### `gs1.py` — GS1 rules

- **Built from the dictionary** ([ADR 0003](adr/0003-gs1-rules-from-the-dictionary.md)): `_build()` reads
  `gs1_dictionary.json` (`gs1dict.load()`) at import. `PRIMARY_KEYS`: AI → (name, validator) for every AI with
  `dlpkey` (the 16 keys of URI Syntax 1.7 §4.3), in the order and with the short names of
  `PORTAL_EXCEPTIONS["key_names"]` (a key added by a later dictionary comes last, under its title).
  `key_validator()` chooses the validator from the shape of the key's components and their linters
  (`_numeric_key`, `_itip`, `_digits_with_serial`, `_with_serial`, `_alnum_key`, `_gmn` with
  `gmn_check_pair()`, `_cpid`, `_gtin` for `short_gtin`), with the dictionary's lengths, and gives it a `.spec`
  the browser repeats. `qualifier_pattern()` makes each qualifier's pattern from its components. Only
  `KNOWN_LINTERS` are accepted: anything else raises `gs1dict.DictionaryError` at import.
- Link types (item 9.4): `gs1_link_types.json` holds every stable link type of the GS1 Web Vocabulary but
  `gs1:defaultLink` and `gs1:defaultLinkMulti` (code, title, description; `tools/gen_link_types.py <vocabulary.jsonld>
  [--check]` writes or checks it); `VOCABULARY_LINK_TYPES`, `VOCABULARY_TITLES`; `LINK_TYPE_GROUPS` puts each in a
  group of the menu (`common`, `health`, `aftersales`, `consumer`, `food`, `b2b`, `places`, `organisation`);
  `LINK_GROUP_ORDER` and `link_group_order(ai)` order the groups by key type (`/config` `linkTypeOrder`, the editor's
  `fillTypeSelect()`, filled again on a change of key type). Languages: `ISO_639_1` (183) and `REGIONAL_TAGS` make
  `LANGUAGES` (`/config` `languages`: the `#languages-list` datalist of the rows' `.language` field, named by
  `Intl.DisplayNames`; `readLanguages()` takes codes or names, `link.languageInvalid` blocks saving);
  `normalise_language()` still accepts any well-formed tag.
- Link types: `LINK_TYPES` (code, group, English title), `LINK_TYPE_TITLES_PT` (the editor's Portuguese names);
  `default_title(type, hreflang)` gives a link without a title its type's title in the link's language (Portuguese,
  else English; conformance review F21) and `is_default_title()` tells such a title (the portal's, or the vocabulary's)
  from a typed one, so that
  `get_record()` shows it empty and it follows a change of language.
- `PORTAL_EXCEPTIONS`: what the portal deliberately does differently, each with its reason (character sets of
  keys, qualifiers and CPID; ITIP without 22; short GTINs; key names). `browser_rules()`: the checks, patterns,
  maximum lengths and order sent to the browser in `/config` (`rules`).
- `KEY_SHAPES`: for each key, the alternative qualifier sets allowed together and which are required (from
  `dlpkey`: a later alternative is told apart by its first qualifier; a qualifier in the key's `req` is
  required); `QUALIFIER_FORMATS` and `QUALIFIER_ORDER`, `normalise_qualifiers()` (format, combination and the order
  of §4.9), `parse_qualifier_text()` (`(10)L1(21)S1` or `/10/L1/21/S1`),
  `is_valid_qualifier_set()`, `qualifier_list()` / `pairs_from()` (Resolver CE `[{AI: value}]` ↔ pairs),
  `qualifier_path()`, `qualifiers_match()`.
- Registration model of GS1-Conformant Resolver 1.2.1 §2.5.9: `INFORMATIVE_QUALIFIERS` (for 01 and 8006,
  with AI 21 the AIs 22 and 10 are informative), `split_informative()` (the qualifiers of a Digital Link →
  the record's own and the informative ones), `join_informative()` (back, in path order) and
  `has_key_level()` (whether a key can have a record without qualifiers: not 415). In `app.py`,
  `request_record()` names a record by its own qualifiers; open, save, delete and history use it, while the
  label and QR code use every qualifier. `key_record_document()` builds the key's own record asked for when
  saving (`keyRecord`).
- `normalise_key()`, `anchor_for()`, `split_anchor()`, `digital_link()`, `hri_lines()`, `element_string()`.
- `company_part()` / `within_prefixes()` for governance; `link_key()` (type + languages + context).
- `normalise_language()` (any BCP 47 tag).
- Text: `without_invisible()`, `ascii_digits()`, `clean_text()` (NFC, no control characters),
  `normalise_url()` (HTTPS only, no spaces or invisible characters, then `target_host_problem()`), `guess_media_type()`;
  `invisible(character)` for Unicode's default-ignorable code points (`DEFAULT_IGNORABLE`, which IDNA drops from a
  host: finding F-041), refused anywhere in a target and, by `host_problem()`, in a host.
- Target hosts ([ADR 0037](adr/0037-target-addresses.md) §2.1): `target_host_problem(url)` → `link.urlUserInfo`
  (anything before an `@`), `link.urlAddress`, `link.urlHost`, `link.urlInvalid` (a port that is not a number) or
  `None`; `host_problem(host)` for a host alone (read as a browser reads it: NFKC, ideographic full stops as dots; an
  IPv6 address or a last label that is a number is an address; a name without a dot, an empty label, a character
  outside letters, digits, `-`, `_` and non-ASCII, or a top-level name of `PRIVATE_TOP_NAMES` is not a public one, nor
  a name equal to or under one of `private_names()`, the installation's own from `TARGET_PRIVATE_NAMES`, §2.4).
- `LINK_TYPES` (29 GS1 link types, grouped), `LANGUAGES`, `MAX_DESCRIPTION`.

### `syntax.py` — data attributes

`Engine` (one instance, `syntax.ENGINE`) loads `libgs1encoders.so` and GS1's Python binding from
`GS1_SYNTAX_ENGINE_DIR` (built by `tools/build-syntax-engine.sh` at the release of `docker-compose.yml`). Without it `available` is
false and the option is hidden. From the engine's Syntax Dictionary (`parse_dictionary()`) it builds the
attributes allowed in a query string (AIs flagged `?`), the families of decimal AIs (`decimal_families()`,
`310n`…) and the AIs that belong in each key's path. `describe()` feeds `/config`; `resolve_decimal()`
converts `123,45` for a family; `digital_link()` checks the attributes of a record (day 00, duplicates,
AIs of the path refused, then the engine's own linters and association rules) and returns the URI and the
HRI lines, or raises `ValidationError` with a message code. Calls to the engine are serialised by a lock.
The engine's other refusals are `attr.invalid` with its English text in `detail` and, when
`engine_messages.recognise()` knows the text, `message`: `{code: "engine.<CODE>", params: {p1, p2…}}`, a linter's
message inside it being `engine.lint.<CODE>`. `i18n.js` holds both languages of every engine message (the English
one is the engine's text) and shows the translation in place of `detail`.

### `label.py` — QR code labels

`LabelOptions` (URI, HRI lines, show HRI, version, level, `size` — a percentage of the target X-dimensions, one of
`SIZES` —, `linear` — `(kind, digits)` from `linear.symbol_for()` or None) → `symbol()` (segno, `micro=False`,
`boost_error=False`; `DoesNotFit` with the needed version and fitting level) → `_layout()`: a list of dark
rectangles and text lines in units of the QR module (modules as runs, quiet zone of 4, text 2.2 mm whatever the
size, then `_place_linear()` to the right: quiet zones, bars of 0.330/0.495 QR modules per linear module, guard bars
5X longer, digits) → `render_svg()` (millimetres at X = 0.495 mm × size, text as glyph outlines), `render_png()` (12
pixels per QR module, 8 per linear module; DPI from X), `render_pdf()` (one page, rectangles and glyph outlines through
`_PdfPen`, a fontTools pen giving PDF path operators; a FlateDecode content stream, written without a library) and
`render_zip()` (the three and `README.txt`). [ADR 0010](adr/0010-label-studio.md). **Item 9.3** (ADR 0010 §7):
`symbol` (`SYMBOLS`: `qr`, `dm` — the URI in a Data Matrix —, `gs1dm` — `element_string` in GS1 mode), `environment`
(`ENVIRONMENTS`: per environment its table of the General Specifications, the 2D and EAN/UPC X ranges, its symbols
and its keys — ADR 0010 §7.6; `environments_for(ai)` gives a key's environments, its default first; `x_mm` and
`linear_x_mm` are the targets times the size — the EAN/UPC's `linear_size` when given, ADR 0010 §7.7), `hri_text`,
`elements` (the element string's (AI, value) pairs: the GS1 DataMatrix is written from them with square brackets, so a
`(` inside a value stays data — finding F-040). `data_matrix(data, gs1_mode, square=False)` encodes with libzint
(`zint-bindings`; parentheses or, with `square`, square brackets as the AI delimiters; square ECC 200; `DataMatrixError`) and reads `encoded_data` (rows of bytes, first module in bit 0) into a `DataMatrix`.
`sizes_for(environment, with_linear)` gives the sizes within every range, `linear_sizes_for(environment)` the
EAN/UPC's own; `check_environment(options, ai)` raises
`OutOfRange` (`label.environmentInvalid`, `label.environmentNotForKey`, `label.symbolNotForEnvironment`, `label.linearNotForEnvironment`,
`label.sizeOutOfRange`, `label.linearSizeOutOfRange`); `_layout()` calls it and lays out any matrix the same way. With `hri_text` the SVG writes
`<text>` (Liberation Sans; OCR-B for the EAN/UPC digits, the text lines marked `"linear"`). `app.label_response()`
reads `symbol`, `env` and `hritext` (`label_choice()`), gives the GS1 DataMatrix the record's whole element string,
and answers `X-Symbol`, `X-Dimension` and `X-QR-*` or `X-DM-Modules`; `/config` gives `labelEnvironments`; the panel's
`fillSizeOptions()` offers each environment's symbols and sizes, and the EAN/UPC's (`linearSizeOf()`: the one chosen,
else the 2D symbol's or the nearest its range allows).

### `linear.py` — EAN/UPC symbols

`symbol_for(gtin14, "auto"|"upce")` chooses EAN-8 (six leading zeros), UPC-A (two), EAN-13 (one) or UPC-E (a GTIN-12
that `upce_from_upca()` zero-suppresses, number system 0), raising `NotPossible` otherwise; `encode(kind, digits)`
checks the check digit and gives `Encoded`: the modules from the L/G/R tables and the parity tables (EAN-13's by its
first digit, UPC-E's by its check digit), the extended modules, quiet zones, bar height and the digits with their
centres and relative sizes. `app.label_size()`, `app.label_linear()` read `size=`, `linearsize=` and `linear=` (`label.sizeInvalid`,
`label.linearInvalid`, `label.linearNotPossible`); `label_response()` adds `format=pdf|zip` and the header
`X-Linear-Symbol`; `zip_name()` keeps the names inside a zip to safe characters.

### `sheet.py` — spreadsheets

`FORMATS` (limits per format), `detect_format()`, `read_table()` (`_read_xlsx`, `_read_csv` with encoding
and separator detection, both generators of rows of at most `MAX_COLUMNS` (64) cells; `_take()` raises
`import.tooManyRows` at the first data row past the format's limit, before the rest is read, and keeps every blank
row as one shared empty list; `_check_unpacked()` unpacks an XLSX file's parts before openpyxl opens it and refuses
more than `MAX_UNPACKED_MB` (32 MB, `import.unpackedTooBig`) or parts compressed otherwise than stored or deflate;
no row after `XLSX_LAST_ROW` is read: [ADR 0032](adr/0032-spreadsheet-reading-limits.md)), `map_header()` (column titles in any language, old `gtin` alias),
`parse_rows()` (rows → records with every row error; the columns `validFrom` and `validUntil` passed as written,
[ADR 0077](adr/0077-link-validity-dates.md)), `export_rows()` (the dates through `linkdates.local()`), `write_csv()`,
`write_xlsx()`
(with reference sheets; every text through `xlsx_text()`, which removes the control characters XLSX forbids, as
`overview._label()` does for the overview's export: ADR 0040), `protect()` / `unprotect()` against formulas.
`_cell_text()` reads an Excel date cell as `YYYY-MM-DD` (with ` HH:MM` when it has a time), so that a date alone keeps
the whole-day rule of a validity date.

### `timezones.py` — a time zone per organisation

[ADR 0087](adr/0087-organisation-time-zone.md). An organisation keeps `timeZone` (an IANA name), `timeZoneUpdated` and
`timeZoneBy` on its tenant; absent, it uses `PORTAL_TIME_ZONE` (`requestlog.zone()`, which the request log's days keep for
everyone). `known(name)` (in `zoneinfo.available_timezones()`, from the `tzdata` package), `name_of(tenant)` (its own
zone's name, `None` for an unknown or absent one), `of_tenant()` / `of_id()` (an organisation's zone, the installation's for
the operator), `current()` (the zone of the request: `g.tenant`'s, from `g.tenants`, else the installation's; outside an
application context the installation's), `offset()`, `choices()` (`[[name, "UTC±HH:MM"]]` without `Etc/` and `SystemV/`
aliases), `view(tenant)` and `save(tenant_id, name, by)` (`UserError` `timeZone.unknown`; `""` removes it). Its users:
`linkdates.zone()`, `app.config()`, `app.deletion_day()`, `linkalert.check_scope()`, `datatransfer.organisation_settings()`
and `dataimport.apply_settings()`.

### `linkdates.py` — validity dates on links

[ADR 0077](adr/0077-link-validity-dates.md) §2, §4–§6. `parse(text, end)` reads an instant with its offset (RFC 3339),
a date and time without one, or a date alone, the last two in `zone()` (`timezones.current()`: the zone of the
organisation the request reaches, else `PORTAL_TIME_ZONE`; ADR 0087), and gives the
stored form `YYYY-MM-DDTHH:MM:SSZ` (`STORED`; a date alone is the start of that day, or for an end the next midnight on
the wall clock, which summer time does not move); `local(instant, end)` gives it back in the same terms (a midnight as
a date, an end at midnight as the day before). `read(row, position)` takes a row's `validFrom` and `validUntil`
(`link.validFromInvalid`, `link.validUntilInvalid`, `link.validityOrder`, each with `position`); `state(link, now)`
(`ENDED`, `SCHEDULED` or `None`, the resolver's rule); `check_overlap(links)` (`link.validityOverlap` {`first`,
`second`} for two links of one type, languages and context whose periods overlap, one of them dated);
`coverage_gap(links, linktype, now)` (the first instant from now on with no current link of the type, or `None`);
`warnings(rows, safety_types, now)` (`warning.linkEnded` {`position`, `at`}, `warning.safetyEnds` {`position`, `type`,
`at`}); `WARNING_DAYS` (14). In `app.py`: `build_document()` adds each row's dates to its link, exempts dated links from
`link.duplicate` (the overlap says it better), then calls `check_overlap()` and, for the key's own record (no
qualifiers), `coverage_gap()` on the default link type (`link.defaultGap` {`at`}); `store_record()` names a version's
`validFrom` in `removeLinks` and sends every link's two dates in its `PUT`, `null` for none, because the data entry API
merges a link's fields; `GET /record` gives the dates in UTC; the warnings route, `saved_warnings()` and the import's
preview add `linkdates.warnings()` to the safety warnings; `GET /config` gives `timeZone` and `linkWarningDays`; the
check of every record (`POST /links/jobs` `scope: all`) leaves out ended links. `gs1.link_key()` ends with
`validFrom`, as the data entry API's identity; `api_v1._link_out()` gives the dates; `bodies.FIELDS` takes them as
text or null.

### `linkcheck.py` — link checker

`check_url()` (cached 10 minutes in the `linkcheck_cache` collection, shared by every replica) → `_check()`: follows redirects by hand (at most 5),
reports an `http://` address as `linkcheck.insecureAddress` without a request, requests each hop with
`outbound.request()` (private addresses refused, the address checked contacted), uses `HEAD` and falls back to `GET`
without reading the body, reports HTTPS → HTTP downgrades. `check_many()` runs a thread pool (`WORKERS`) with progress,
at most `PER_HOST` (2) requests to one host at once, the hosts taken in turn, results as they finish; an exception
from `progress` cancels the addresses not started. `PORTAL_LINKCHECK_ALLOW_PRIVATE=1` (development tests only) lifts
the address and HTTPS rules. The daily budget ([ADR 0060](adr/0060-link-check-budget.md)): `daily_limit()`
(`PORTAL_LINKCHECK_DAILY_LIMIT`, `DAILY_LIMIT` 20,000, 0 for none), `reserve(tenant, count)` (one conditional
`update_one` with `upsert` on the organisation's day in `linkcheck_budget`; `OverBudget(limit, left)` when it does not
fit, nothing counted; a database error logged and let through), `used_today(tenant)`; `app._reserve_link_checks()`
calls it from `start_link_job()` (after `linkcheck.tooMany` and `linkcheck.busy`) and `check_links()` (distinct
addresses) and turns `OverBudget` into 422 `linkcheck.budget` `{max, left}`. `start_link_job()` tests for an active
check, reserves and creates the job under `store.lock("linkcheck-start:<tenant or ->")` (`LINK_START_WAIT` 5 s, then
`linkcheck.busy`; `LINK_START_HOLD` 30 s; ADR 0060 §5), so two starts at once queue one check.

### `outbound.py` — requests to addresses users choose

[ADR 0029](adr/0029-outbound-requests.md). `request(method, url, allow_private=False, **kwargs)`: `target()` (http or
https, a host, a valid port, no user information, else `BadAddress`), `addresses()` (the name resolved once; every
address `is_global()` — IPv4 inside IPv6 forms checked too —, else `PrivateAddress`; none: `Unresolvable`), then a
`requests` session without the environment's proxies whose `_PinnedAdapter` connects to one checked address while
keeping the name for SNI and the certificate's check, the `Host` header set to the name; up to `MAX_ADDRESSES` (3)
tried when one does not connect; redirects never followed. `public_host()` (True, False, None) for checks made when a
setting is saved. Used by `linkcheck._request()`, `sso._send()` and `domains.probe()`.

### `store.py`, `users.py`, `tenants.py`, `meta.py`, `journal.py` — the portal's database

`store.py` holds one MongoDB client per process (`store.db()`, created and indexed at the first call;
`store.col(name)`, which takes `journal`, `journal_heads` and `journal_imported` — `JOURNAL_COLLECTIONS` — from the journal's own database
`journal_db_name()`, `<PORTAL_DB_NAME>_journal`, and ignores the refusal to make indexes there, error `UNAUTHORIZED`,
13: `portal-db-init` makes them; ADR 0026 §2.5.2), the connection settings (`PORTAL_DB_*`, or `PORTAL_DB_URI`; `mongomock://` for the
development tests), UTC dates (`now()`, `iso()`, `parse_iso()`), values in the `settings` collection
(`get_setting()`, `set_setting()`) and `lock(name)`, an exclusive lock shared by every process (a document
`lock:<name>` in `settings`; a lock older than `hold_seconds` is broken). `users.py` writes under the
`users` lock, so two administrators cannot remove the last enabled one at the same moment; it also hashes
passwords (Werkzeug), spends the same time for unknown users, and computes the session fingerprint.
`sessions.py` keeps a record per open session ([ADR 0034](adr/0034-session-records.md)): `open_record(user, via,
idle_seconds, max_seconds)` returns a random id of 256 bits for the cookie (`COOKIE_KEY`, `sid`) and stores its
SHA-256 (`digest()`); `valid()` answers whether the id names an unexpired record of that user and renews its end at
most once per `renewal_seconds()` (a minute, or a quarter of the idle limit); `end()` (sign-out), `end_user(user,
keep)` and `end_users(names)`. For the list of one's sessions ([ADR 0066](adr/0066-list-of-sessions.md)),
`agent(user_agent)` reduces the sign-in's User-Agent to a browser and a system from short fixed lists (`BROWSERS`,
`SYSTEMS`, else `other`), kept on the record; `ref(sid)` names a session by the first `REF_LENGTH` (16) characters of
its digest; `list_user(user, current)` gives the user's unexpired records, this browser's first; `end_ref(user, name,
keep)` ends one of them by that name (`REF_PATTERN`, never the kept one). `users.set_password()`, `clear_password()`, `update()` (disabled) and `remove()` end
the user's sessions, `tenants.update()` (disabled) those of the tenant's users; `app.change_password()` then gives
the browser a new id.
`users.py` also keeps a user's tenant and e-mail address (`clean_email()`, unique per organisation, the operator's
users one scope: `_check_email()`, [ADR 0036](adr/0036-names-and-addresses-across-organisations.md)), checks that a tenant
user's prefixes lie inside the tenant's and an operator user's outside every tenant's (`_check_scope()`), and
counts only operator administrators as server administrators (`is_server_admin()`). `tenants.py` creates,
changes and removes tenants under the same `users` lock (the rules cross both collections:
`_check_prefixes()`), and answers `owner(anchor, tenants)`, the tenant that holds an identifier's prefix
([ADR 0002](adr/0002-tenants.md)). `meta.py` keeps creation and last change per record, with the tenant that
made it (`visible()` hides it from other scopes). `journal.py` stores one document per event with its category
(`session`, `record`, `admin`), its `tenant` and `byOperator`, and `expiresAt`; `for_record()` (per scope) and
`search()` (with `scope_query()`) keep the output of the former `journal.jsonl` lines (`for_record()` leaves out an
attempt that a `change-failed` names); `apply_retention()` updates `expiresAt` when `PORTAL_JOURNAL_*_DAYS` change.
Every event is sealed by `append()` in a hash chain ([ADR 0026](adr/0026-journal-integrity.md)): `chain_of()`
(`<tenant id or operator>/<category>`), `seq`, `prev`, `hash` (`content_hash()`: SHA-256 of the canonical JSON of every
field but `_id`, `expiresAt`, `hash`, `mac`), `mac` (`mac_of()`, HMAC-SHA-256 with `key()`, `PORTAL_JOURNAL_KEY`) and
`kid` (`key_id()`); a unique index on `(chain, seq)` and a retry number events across replicas, a lock the threads of
one process; `journal_heads` keeps each chain's last `seq` and `hash`. `seal_unsealed(ids=None)` seals events written
before (marked `sealed: "upgrade"`): `portal-db-init` with the root user, limited to the events it moved
(`ids`), and the portal at start-up (`app._journal_upkeep()`, which leaves both steps to `portal-db-init` when its
user is refused, error 13); `append_upgraded(doc)` seals and inserts an event of `journal.jsonl` (`migrate.py`); `verify(chain, receipt)` walks a chain (problems `hash`, `mac`, `prev`,
`gap`, `start`, `truncated`, `unsealed`, `receipt`; `otherKey` counts events sealed without the current key);
`chains()`, `parse_receipt()`, `receipt_text()`; `checkpoint()`, in the worker's housekeeping, verifies every chain
once a day, logs each head (an error for a broken chain) and stores the result in the setting `journalVerified`
(`{at, chains, broken: [{chain, kind, seq}]}`, read by `last_verification()` and the monitor's check `journal`);
`record_verification(results)`, called by `GET /audit/verify`, adds the broken chains an administrator's verification
found and takes out those it found whole (never a wrong receipt). In `app.py`, `write_event()` raises, `log_event()` logs
an error instead (events written after their change), `journal_first()` wraps record changes. Section 8 lists the
collections.

**Scope of a request (ADR 0002).** `set_scope()` puts on `g` the account (`user`, `account_role`,
`account_tenant`, `server_admin`), every tenant (`tenants`, read once per request) and what applies: `tenant`
(the user's tenant, the tenant of an open support access, or `None` for the operator), `role` and `prefixes`
(reader and the whole tenant during support access), `support`. `allowed()` admits an identifier whose owner
is `g.tenant` and that lies in `g.prefixes`. The worker calls `set_scope()` for the user of an import and
checks `allowed()` again before writing each record.

### `jobs.py`, `worker.py`

`jobs.py` is the queue: `create()`, `get()` (the user's job of a type, not expired), `active()` (a queued or running
job of a type with the fields given: an organisation's link check), `queue_prepared()`,
`cancel()` (the user's import or link check: a queued one cancelled, a running one marked), `status()` (state,
progress, `stalled`, `cancelling`, `error`), and for workers `announce()` / `withdraw()` /
`workers_alive()`, `requeue_stale()`, `claim()` (the oldest queued job whose `notBefore`, if any, has
passed), `Reporter` (`beat()`, `progress()`, `record()`, `check_stop()`, `finish(remove=…)`, `defer(seconds)`
— back in the queue for later, raising `Deferred` —, `give_up(code)`; `record()` and `progress()` raise `Cancelled`
after their write when the user asked to stop), `release()` (a job marked to stop is cancelled instead),
`cancelled()`, `fail()`. The types are
`import`, `linkcheck` and `mail`. Between jobs, about once an hour (`HOUSEKEEPING_SECONDS`), the worker
runs `app.HOUSEKEEPING` (`Worker.housekeep()`; a failing task is logged and the others run): today
`notify_expiring_keys()`, the request log's upkeep, `recheck_domains()` (ADR 0035), `retire_refused_stems()` (ADR 0045
§2.7), `journal.checkpoint()` and
`failcount.journal_closed_hours()`, `safety_checks()`, `expire_approvals()` and `delete_due_accounts()` (ADR 0086); and every `monitor_seconds` (`app.MONITOR_SECONDS`, from
`PORTAL_MONITOR_MINUTES`; 0: never) `app.MONITORING`, today `monitor.run()` and `recallwalk.run()` (ADR 0074 §3). Timings are constants at the top (`HEARTBEAT_SECONDS` 10,
`STALE_SECONDS` 120, `MAX_ATTEMPTS` 3, `WORKER_ALIVE_SECONDS` 30, `STALLED_SECONDS` 15, expiries 30 minutes
and one day). `worker.py` has `Worker` (`run_once()`, `loop()`, `stop()`), `start_embedded()`, `wake()` and
`main()` (the service: SIGTERM and SIGINT stop it after the item in hand); `IN_WORKER_PROCESS` keeps
`app.py` from starting an embedded worker inside the worker process.

### `mail.py`, `mailtexts.py`, `tokens.py`, `notify.py` — e-mail

[ADR 0004](adr/0004-e-mail.md). `mail.py` reads `PORTAL_MAIL_*` at every call (`settings()`, `problems()`,
`enabled()`: off without a host, and with an error logged once when the settings do not fit together), builds a
message (`message()`: plain text with an HTML alternative, `Auto-Submitted: auto-generated`, a `Message-ID` of
the sender's domain) and sends it over a connection of its own (`send()`): with `starttls` the relay must offer
STARTTLS before any credential is sent, with `tls` the connection is TLS from the start, with `none` there is
neither encryption nor authentication (test relays). The certificate is always verified (`PORTAL_MAIL_CA_FILE`
adds an authority). `MailError.temporary` tells a missing connection, a timeout or a 4xx answer from a 5xx answer
or a refused certificate. `python mail.py test <address>` sends a test message at once and prints the outcome.

`mailtexts.py` holds `TEXTS` (a subject and a plain text per message and language) and `SIGNATURE`;
`compose(template, language, **params)` fills the placeholders (an unknown one stays visible) and makes the HTML
alternative (escaped, links clickable); `language()` maps a page's language to one of `LANGUAGES` (the twelve of ADR
0014: `mail_languages.json` adds the nine besides `pt-BR` and `en-GB` at import; `zh-CN` → `zh-Hans`).
`tokens.py` issues single-use links: `issue(user, purpose)` (the earlier link of that purpose stops working;
only the SHA-256 is stored), `peek()`, `consume()` (atomic: `find_one_and_delete`), `purge()`, `link()`; the
validity comes from `PORTAL_INVITE_HOURS` and `PORTAL_RESET_MINUTES`.

`notify.py` maps each message to a category (`TEMPLATES`, `CATEGORIES`: `account` and `security` always sent,
`jobs` optional and off by default, `alerts` optional and on by default: monitoring, a lapsed domain, a forwarding rule
over the organisation's prefixes), checks the recipient (`reachable()`: enabled, of an enabled tenant;
`wants()`: the user's choice for optional categories), composes the message in the user's language and queues a
`mail` job (`send()`, which never raises: the action that caused the message has happened). `run_mail_job()` (in
`app.JOB_RUNNERS`) skips an account that can no longer receive, sends, puts the job back for `RETRY_MINUTES` (1, 5,
15, 60, 120) after a temporary failure (`Reporter.defer()`), fails it after a permanent one or the last try
(`Reporter.give_up()`, journal `mail-failed` with the template and the relay's answer), and removes `text` and
`html` from the job once it is sent or has failed.

In `app.py`: `send_link()` (issues a link and queues its message; the link is withdrawn when nothing could be
queued), `forgot_password()` (the same answer and at least `RECOVERY_SECONDS` for every input; limits
`RECOVERY_PER_LOGIN` and `RECOVERY_PER_ADDRESS` through `LoginThrottle.over()`), `check_password_link()` and
`set_password_by_link()` (`BAD_LINKS_PER_ADDRESS`; the password set, every other link and session of the account
ended, the user name's sign-in delays forgotten from every address, `clear_user()`), `preferences_of()` and the preferences endpoints, and the calls of
`notify.send()` after a password change, a change of e-mail address, the fifth failed sign-in of an account in 15 minutes (`sign-in-failures`),
an import and a check of every record. `create_user()` invites when asked, mail is on and there is an address, inside
`name_refusals_counted()` (ADR 0036: an organisation's administrator's `users.exists` refusals counted under
`name-taken:<user>`, 5 in 15 minutes (`NAME_REFUSALS`, `PORTAL_NAME_REFUSALS`) → `users.nameLimit` 429 through
`NameLimit`; one for another organisation's name journalled as `user-create-refused` in the operator's trail, and
`name_refusals_today()` counts those of the last 24 hours (`journal.refusals_since()`): 20 (`NAME_REFUSALS_DAY`,
`PORTAL_NAME_REFUSALS_DAY`) → `users.nameLimitDay` 429 with the hours until the oldest leaves the day (ADR 0036 §2.5);
server administrators exempt);
`forgot_password()` sends a link to each account `find_logins()` names;
`reset_user()` sends a link when it can (a new invitation for an invited user) and otherwise makes a temporary
password as before. `users.py` gains the fields `invited`, `language`, `languageChosen` and `notify`, and
`clear_password()`, `find_logins()` (a user name, ignoring case, or every account with an address, ADR 0036), `note_language()` and
`set_preferences()`; `create()` without a password makes an invited account.

### `apikeys.py`, `api_v1.py`, `openapi.json` — the tenant API

[ADR 0005](adr/0005-tenant-api.md). `apikeys.py` keeps the `api_keys` collection: `create(name, scopes, days,
prefixes, tenant, created_by)` checks the name, scopes, days and prefixes (`users._check_scope()`, under the `users`
lock), refuses more than `MAX_ACTIVE_KEYS` active keys per scope and returns `rk_<id>.<secret>` once (only the
secret's SHA-256 is stored); `load(tenant)`, `public()`, `state()` (`active`, `expired`, `revoked`), `revoke()`
(scoped), `authenticate()` (format, id, constant-time hash comparison, state), `count_request()` (a counter per key
and minute in `api_rate`, shared by the replicas; the first request of a minute writes `lastUsed`) and `expiring()`
(takes each key expiring within a week once, atomically). The addresses a key may be used from ([ADR 0076](adr/0076-breached-passwords-and-api-key-addresses.md)
§3): `clean_addresses()` (addresses and networks of both families as networks in CIDR notation, once each; a text is
split on white space; `apikeys.addressInvalid` `{value}` for one that is neither or allows every address, `/0`;
`apikeys.addressTooMany` beyond `MAX_ADDRESSES`, 20), `create(…, addresses)` keeps them on the key (none: the field
absent, any address), `set_addresses(key_id, tenant, values, by)` changes an active key's (`apikeys.notActive`;
`addressesUpdated`, `addressesBy`) and `allowed(doc, address)` checks a call's address (an IPv4 address written as IPv6
is read as IPv4; one that cannot be read is in no network).

`api_v1.py` adds the routes of `/portal/api/v1` to the portal's application. `require_key(scope)` reads the bearer
key, refuses it (401 `api.keyMissing` / `api.keyInvalid`, also for a disabled organisation), refuses a call from an
address the key does not name (403 `api.addressNotAllowed`, `app.client_address()`; before the rate), counts the request (429
`api.rateLimit` with `Retry-After`), checks the scope (403 `api.scope`) and calls `app.set_scope("api:<id>", …)`
with the key's organisation, the role its scopes imply and its prefixes, so `allowed()` and every rule apply. The
handlers use `build_document()`, `store_record()`, `remove_record()` and `label_response()`, which the portal's own
endpoints use too. `openapi.json` is written by hand; `test_api.py` checks it against the routes and validates
answers with its schemas. In `app.py`: the key endpoints (`list_api_keys()`, `create_api_key()`,
`revoke_api_key()`, always in the account's own scope), `notify_expiring_keys()` and `HOUSEKEEPING`.

### `requestlog.py` — the log of resolver requests

[ADR 0006](adr/0006-resolver-request-log.md). The resolver writes the events (`web_server/src/request_log.py`,
section 9); this module reads them through the portal's own client (`store.db().client["resolver_log"]`, read only
for the portal's user). `scope_filter(tenants, tenant, prefixes, whole)` turns the scope of a request into a filter on
the events' company part `cp` (an organisation's prefixes, anchored; for the operator, keys no organisation's prefix
starts; narrowed to the user's own prefixes); `app.log_sees_everything()` is true for a server administrator outside
support access and not limited to prefixes, who sees every event, also those without a key. `list_events(args,
scope)` applies the filters (`from`/`to` as days of `PORTAL_TIME_ZONE`, `code` as an anchor, a key value, a GTIN-13 or
a prefix, `outcome` with `notFound` for the three kinds of 404 and `notServed` for the events with `ns`, a redirect or choice
that did not serve the language or market asked (ADR 0028 §6), `device`, automated requests left out unless asked — the events
recorded before ADR 0006 §11 —, and only events whose `ai` is a primary key, `KEYS` = `gs1.PRIMARY_KEYS`, §12) and pages with
`before` = `<time>|<id>` of the last row. `per_day()` reads `request_daily` for past days and the raw events for today.
`aggregate()` (in `app.HOUSEKEEPING`) takes the `request-stats` lock without waiting (another replica holding it: skip),
counts every day from the one after `requestStats.finalUntil` (the first time, from the oldest event) up to today with
`count_day()` — one `$match` + `$group` by key, outcome, device, form, language and link type, folded in Python into a
document per key and one per day (`|*`) with percentiles of the time taken, written with a run stamp and the day's
documents of other runs removed — then records the last finished day (ten minutes after midnight, yesterday). Section 11 of the ADR: `counts()`;
`_count_groups(match)` groups `request_counts` as `GROUP_ID` groups the events (`n`, `ms` and `msMax` summed and
maxed), and `count_day()`, `collect()` and `per_day()` add them to the events' groups (`_quarters(start, end)`: the
counts of an interval); percentiles stay the events'; the first run starts from the oldest event or count.
`fold_noise()` (in `app.HOUSEKEEPING` right after `aggregate()`, lock `request-fold`) deletes `NOISE` events —
automated, or whose `ai` is not in `KEYS` (absent included; §12) — from `requestLog.noiseFoldedUntil` (`SETTING_FOLDED`;
`requestLog.foldedUntil` before §12, so every counted day is gone through once more) up to the end of
`requestStats.finalUntil`, journal
`requestlog-folded`. `monitor.spikes()` adds the counts' 404s of the last hour (from its first whole quarter).
§14: `collect()` also answers `keyed` (`total`, `days`: the documents per key with `ai` in `KEYS`, today's groups
with an `ai` in `KEY_SET`; the same objects as `total` and `days` outside the whole installation), from which
`overview.usage_and_quality()` takes people's figures and the quality, `usage.noKey` being the installation's total
less `keyed`'s; `monitor.spikes()` matches `ai` in `KEYS` in the events, the counts and the baseline.
`record_api_call()` and `list_api_calls()` keep and list the tenant API's calls (`api_requests`); `api_v1.py` records
each call in an `after_request` hook, with the key seen (also a refused one), the route's template, status and time. A
call without a valid key is counted (ADR 0031 §2.2): an upsert on `b` (`<minute>|<method>|<operation>|<status>`, unique
where present) with `$inc` `n` and `ms` and `$setOnInsert` `t` (the minute), `expiresAt`, `m`, `op`, `s`; a
`DuplicateKeyError` (another replica inserted the minute first) is followed by the same update without upsert. Rows
carry `count` (`n`, 1 for a call stored alone) and, for a counted row, the average `ms`; `api_call_count(query)` sums
`n` (1 where absent) for the overview.

Section 8 of the ADR (item 9.5): rows carry `browser`, `region` and `city`; `event_query()` filters `browser`
(`BROWSERS`) and `country`; `count_day()` and `collect()` group also by `br`, `c`, `rg` and `ci` (`GROUP_ID`,
`_group_doc()`), so the aggregates gain `browser`, `country` and `place` (`"country|region|city"`, the 20 most
frequent). The retention: `global_days()` (the setting `requestLog.days`, else `RESOLVER_LOG_DAYS`; 0 when the log is
off), `tenant_days(tenant)` (the tenant's `logDays`, never more than the global), `days_for(tenant_id, tenants)`,
`set_global_days()` and `set_tenant_days()` (`RetentionError`: `requests.retentionInvalid` with `max`,
`requests.retentionOff`), `apply_retention()` (in `app.HOUSEKEEPING`, the `request-retention` lock without waiting:
deletes events and API calls older than the global, then each tenant's older than its fewer days, by its prefixes) and
`space(scope)` (`collstats` of the collection for the whole log; an estimate for a scope; `None` sizes on mongomock).
Section 9 (finding F1): `_collstats()`, `used_bytes(stats)` (`storageSize − freeStorageSize + totalIndexSize`),
`max_bytes()` and `set_max_megabytes()` (the setting `requestLog.maxBytes`; `MEGABYTE` = 1,048,576;
`requests.spaceInvalid` with `max` = `MAX_MEGABYTES`), `space_share()` and `apply_size_limit()` (in `app.HOUSEKEEPING`
after `apply_retention()`, the `request-size` lock without waiting: beyond the limit, the oldest events down to
`TRIM_TO` of it, estimated from the average event, and a journal event `requestlog-trimmed`).
The portal's database user may delete events (`db_init.PRUNE_ROLE`) but neither insert nor change them.

Rows carry `notServed` (the event's `ns`, a list; ADR 0028 §6), and the CSV a column `notServed` after `level`.
Rows carry `dates` (the event's `dt`, `off`, `ended` or `scheduled`; [ADR 0077](adr/0077-link-validity-dates.md) §8,
[ADR 0078](adr/0078-records-switched-off-and-recalls.md) §3.4), the CSV a column `dates` after `notServed`, and
`outcome=dates` selects the events whose links were outside their dates (`ended`, `scheduled`) and `outcome=off` those
that reached a record switched off. Rows carry `recall` (the event's `rc`, `product` or `batch`; ADR 0078
§5.6), the CSV a column `recall` after `dates`.
Section 10 of the ADR (the map): rows carry `latitude` and `longitude` (the event's `ll`), and the CSV too;
`places(args, scope)` counts the filtered requests per country and per place (country, region, city) with the
place's position, the `MAX_PLACES` (5,000) most frequent, for `GET /requests/places`.

### `overview.py` — the overview

[ADR 0007](adr/0007-overview-indicators.md). `period(days)` checks the period (7, 30 or 90; `PeriodError`, answered
422 `overview.badPeriod`) and gives its dates and the previous period's in `PORTAL_TIME_ZONE`. `build()` puts the
groups together from what `app.overview_data()` gathers for the scope of the request (`request_log_scope()`,
`visible_records()` — the record list's own function, or `None` when the resolver cannot be read —, the last check of
every link limited to `allowed()`, `overview_operation()` and, for administrators, a function giving the governance
group). `usage_and_quality()` reads `requestlog.collect(scope, whole, first, last)`: the aggregates of the period's
past days (per key, folded with `_add()`; for the whole installation the totals come from the `|*` documents, so
requests without a key count) and today's raw events grouped the same way; usage counts people (`total − automated`),
quality every request. `record_quality()` counts the records, keys by type, `noKeyRecord`, `breaksRules`, records
without a description, keys nobody scanned in the period and records with link problems. `governance()` reads
`journal.counts(scope, start, end, allowed)` (actions, and record changes per user, within the user's prefixes), the
accounts of the scope by role, the API keys (active, expiring within 14 days) and `api_requests` (calls, refused, each
counted document for its `n`: `requestlog.api_call_count()`); `journal.counts()` counts an event with a `count` field
(failed sign-ins naming no account, an hour at a time: `failcount.py`) for that many.
`summary_rows()` and `tables()` turn an answer into rows labelled with the texts the browser sends (the message codes
when none are sent); `write_csv()` and `write_xlsx()` make the files (cells protected, sheet names cleaned for Excel).
`api_v1.v1_stats()` serves `usage`, `quality` and `records` to keys with `stats:read`.

### `monitor.py` — monitoring and alerts

[ADR 0008](adr/0008-monitoring-and-alerts.md). `run()` takes the `monitor` lock without waiting (another replica: the
round is skipped) and calls `_run(now)`: `check_resolver()` (`requests.get` of `PORTAL_MONITOR_URL` and of the probe,
redirects not followed; the `failures` counter makes an alert only after `FAILURES_BEFORE_ALERT` rounds),
`check_settings()` (the resolver's `GET /heartbeat` through the proxy, `heartbeat_url()`: an alert at once while it
says `"settings": "stale"`, templates `alert-settings-stale` and `alert-settings-current`; unknown when it does not
answer or has no `settings`; finding F-033, ADR 0053), `check_backup(now)` (the setting `backup.last` the backup script writes), `check_certificate(now)` (once an hour;
`tls_expiry(host)` opens a verified TLS connection: `SSLCertVerificationError` is an alert, any other error unknown)
`_update_space(now)` (`check_space()`: the request log's `space_share()` — alert from `SPACE_ALERT` %, a message at
each new step of `SPACE_STEP` kept in `notifiedLevel`, no reminder, resolved below `SPACE_ALERT`; ADR 0006 §9),
`check_gcp_table(now)` (`gcp_age()`: the days since the date GS1 gave the list in use against `gcp_days()`,
`PORTAL_MONITOR_GCP_DAYS`; unknown without a list or at 0; reminded every `GCP_REMIND_DAYS`, `_update(remind_hours=…)`),
`check_journal()` (`journal.last_verification()`, the setting `journalVerified` that `journal.checkpoint()` writes once a
day and `journal.record_verification()` brings up to date after an administrator's verification: an alert while a chain
is broken, templates `alert-journal` and `alert-journal-ok`, the first ten broken chains in `detail.broken`; unknown
before the first verification; ADR 0026 §2.5), `check_secrets()` (once an hour, `SECRETS_EVERY`: the setting `security.examples`
that `portal-db-init` writes and the first user, `PORTAL_ADMIN_USERNAME`, verified against the example password; an
alert while a name is found, ok in development, unknown before a record; templates `alert-secrets` and `alert-secrets-ok`,
reminded every `SECRETS_REMIND_DAYS`; ADR 0062), `check_hostname()` (once an hour, `HOSTNAME_EVERY`: `forged_answer()`
asks `http://` and `https://` + `tls_host()` with the `Host` `FORGED_HOST`, redirects not followed; an alert while a
`Location` or `Link` header names it, unknown when neither scheme answers or the host is local; templates
`alert-hostname` and `alert-hostname-ok`, reminded every `HOSTNAME_REMIND_DAYS`; ADR 0039 §2.4) and `spikes(now, tenants)` (the last hour's `o: "unknown"` grouped by key, bucketed by `requestlog.owner_of()` into
the installation and each organisation, against the usual hour from `request_daily` of the 7 days before). `_update()`
stores each state in `alerts` and decides the message: into alert → the alert template; still in alert after
`REMIND_HOURS` → again; back to `ok` → the resolved template (none for spikes; `unknown` never resolves). `recipients()`
are the enabled server administrators or an organisation's administrators; `notify.send()` applies the category
`alerts` and each user's choice. `states(tenant, server_admin)` gives the scope's active alerts (the overview's
`records.alerts`, and `operation.alerts` for a server administrator) and, for a server administrator outside support
access, `operation.checks`. `run()` returns only the messages sent, so the worker's log stays quiet when nothing
changes. **Alert history** ([ADR 0013](adr/0013-administration-and-navigation.md)): `_remember()`, called by
`_update()`, inserts into `alert_history` when a check goes into alert (`_id` `<check>@<time>`, `check`, `kind`,
`tenant`, `raisedAt`, `endedAt` None, `detail`, `expiresAt` = raised + `HISTORY_DAYS`) and closes the open entry when it
leaves (`endedAt`, `endedAs`); a database error is logged, never stops the round. `history(tenant, server_admin,
only_tenant, kind, since, until)` lists them, newest first, in the caller's scope.

### `domains.py` — organisations' own domains

[ADR 0009](adr/0009-tenant-domains.md). `clean_name()` (IDNA, host name rules, not the installation's), `clean_stem()`
(one to three segments; not an AI; not a first segment in `RESERVED_STEM` — `api…`, `swaggerui…`, `portal`, `home`,
`.well-known`, any case — which the installation's proxy gives to something other than the resolver, ADR 0045),
`clean_mode()`; `create()`, `update()` (mode, stem, `defaultFor` checked by `_check_defaults()`: the organisation's
prefixes, or for the operator none of an organisation's, one domain per prefix), `remove()`, all in the scope of the
account (`app.domain_scope()`, read only during support access: `ReadOnlySupport`, 403 `domains.readOnly`).
Claims and lapsed domains ([ADR 0035](adr/0035-domain-claims-and-lapsed-proofs.md)): `create()` makes a claim under
`pending_id(name, tenant)` (`"<name> <tenant or ->"`) with `name` and `expiresAt` (`PENDING`, `PORTAL_DOMAIN_CLAIM_DAYS`, 7 days; TTL index), refused
(`domains.exists`) when the scope has the name already or another scope verified it and it has not lapsed (`_taken()`);
`_live()` leaves out claims whose time is up before MongoDB deletes them; `get(name, tenant)` finds the scope's domain or
claim by name; `name_of(doc)`. `verify()` looks for `gs1resolver-verify=<token>` among
`txt_records("_gs1resolver.<domain>")` (dnspython; the tests replace it) and returns `(domain, replaced)`: a claim found
is written under the key `<name>` (verified, no `expiresAt`) and the other claims of the name are deleted; another
scope's domain of that name refuses it (`domains.exists`) unless lapsed, when it and its host report are deleted
(`replaced`, journalled `domain-released` by the route); a verified domain found is seen now and no longer lapsed.
`recheck_all()` (through `app.recheck_domains()` in `app.HOUSEKEEPING`) looks at each verified domain's record once a
day: found, `seenAt` and no `lapsedAt`; missing for `LAPSE` (`PORTAL_DOMAIN_LAPSE_DAYS`, 7 days) since `seenAt` (or `verifiedAt`), `lapsedAt` is set
and the domain returned. `usable(doc)` (verified, not lapsed) decides what `verified()`, `default_for()` and
`label_base()` offer. `upgrade()` (at start-up, idempotent) gives every document its `name` and turns an unverified one
into a claim. `retire_refused_stems()` (through `app.retire_refused_stems()` in `app.HOUSEKEEPING`; ADR 0045 §2.7,
F-027's residual (3)) empties each stored stem `clean_stem()` refuses, the update conditioned on the stem read (a stem
changed meanwhile is left), and returns `[{"name", "tenant", "stem"}]`; the app function logs a warning and journals
`domain-update` by `-` in the scope's trail for each. `app.recheck_domains()` also runs `sso.recheck_proofs()` and, for each domain or proof that lapsed,
journals `domain-lapsed` (by `-`, in the scope's trail) and sends `alert-domain-lapsed` to `monitor.recipients()`, or for a
lapsed approval `alert-approval-lapsed` (ADR 0035 §2.7). `days_setting(name, default, low, high)` reads the periods from
the environment (`PENDING`, `LAPSE`, and `APPROVAL`, `PORTAL_SSO_APPROVAL_DAYS`, 365 days; ADR 0035 §2.6).
`label_base(anchor, tenant, choice, installation)` gives the address in front of the GS1 path: the default domain of
the record's company part (`default_for()`, longest prefix), the installation's, or a verified domain of the scope
(else `domains.unusable`); `app.link_base()` uses it for the editor's preview, labels, the record's `digitalLink` and the
tenant API. `check()` requests through the domain with `probe()` (`outbound.request()`: no redirects followed, private
addresses refused, the address checked contacted, ADR 0029): the description file at the domain's root, or a redirect of a code of the organisation to
the installation's same path and query. Section 7 of the ADR: `certificate(doc, host)` (the card's state: `None` for
a domain not verified or redirected, `pending` until the host reports, `served` with `until`, `failed` with `error`,
`attempts` and `nextAttemptAt`), `host_states(names)` and `with_hosts(docs)` (the reports in `domain_hosts`, written
by `scripts/custom-domains.sh` only), `host_run()` (`domains.hostRun`; `late` after `HOST_RUN_LATE`, 15 minutes);
`remove()` also deletes the domain's report.

### `branding.py` — brands of the item's page

[ADR 0011](adr/0011-item-page.md). One document per prefix in `branding` (`_id` the prefix or `*`), owned by the
organisation whose prefixes cover it (`owner()`, at query time: a moved prefix takes its brand along; a `tenant` field
of earlier versions is ignored and removed on saving). `_check_prefix()`:
an organisation brands one of its prefixes or a longer one; a server administrator (outside support access) the
operator's (overlapping no organisation's, `tenants.overlap()`) and `*`. `read_logo()` takes base64 (a `data:` URI or
bare), at most `MAX_LOGO_BYTES` (200 KB), opened and verified by Pillow, PNG, JPEG or WebP only (SVG refused), at most
`MAX_LOGO_PIXELS` (2000) a side, and gives `{type, data, etag, width, height}`. `save()` keeps what the body leaves out
(`"logo": ""` removes the logo); `public()` never gives the bytes (`logo.url` is the portal's preview,
`/portal/api/branding/<prefix>/logo`; the resolver serves the same bytes at `/_brand/<prefix>`). `app.py`:
`branding_scope()`, the four routes; `landing_link()` (a `gs1:defaultLink` to `gs1.landing_url()`, on the record's
domain) added by `build_document()` when `landingPage` is set, the default type then `gs1:defaultLink`;
`gs1.is_landing()` recognises it (imports read a row of that type to the page back as the option; the key's own record
gets its own page). **Explicit default links** ([ADR 0011 §8](adr/0011-item-page.md#8-amendment-of-17-october-2026--the-items-page-per-record-item-91),
item 9.1): each record chooses. `gs1.explicit_default_links(links, type)` copies a record's default targets as
`gs1:defaultLink`; `gs1.record_view(links, key_default)` gives what the portal shows — the targets (copies and the
page hidden, a `gs1:defaultLink` to an address of its own kept as a target), default first, whether the page is the
default target, the record's own default type — and is used by `get_record()` (with `explicitDefaults`,
`keyRecordLanding` and each other record's `landingPage`), the tenant API, exports (the page as a row, no copies) and
the link check (every `gs1:defaultLink` left out). `store_record()`: in a key whose default type is `gs1:defaultLink`, a
record without its page gets copies; a record taking its page in a key without them first calls
`turn_to_explicit_defaults()` (each other record `PUT` with copies of its links of the key's default type, after
`rewrite_refusals()`; `record.rewriteRefused` when one would be refused, nothing written). Imports: keys stored with
explicit default links or with a page in the file skip the shared-default checks and are compared in the stored form.
`domains.still_held()` reads a domain's default prefixes against what its organisation holds now.

### `sso.py` — single sign-on

[ADR 0012](adr/0012-single-sign-on.md), [ADR 0025](adr/0025-sso-domain-proof-and-subject.md). Configurations in `sso`
(`_id` the tenant or `operator`): `save()` (issuer checked by `check_url()` — https and a public address unless
`PORTAL_SSO_ALLOW_INSECURE` —, client ID, the secret kept when not given, `clean_domains()` refusing a domain another
configuration has proved, complete when `enabled`, the proofs of the domains still listed kept, the configuration's
`token` made once, `emailVerifiedOptional`; the secret stored `sealed.seal()`ed for `_place(scope)`, ADR 0044),
`remove()`, `public()` (never the secret: `secretSet`, `secretUnreadable` when `client_secret()` gives `None`;
`domainStates` with each domain's proof and its TXT record), `note()` (last sign-in or failure), `client_secret()` (the
secret opened; `""` without one), `seal_stored()` (at start-up: a secret in clear or of an earlier key sealed with the
current key, `update_one` only where the stored value is the one read), `has_secrets()`. Domains: `proved()` (the listed domains with a proof),
`proved_elsewhere()`, `verify_domain()` (the TXT record `_gs1resolver.<domain>` = `gs1resolver-sso=<token>`, read with
`domains.txt_records()`), `approve_domain()` (a server administrator's; refused while `accounts_elsewhere()` finds
accounts of another organisation at the domain); both return `(configuration, released)`: `_add_proof()` removes a
lapsed proof of the domain from other configurations (ADR 0035); `proved_elsewhere()` ignores lapsed proofs;
`recheck_proofs()` (housekeeping) looks at each proof's record once a day, recording `seenAt` and, missing for
`domains.LAPSE`, `lapsedAt` (a lapsed proof still signs people in); an approval or a proof of the upgrade whose record
is found becomes a DNS proof (`was`), otherwise lapses `domains.APPROVAL` after its `at` (`checkedAt`: last looked for;
ADR 0035 §2.7); `public()` gives such a proof's end as `lapsesAt`; `upgrade()` (at start-up: configurations without
`proofs` get one `upgrade` proof per listed domain); `for_email()` and `password_off_for()` (never for the operator's users) read proved
domains only.
The provider: `discovery()` and `_keys()` cached an hour (`forget()`), the keys read again once for an unknown key ID;
every request to it (`_get_json()`, the token exchange) goes through `_send()` → `outbound.request()` (ADR 0029:
the address checked contacted; a private one is `sso.issuerPrivate` unless `PORTAL_SSO_ALLOW_INSECURE`);
`start()` puts `state`, `nonce` and the PKCE verifier in the signed session cookie and gives the authorization address;
`finish()` checks the state and its age (10 minutes), opens the secret (`sso.secretUnreadable` before any request
when it does not open), posts the code with the secret and the verifier, `verify()`s the
ID token (algorithm among `ALGORITHMS`, key, issuer, audience, expiry with 60 s leeway, nonce, `azp`), and finds the
account by e-mail in the configuration's organisation (searched there only: an address may be used once per organisation, ADR 0036; a proved domain, `email_verified` true — or absent with
`emailVerifiedOptional` —, not disabled), then `users.bind_sso()`: bound to the token's `iss` and `sub` at the first
sign-in, `sso.subjectMismatch` for another subject of that issuer, `sso.subjectTaken` for a subject bound to another
account; it returns the subject for the journal. Errors are `SsoError(code, detail)`. In `app.py`: `open_session()` shared with the password sign-in, with `via` `"sso"` (`session["via"] = "sso"`, no
temporary-password change after it), the routes below, `auth.ssoRequired` once the password is right, and
`export_limit()`/`export_refused()` reading `exportlimits.effective()` (below).

### `epc.py`, `epc_schemes.json` — EPCs for RFID and NFC

[ADR 0010](adr/0010-label-studio.md) section 8 (item 9.10). The inverse of the resolver's decoder, from the same TDT
artefacts: `encode(ai, value, qualifiers, prefix_length, filter)` builds the record's GS1 Digital Link path
(`path_of()`: the key and the EPC qualifiers 21, 254, 8011; a GLN without extension gets `/254/0`), tries each scheme of
`KEY_SCHEMES[ai]` in order, matches the GS1_DIGITAL_LINK option of the prefix length, runs its EXTRACT rules and the
BINARY level's FORMAT rules (`_call()`: SUBSTR, CONCAT, GS1CHECKSUM, URL and URN encodings), writes the BINARY grammar
(`_binary()`: numbers in their bit length, a number without fixed width without leading zeros, characters at 6 or 7
bits padded right; the result must match the option's pattern) and the TAG_ENCODING and PURE_IDENTITY grammars
(`_text()`, each checked against its pattern). The first scheme that accepts the values wins. `missing()` says what a
record lacks first (`MINIMUM`); `sgtin()` keeps the GTIN's checks; `prefix_length_of()` finds a prefix length from a
list of prefixes. `epc_schemes.json` holds the four levels of the 19 schemes before TDS 2.0 that have a GS1 Digital Link
equivalent; `python portal/tools/gen_epc_schemes.py [--check]` writes or checks it against `web_server/src/tdt`.

### `forwarding.py` — forwarding to other resolvers

[ADR 0018](adr/0018-forwarding.md). `fallback()` / `set_fallback(enabled, url, user, own_hosts)` keep the resolver of
last resort in the setting `forwarding.fallback` (`{"enabled", "url", "updated", "updatedBy"}`; off with
`DEFAULT_FALLBACK`, `https://id.gs1.org`, until set; an empty address means it). `rules()`, `rule(prefix)`,
`save_rule(prefix, data, user, own_hosts, new)` and `remove_rule(prefix)` keep the collection `forwarding_rules`
(`PREFIX`: 3 to 12 digits; `MODES`: `path`, `fixed`; the note's spaces tidied, `MAX_NOTE`). `check_target()` accepts an
`https` address of at most `MAX_URL` characters, without credentials or spaces, that passes `gs1.target_host_problem()`
(its code and the address otherwise, [ADR 0037](adr/0037-target-addresses.md)), whose host is not in `own_hosts`
(`app.forwarding_own_hosts()`: the installation's host and every verified domain). `overlaps(prefix, tenants)` names
the organisations whose prefixes overlap a rule's. `group(keys, total, before, top)` gives the overview's Forwarding
group from `requestlog.collect()`'s counts per key, matched against the current rules with `rule_of()` (the longest
prefix). `ForwardingError` carries the message code (`app.on_forwarding_error`: 422, 404 for `forwarding.unknownRule`).
`covered(prefix, tenant)` gives the organisation's prefixes a rule's overlaps (one starts with the other; `overlaps()`
is built on it); `destination(rule)` is where a rule sends its codes, `(target, mode)` while it is on, else `None`;
`changes_destination(before, after)` tells whether a change (created: `before` `None`; removed: `after` `None`) changes
that. `app.tell_forwarded(action, detail, before, after)`, called by the three rule routes after the operator's event,
journals the same event in the trail of each organisation `covered()` names (by the operator) and sends its
administrators (`monitor.recipients()`) `forwarding-on` (`prefix`, `target`, `organisation`, `prefixes`, `at`) or
`forwarding-off` (the destination it had) when the change does ([ADR 0046](adr/0046-forwarding-tells-organisations.md),
finding F-028); it returns the organisations' names. `newly_covered(previous, tenant)` gives the rules switched on
that cover prefixes the organisation has now and did not have in `previous`, each with those prefixes;
`app.tell_covered(tenant, previous)`, called by `create_tenant()` and, when the prefixes changed, `update_tenant()`
after the operator's event, journals `forwarding-covered` (`prefix=… target=… prefixes=…`) in the organisation's trail
(by the operator) and sends its administrators `forwarding-covered` (`prefix`, `target`, `organisation`, `prefixes`,
`at`) for each ([ADR 0054](adr/0054-forwarding-tells-new-prefixes.md)); it returns the rules' prefixes.
`app.tell_support(tenant, reason)`, called by `open_support()` after the `support-open` event, sends the
organisation's administrators `support-open` (`admin`, the server administrator; `organisation`, `reason`, `at`), in
*alerts* ([ADR 0068](adr/0068-support-access-tells-organisations.md)); `{user}` stays the recipient's own name.

### `appearance.py` — the installation's appearance

[ADR 0019](adr/0019-appearance.md). The setting `appearance` (`{"title", "colour", "action", "accent", "logo": {"type",
"data", "etag", "width", "height"} | None, "icon": (the same) | None, "updated", "updatedBy"}`; absent: `ORIGINAL`, whose title is *GS1 Digital Link Resolver Suite CE*, ADR 0024).
`current()` gives it (with the images' bytes), `public(doc)` what every page needs (the title, `title_of(doc)`: the stored one, else the original's, also when the
stored one is a former default of `FORMER_TITLES` — *GS1 Resolver Community Edition*, which `save()` stored for an empty
title before ADR 0024; the colours or the original's; `logo`: the address `appearance/logo?v=<etag>` or `logo.svg`, `icon`: `appearance/icon?v=<etag>` or
`favicon.png`, `customLogo`, `customIcon`, `original`, `defaults`, `updated`, `updatedBy`). `save(data, user)`
folds the title's spaces (1 to `TITLE_MAX`, printable; empty or absent: `title_of()` of the stored one), takes each colour as `#RRGGBB` (upper case;
absent: the stored one), refuses a main or action colour on which white text has less than `MIN_CONTRAST` (4.5:1,
`contrast()`: WCAG 2.1) with `appearance.colourContrast` / `appearance.actionContrast` (`ratio`, `min`), and takes the
logo and the icon (`IMAGES`) through `branding.read_logo()` (base64 or a data URI replaces one, `""` removes it, absent
keeps it). `page(text)` puts the title, `data-product`, the header's logo and the icon's `<link>` into one of the
portal's pages (`app.static_page()` serves `index.html`, `login.html`, `privacy.html` and `about.html` through it; unchanged for the
original). `reset()`
removes the setting; `css(doc)` writes the pages' design tokens (`--gs1-blue`, `--gs1-blue-dark` = `darker(colour, .33)`,
`--gs1-orange`, `--action`, `--action-dark` = `darker(action, .18)`), a comment only for the original. `UserError` carries
the message code (422).

On the pages, `appearance.css` is linked after `app.css` and `appearance.js` loaded after `i18n.js` (index, sign-in,
privacy notice); `i18n.js` starts from the page's `data-product`; `Appearance.show(found)` sets the header's logo, the
icon's `<link>` and `I18N.setProduct(title)`, after which `t()` puts
the title in place of `GS1 Digital Link Resolver Suite CE` in every template **before** its `{placeholders}` are filled (a
parameter can still name the original) and `.product` elements show it. The screen (`#appearance`, app.js
`loadAppearance`, `previewAppearance`, `saveAppearance`, `resetAppearance`) reloads `appearance.css` with a new query
after a change. `home.js` (`showAppearance()`) reads `/portal/api/appearance` and adds `/portal/appearance.css` (and
the operator's logo and icon) when it is not the original.

### `about.py` — the About page's facts

[ADR 0024](adr/0024-name-and-about.md). `build()` (cached for the process) reads `version.json`, which a stage of
`portal/Dockerfile` writes when the image is built (`python about.py write /version.json` on the checkout's `.git`,
given by `docker-compose.yml` as the additional context `git-dir`; the final image receives the file alone); without a
file holding a commit it asks `from_git()` in the portal's folder (`git describe --tags --always`, `git log -1
--format=%H %cI`, `git remote get-url origin`, 5 s each); without git, `{}`. `clean()` keeps only `version`, `commit`
(lower-case hex), `date` (ISO 8601) and `repository`, each of its expected shape. `public_address()` makes the origin a
public `https://` address — an `ssh://` or scp-like `git@host:owner/repo` rewritten, user names, passwords and tokens
dropped, `.git` removed — and refuses local paths, `localhost`, IP addresses and names without a dot (then
`OFFICIAL_REPOSITORY`). `components()` reads `third_party.json` (`GROUPS`: `gs1`, `platform`, `libraries`, `data`);
`facts(operator)` is the answer of `GET /portal/api/about`. A missing or broken file, an absent git or a strange address
never stop the portal. `about.js` draws the page: the documents and `LICENSE` at `{repository}/blob/{commit}/…`
(the default branch `master` without a commit), every value as text, only `https://` addresses as links.

### `privacy.py` — the privacy notice

[ADR 0017](adr/0017-privacy-notice.md). `current()` (the newest version or `None`), `version(n)`, `history()` (newest
first, without the texts) and `publish(text, note, user)`, which inserts `{_id: n + 1, text, note, at, by}` into
`privacy_notice` — line breaks as `\n`, control characters other than tab refused, the note's spaces tidied; another
administrator's version of the same number gives `privacy.conflict` (the `_id` is the lock). `PrivacyError` carries the
message code. Nothing updates or deletes a version.

### `gcp.py` — GS1's GCP length table

[ADR 0015](adr/0015-gcp-length-table.md) (item 9.9). `parse(data)` takes GS1's `GCPPrefixFormatList` as gzip or plain
XML (at most `MAX_XML_BYTES` once decompressed; a DOCTYPE or ENTITY refused before parsing; `iterparse`), checks the
root, its `date` (normalised to UTC with a Z), that only `entry` elements follow, each with a `prefix` of 1 to 12 digits
and a `gcpLength` in `LENGTHS` (0, 6–12), no prefix twice, at least one, and returns a `Table` (`date`, sorted
`prefixes`, their `lengths` as bytes; `length_for(digits)` tries the longest head first). Errors are `GcpError(code,
**params)` (`gcp.notXml`, `gcp.doctype`, `gcp.root`, `gcp.date`, `gcp.element`, `gcp.entry` with `prefix`, `length` and
`number`, `gcp.duplicate`, `gcp.empty`, `gcp.tooLarge`, `gcp.older`). `save(table, user, force)` refuses a list older than
the one in use unless forced and replaces the single document `current` of `gcp_table` (`date`, `count`, `lengths`,
`sha256`, `uploadedBy`, `uploadedAt`, `data`: the `prefix length` lines, gzip). `current()` keeps each process's copy and
reads the stored one again when its checksum changed (looked at most every `RECHECK_SECONDS`); `forget()` drops it.
`lookup(anchor)` uses the digits that start `gs1.company_part()`; `check_prefix(prefix)` gives `ok`, `longer`, `shorter`,
`notGcp` or `unknown`. `python gcp.py load FILE|- [--force]` and `python gcp.py info` in the portal's container.

### `legacy.py` — records outside the rules

[ADR 0056](adr/0056-records-outside-the-rules.md) (residuals of findings U-004 and U-003). `rows(lines, tenants, operator_hosts)` takes
the data entry API's summary with links (`GET /summary?links=true`) and returns one row per problem — `problem`,
`anchor`, `qualifiers` (element strings), `organisation` (the name of the organisation whose prefix holds the anchor,
`""` for the operator's and for anchors of another shape), `linkType`, `target` —, anchors first (one row per anchor),
then targets in the summary's order. `anchor_problem(anchor)` gives `anchorShape` (`gs1.split_anchor()` refuses it) or
`keyValue` (`gs1.normalise_key()` refuses the value or would store another); `target_problem(href)` gives
`targetNotHttps`, `targetHost` (`link.urlUserInfo`, `link.urlAddress`, `link.urlHost` of `gs1.normalise_url()`) or
`targetForm` (anything else it refuses, and spaces around the address, which the data entry API refuses as sent);
a target it accepts is `targetNotListed` when the list of the organisation holding the key (`targetHosts`; the
operator's, `operator_hosts`, for keys no organisation holds) is not empty, applies to the link (`targetHostsScope`,
`operator_scope`; `targets.applies()`) and `targets.allowed()` refuses it
([ADR 0037](adr/0037-target-addresses.md) §2.4); a safety-critical target of an owner without a list is
`safetyNoList` while the installation requires one (`required`; [ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §2.4).
The record's own page (`gs1.is_landing()`) is skipped. `counts(rows)` gives `total`, `anchors`, `targets` and
`byProblem`; `write_csv()` and `write_xlsx()` write every row with the labels the browser sends (`legacy.col.*`,
`legacy.problem.*`, `legacy.sheet`), cells through `sheet.protect()` (and `sheet.xlsx_text()` for the workbook).
`SCREEN_ROWS` (20) rows go to the screen. It writes nothing.

### `failcount.py` — failed sign-ins naming no account, counted

[ADR 0031](adr/0031-request-limits.md), section 2.3 (finding F-013). `note(kind, address)` adds one to the document of
the kind and the current hour in `anonymous_failures` (`_id` `<kind>|<hour>`; `$inc n`, `$setOnInsert` `kind`, `hour`,
`journaled: false`, `expiresAt` seven days and an hour later) and keeps the first `SAMPLE` (10) addresses (`$addToSet`
only while `addrs.9` does not exist); it never raises. Kinds (`KINDS`): `sign-in` (`app.login()`: no account of that
name, or an empty one) and `sso` (`app.sso_callback()` when the session holds no single sign-on in progress).
`journal_closed_hours()`, in the worker's hourly housekeeping (`app.HOUSEKEEPING`), claims each counter of a finished
hour (`find_one_and_update` `journaled: false → true`, oldest first), writes `journal.append("login-failed", "-",
detail=detail_of(doc), count=n)` in the operator's trail and gives the counter back when that write fails; it returns
the events written. `detail_of()` gives the count, the hour in UTC and the addresses (`and others` when the sample is
full).

### `exportlimits.py` — limits on exports

[ADR 0012](adr/0012-single-sign-on.md), section 8 (item 9.8). `maximum()`/`set_maximum()` (setting `exports.maximum`,
0 to `MAX_ROWS` or `None`), `limits_of(tenant)` (the tenant's `exportLimits`, or the setting `exports.operator` for
`None`) and `set_limits(tenant_id, {role: n|None})` (`ROLES`: `reader`, `editor`, `api`; an organisation's never above
the maximum), `effective(tenant, role)` (the lower of the role's limit and the maximum; an organisation's `admin` the
maximum; the operator's roles their own limit, its `admin` none), `describe()` for the organisation's page, and
`parse_env()`/`seed_from_env()` (`PORTAL_EXPORT_LIMITS` copied once into the operator's and every existing
organisation's limits, setting `exports.seeded`), called by `app.py` at start-up. Errors are `LimitError(code,
max=…)` (`exports.invalid`, `exports.maximumInvalid`), answered 422.

### `resolution.py` — the strict mode for safety-critical link types

[ADR 0022](adr/0022-answering-level.md), section 2.4. `SAFETY_CRITICAL` (the five types; the resolver's
`web_server/src/resolution.py` holds the same list, `test_strict_mode.py` keeps them equal), `strict(tenant_id)`
(`{strict, types, updated, updatedBy}`: the tenant's `strictSafety`, `strictSafetyUpdated`, `strictSafetyBy`, or the
setting `resolution.strict` `{enabled, updated, updatedBy}` for `None`, the operator's scope) for the organisation's
page, and `set_strict(tenant_id, enabled, user)` → (the setting, whether it changed). Errors are
`ResolutionError(code)` (`resolution.invalid`), answered 422.

### `breached.py` — passwords found in breaches

[ADR 0076](adr/0076-breached-passwords-and-api-key-addresses.md) §2. `words()` reads `breached_passwords.txt.gz` once
per process into a frozen set (about 46,800 passwords of at least 12 characters, in lower case); `found(password)`
compares in lower case. `tools/build_breached_list.py <xato file> <ncsc file> [--check]` builds the list from SecLists'
`xato-net-10-million-passwords-1000000.txt` and `100k-most-used-passwords-NCSC.txt`, their SHA-256 pinned, compressed
without a time stamp (the same files give the same bytes). `app.py` refuses a breached password with 422
`password.breached` in `change_password()` and `set_password_by_link()` (the link kept), `_bootstrap_admin()` logs a
warning and creates nothing, `create_user.py` exits; `login()` marks an account whose correct password is in the list
(`users.mark_breached()`: `mustChange` true, `mustChangeReason` `breached`, journal `password-breached` once), which
`GET /config` gives as `mustChangeReason` and the *Options* dialog's note follows; `users.set_password()` clears it.

### `totp.py`, `secondfactor.py` — the second factor at sign-in

[ADR 0072](adr/0072-second-factor.md). `totp.py` holds only the algorithm: `new_secret()` (20 random bytes, base32),
`code_at(secret, step)` (RFC 6238: HMAC-SHA1, 6 digits, 30-second steps), `check(secret, value, after, now)` (the step
before, the current and the one after; returns the step matched, never one at or before `after`), `uri()` (the
otpauth address of the QR code), `grouped()`, `new_recovery_codes()` (ten of 10 base32 characters, `ABCDE-FGH23`),
`clean_recovery()` and `digest(code, key)` (HMAC-SHA256). `secondfactor.py` keeps it in the account under the users
lock: `begin()` (a pending secret, sealed for `totp:<user>:<uid>`), `confirm()` (with a code: the second factor and its
recovery codes' digests; `secondFactor.codeWrong`, `secondFactor.setupExpired` after 15 minutes),
`new_recovery_codes()`, `remove()`, `verify(user, value)` (→ `"code"`, `"recovery"` or `None`, and the recovery codes
left: a code's step is remembered, a recovery code used up), `state()`, `required_setting()` / `set_required()` (the
tenant's `secondFactorRequired`, or the setting `second-factor-required` for the operator), `required(account)`
(server administrators always; editors and administrators when their organisation requires it) and `missing()`.
`app.py` holds the pending sign-in in the signed cookie (`second`: user, password fingerprint, time; 5 minutes),
`POST /login/code`, the routes of the Options and the requirement in `require_login` (`g.must_setup`,
`SETUP_ALLOWED`). Errors are `SecondFactorError(code)`, answered 422.

### `safetylinks.py` — safety-critical links as a class

[ADR 0073](adr/0073-safety-critical-links.md). `is_critical(linktype)` (the five types of `resolution.SAFETY_CRITICAL`, in
any case, with or without `gs1:`), `changes(before, after)` (the safety-critical links added, removed or kept with
another address, by `gs1.link_key()`; a new `validUntil` is a change, and a change of a dated link carries
`validFrom`, `untilBefore` and `untilAfter`: ADR 0077 §6.2), `line()` (the dates in UTC when there are some),
`record_text()`, `tell()` (`safety-link-changed` to
`monitor.recipients()` of the scope) and `tell_import()` (`safety-links-imported`, one per scope, at most `MAX_LINES`
lines). `app.tell_safety_changes()` is called by `store_record()` and `remove_record()` after the write; during an
import (`g.safety_batch`, set by `run_import_job()`) the changes are gathered and told once at its end. The scheduled
checks: `frequency()` / `set_frequency()` (the tenant's `safetyChecks`, or the setting `safety.checks`), `due()` (the
period since `lastRun`; a scope never run waits `FIRST_WAIT` after `firstSeen`), `addresses()` (the scopes'
safety-critical addresses from the summary with links, ended ones left out), `check_scope()` (`linkcheck.reserve()`, then
`linkcheck.check_many()`; an address failing in two runs in a row raises `safety:<scope>` through `monitor._update()`
with `alert-safety-links` and `alert-safety-links-ok`, reminded daily), `scheduled_checks(read_summary, now)` (the
housekeeping task `app.safety_checks()`, under the `safety-checks` lock) and `view()` (the Resolution tab's data).
`monitor.py`'s `SCOPED` names the checks kept per scope (`404`, `safety`, `recallwalk`); `KINDS`, the kinds the Alerts
screen filters by, are `CHECKS` and `SCOPED`.

### `recallwalk.py` — recall walk-ups

[ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §3. `walked(q, level)` (the request's key qualifiers
against the AIs of the stored level, `level_ais()`: a walk-up unless the level names them all or names the request's
serial number, as the resolver's `answering_match()`), `find(now, tenants)` (one aggregation of `requestlog.events()` of
the last `WINDOW`, 24 hours: `lt` matching `^(gs1:)?recallstatus$` in any case, `o` `redirect` or `choice`, a primary key,
`q` and `lvl` present; grouped by key, `q` and `lvl`, then by scope with `requestlog.owner_of()`, `*` for the operator's
codes), `lines()` (the message's list, the first `MAX_LINES` 20 and `(+N)`), `due()` (never checked, or `EVERY`, a day,
since the check's `checkedAt`), `check_scope(tenant, found, days, now)` (`monitor._update("recallwalk:<scope>")` with
`alert-recall-walkup` / `alert-recall-walkup-ok`, reminded daily; *unknown* when the scope's retention is 0 or the log
could not be read), `run(now)` (the monitoring task: each due scope, the organisations that are not disabled and the
operator's, under the `recall-walkups` lock; nothing when monitoring is off) and `view(tenant, tenants)` (the
Resolution tab's data).

### `linkalert.py` — links about to end

[ADR 0077](adr/0077-link-validity-dates.md) §7.3. `find(lines, tenants, now)` (from the summary with links, each scope's
links whose `validUntil` falls within `linkdates.WARNING_DAYS`, the soonest first, safety-critical ones marked),
`lines()` (the message's lines, the ends in the organisation's zone, `timezones.of_id()` — ADR 0087 —, `(!)` for a safety-critical link, at most `MAX_LINES`),
`check_scope()` (`linkdates:<scope>` through `monitor._update()` with `alert-link-dates` / `alert-link-dates-ok`
{`count`, `links`, `zone`, `days`}, reminded daily; *unknown* when the summary could not be read) and
`run(read_summary, now)` (each due scope once a day under the `link-dates` lock; nothing when monitoring is off).
`app.link_date_checks()` runs it on `summary_with_links()` and is in `MONITORING`; `monitor.SCOPED` adds `linkdates`.
`linkdates.summary(pairs, now)` counts a record's dated links for the records list and the overview: `ending` (within
14 days, with `nextEnd`), `ended`, `endedRecent` (in the last 14 days), `scheduled`.

### `approvals.py` — approval by a second person

[ADR 0073](adr/0073-safety-critical-links.md) §4. `setting()` / `set_required()` (the tenant's `approvalRequired` with
`…Updated` and `…By`, or the setting `safety.approval`; `ApprovalError` `approval.tooFew` while fewer than two people
could approve, `approval.invalid`), `approvers(tenant, anchor=None)` (the scope's enabled editors and administrators,
with an anchor only those whose prefixes cover it), `view()` (the Security tab's data), `create()`, `get()`,
`find_open()` (a record's pending change not past its expiry), `list_open()`, `count_open()`, `is_open()`, `claim()`,
`release()`, `close()` (the final state, `closedAt`, `closedBy`, `reason`, and `purgeAt` 30 days later),
`due_to_expire()` and `public()` (what the screen, the editor and the tenant API show). `Held(pending)` is the
exception a held write raises; `ApprovalError(code, status)` a refusal. `create()` keeps the author's reason for change
as `changeReason` (ADR 0075 §2.4), which `public()` gives.

### `reasons.py` — a reason for change

[ADR 0075](adr/0075-reason-for-change-and-signature.md) §2. `clean(value)` (trimmed, control and format characters
removed, white space made one space, `None` when empty; `ReasonError` `change.reasonInvalid` for a value that is not
text, `change.reasonTooLong` beyond `MAX_LENGTH`, 500), `setting()` / `required()` / `set_required()` (the tenant's
`reasonRequired` with `…Updated` and `…By`, or the setting `safety.reason`; `reason.invalid`). In `app.py`,
`take_reason()` keeps a request's reason in `g.change_reason` (the editor's save, `DELETE /record`, the tenant API's
`PUT` and `DELETE`); `require_reason()`, called by `store_record()`, `remove_record()` and the editor's save with the
key's own record before `hold_for_approval()`, refuses a change of safety-critical links without one (422
`change.reasonRequired` with `record` and `changes`) when the owner requires it, never while an approval writes;
`journal_first()` writes `g.change_reason` as the event's `reason`; `approve_change()` writes with the held change's
`changeReason`; `run_import_job()` with the job's `reason` (kept by `POST /import/apply`), which the import's own event
keeps too.

### `signatures.py` — an electronic signature

[ADR 0075](adr/0075-reason-for-change-and-signature.md) §3. `setting()` / `required()` / `set_required()` (the tenant's
`signatureRequired` with `…Updated` and `…By`, or the setting `safety.signature`; `signature.invalidSetting`);
`can_sign(user)` (an account with a password in the portal, not disabled: not one that signs in only through single
sign-on), `needs_code(user)` (two-step verification on), `ask(user)` (`{withCode, user}`, the parameters of a request
to sign), `sign(user, {password, code?}, meaning)` (the password checked by `users.verify()`, then, with two-step
verification, a code of the app through `secondfactor.verify()`, whose step is used up; a recovery code signs nothing):
`{by, meaning (authorship | approval), method (password | password+totp), at}`; `SignatureError(code, status, wrong)`
(`signature.invalid`, `signature.unavailable`, `signature.required` 403, `change.signatureRequired`; `wrong` names the
failed part for the throttle and is never answered). In `app.py`, `take_signature(value, meaning)` signs for the
signed-in user with the throttles `password-user:` and `code-user:` (`auth.locked`), audits `signature-failed` and keeps
`g.signatures` (the editor's save, `DELETE /record` in its JSON body, never the address; `POST /import/apply`; an API
key never signs); `require_reason()` asks first for a signature where the owner requires one (422
`change.signatureRequired` with `record`, `changes`, `withCode`, `user`; `signature.unavailable` without a password; 403
`signature.required` for an API key unless the owner also requires approval, and for an import's worker without a
signature), then for the reason, which the signature implies; `journal_first()` writes `g.signatures` as the event's
`signatures`; `hold_for_approval()` keeps the author's signature on the pending change (`signature`);
`approve_change()` signs the approval (`approval`) before the change is claimed and writes with the author's signature
then the approver's; `import_apply()` signs once when `import_needs_signature()` (an owner of one of its records
requires a signature) and keeps the signature, never the password, on the job, which `run_import_job()` writes with
each record and the import's own event; `signature_cells()` gives the audit CSV's four columns.

### `details.py` — an organisation's details

[ADR 0079](adr/0079-organisation-details.md). `FIELDS` (`legalName`, `gln`, `glnDeclared`, `registration`, `street`,
`postalCode`, `locality`, `region`, `country`, `email`, `telephone`, `website`, `published`), `clean(data, prefixes,
taken)` (texts cleaned of invisible and control characters, spaces collapsed, within `TEXTS`' lengths and lines; the GLN
through `gs1.normalise_key("417", …)` and `syntax.ENGINE.check_ai("417", …)`, within the organisation's prefixes, or for
the operator (`prefixes` `None`) within none of `taken`, unless `glnDeclared`; the country one of `COUNTRIES`, the
codes of `static/iso3166.json`; the e-mail address through `users.clean_email()`; the telephone and the https website;
the empty fields left out; `DetailsError` `details.invalid`, `details.textInvalid` `{field, max}`, `details.glnInvalid`
`{detail}`, `details.glnOutside` `{gln, prefixes}`, `details.glnOther` `{gln}`, `details.countryInvalid`,
`details.emailInvalid`, `details.telephoneInvalid`, `details.websiteInvalid`), `within()`, `view()` (`details`,
`updated`, `updatedBy`, `prefixes`, `glnWithin`), `save()` (the whole details replaced; the tenant's `details` with
`detailsUpdated` and `detailsBy`, or the setting `organisation.details`; the names of the fields changed). In `app.py`,
`details_scope()` and `details_view()` (the organisation's prefixes, every organisation's for the operator) and
`set_organisation_details()`.

### `datatransfer.py` — an organisation's and an account's data, exported

[ADR 0085](adr/0085-data-export-and-import.md); the format in [export-format.md](export-format.md), a JSON Schema per file
in `portal/export_schema/v1/` (`schema_name(kind, file)`; the image carries them). `Archive` writes a ZIP in a
`SpooledTemporaryFile` (memory up to 16 MB) and records each file's lines, bytes and SHA-256 for `manifest.json`, written
last (`close(manifest)`). `build_organisation(scope, tenant_list, summary_lines, read_record, made_by, suite_version,
installation, progress)` writes `organisation.json` (`organisation_settings()`: each setting as its own module reads it,
the tenant's or the operator's setting), `records.jsonl` (`owned_anchors()` from the summary, then `read_record(anchor)`
per key, each entry with `revision.of()`), `record-meta.jsonl` (`meta.visible()` for the scope), `users.jsonl`,
`domains.jsonl`, `brands.jsonl` with `brands/<prefix>.<ext>`, `forwarding.jsonl` (`branding.owner()` of the rule's
prefix), `sso.json`, `api-keys.jsonl`, `request-counts.jsonl` (`requestlog.scope_filter()` on `request_daily`),
`journal.jsonl` (every event of `journal.chains(scope)` by sequence, dates as `journal._canonical()` sealed them, so
`content_hash()` holds) and `journal-heads.jsonl`. Every file is written from an allow-list (`USER_FIELDS`,
`DOMAIN_FIELDS`, `BRAND_FIELDS`, `SSO_FIELDS`, `API_KEY_FIELDS`, `META_FIELDS`, `SESSION_FIELDS`; `plain()` drops bytes and
writes dates), never from a stored document as it is. `build_account(username, account, tenant, …)`: `profile.json`,
`sessions.jsonl` (`sessions.list_user()` without ids), `api-keys.jsonl` (the keys the person created),
`journal.jsonl` (`journal._output(doc, with_doc=False)` of the person's events). `read_manifest(fh)` (the reader:
`ArchiveError` `dataImport.notArchive`, `dataImport.laterVersion` `{version}`, `dataImport.fileMissing` `{file}`,
`dataImport.checksum` `{file}`), `json_lines()`, `check_chain(events)` (the first problem `{chain, seq, kind}`: `hash`,
`gap`, `prev`). `save(token, fh)` keeps an archive in `export_files` in chunks of 4 MB until `FILE_SECONDS` (24 h);
`load(token)` (None once gone or incomplete), `discard()`, `file_name(subject)` (`<ascii slug>-<date>.gs1suite.zip`).
In `app.py`: `export_scope()` (an organisation's administrators their own, a server administrator any and `operator`;
else 422 `tenants.unknown`), `export_row()`, `start_organisation_export()`, `list_organisation_exports()`,
`download_organisation_export()`, `run_export_job()` (the job type `export`), `export_link()`, `export_account()`,
`installation_name()`, `suite_version()`, `read_key_entries()`.

The import's side (ADR 0085 §5, delivery 2): `open_archive(data)` checks an archive before anything is read from it —
at most `import_max_bytes()` (`PORTAL_IMPORT_MAX_MB`, 50 by default, 1 to 1,000), at most `MAX_ENTRIES` (50,000)
entries, each inside the root (`safe_name()`: relative, no `..`, no drive, backslash or control character, once), none
expanding more than `MAX_RATIO` (100) times once larger than `RATIO_FLOOR` (64 kB), all together at most
`MAX_EXPANDED_TIMES` (10) the largest archive — then `read_manifest()` (the SHA-256 and lines of each file read in blocks
of `STREAM_BYTES`), an organisation's kind, every file of the kind and no other (`ArchiveError` `dataImport.tooLarge`
`{mb}`, `tooManyEntries` `{max}`, `badPath` `{file}`, `expands` `{file, ratio}`, `notOrganisation`, `fileUnknown`
`{file}`, `fileMissing`). `schema_errors(value, schema)` is a JSON Schema checker for the keywords the schemas use (type,
enum, const, pattern, minimum, required, properties, additionalProperties, items, prefixItems, anyOf, not,
dependentRequired), so that the image needs no library for it (`test_data_import.py` compares it with `jsonschema`);
`read_checked(archive, name)` reads a file against its schema (`dataImport.notJson` `{file, line}`, `dataImport.schema`
`{file, line, where}`); `summary(manifest)` is what step 1 shows. An upload is kept in `export_files` as parts
(`save_part()`, at most `PART_BYTES`, 512 kB, so that each request stays under the proxies' 1 MB once in base64;
`upload_parts()`, `upload_data()` for the administrator who sent it).

### `dataimport.py` — an organisation's archive imported

[ADR 0085](adr/0085-data-export-and-import.md) §5 and §13. `read(archive)` reads every file against its schema and the
logos. `target_of(choice, name, organisation, tenant_list)` resolves where an archive goes — `new` (its prefixes held by
no organisation here: `dataImport.prefixHeld` `{prefix, tenant}`; its name free: `tenants.nameExists`;
`dataImport.noPrefixes`), an existing organisation's id (its prefixes hold the archive's: `dataImport.prefixesOutside`
`{prefix, tenant}`) or `operator` (the operator's archive only: `dataImport.notOperator`, `dataImport.operatorOnly`) —
and gives the organisations as a preview sees them: a new one stands in the list under `NEW_ID` with the archive's
prefixes and hosts, so that each record meets the rules it will meet once it exists. `new_targets()` is what step 1
offers. `Part` counts a part's outcomes (`added`, `identical`, `differs`, `refused`, the reasons by code, the first
`SHOWN` items named). `walk(found, target, …)` yields every item of the parts other than the records with its outcome —
users (`users.exists`, `users.nameInvalid`, `users.emailExists`, `users.prefixOutsideTenant`, `users.prefixOfTenant`),
domains (`domains.clean_name()`, a name verified elsewhere `domains.exists`, `domains.tooMany`), brands (the prefix's
owner, the logo through `branding.read_logo()`), forwarding rules (the prefix's owner, `forwarding._clean()`), request
counts (`dataImport.countOutside`; a day from `recount_from()` on, which `requestlog.aggregate()` would count again,
`dataImport.countOpenDay`; older than `PORTAL_STATS_DAYS`, `dataImport.countTooOld`) — so that `preview_parts()` and
the import walk the same rules. `apply_item()`, `create_user()` (invited, or a password nobody knows with
`mustChange`), `apply_settings(…, names)` (a new organisation's settings through each module's setter;
`AFTER_RECORDS`, approval, reason and signature, after the records), `apply_sso()` (switched off, no secret). The journal
kept apart: `keep_journal(events, token, into, origin)` inserts each event as the archive sealed it into
`journal_imported` (`_id` `<import>:<n>`, so a continued import inserts nothing twice; expiry by this installation's
retention of its category), `journal_check()`, `imports_of(into)`, `imported_events(into, token, …)` (as
`journal.search()`), `verify_imported(into)` (`datatransfer.check_chain()` per imported chain).
In `app.py`: `import_part()`, `import_archive()`, `import_check()`, `import_preview_start()`, `import_apply_start()`,
`import_job_status()`, `run_data_import_job()` (the job type `data-import`, phases `preview` and `apply`;
`import_refusal_now()`: the administrator removed, replaced, disabled, no longer a server administrator or whose session
ended, `dataImport.accountChanged`), `import_scope()` (the worker writes as an administrator of the target, no prefix
limit), `preview_archive()`, `apply_archive()` (the organisation made once: `createdTenant` noted on the job, so that a
continuation uses it), `apply_records()` (`store_record()` with `If-None-Match: *` for a record absent, `If-Match` on the
revision the preview read for one replaced; `record.changed` → `dataImport.changedMeanwhile`, `approvals.Held` →
`dataImport.heldForApproval`), `meta_from_archive()`, `archive_form()` (an archive's record as the editor sends it:
`gs1.record_view()`'s targets, the item's page as the option), `archive_document()` (`build_document()` plus the
record's `switchedOff` and `recall`), `record_shape()` (what makes two records the same: an item's page on another
installation is the same option), `KeyReader`, `record_outcome()`, `on_archive_error()`, `on_import_refused()`.

### `deletion.py` — a person deletes their own account; the last administrator, the organisation too

[ADR 0086](adr/0086-account-and-organisation-deletion.md), delivery 1. `grace_days()` reads `PORTAL_DELETION_GRACE_DAYS`
(30 when empty or not a number, bounded to 0..90). `closing(account)` is the account's scheduled deletion
(`users.deletion` `{requested, at, organisation, records}`) or `None`; `schedule(username)` stores it with `at` the grace
days on (`users.set_deletion()`), removes the person's single-use links and ends their sessions; `cancel(username)` removes
it; `due()` lists the accounts whose `at` has passed. `clean_up(username, revoke_keys)` removes what a person leaves behind
besides the account and returns the counts: session records, single-use links, the sign-in throttle's entries naming the
user (`THROTTLE_KEYS`, matched without case, another name that merely starts the same kept), `export_files` of the person
(archives, uploads), jobs not finished other than messages, pending changes awaiting approval (closed `withdrawn`), and —
when the person deletes their own account, not when an administrator removes it — the API keys they created that still
work (revoked by them). `active_keys()` counts those keys for the dialog. The journal is never touched.

In `app.py`: `require_login` sets `g.closing` and answers 403 `account.closing` to every call but `CLOSING_ALLOWED`
(configuration, session, sign-out, `account/deletion`, `account/export`); `config` carries `deletion` (`deletion_view()`:
`at`, `day` — `deletion_day()`, in the organisation's time zone (ADR 0087) —, `requested`, `organisation`). `last_tenant_admin()` and
`last_server_admin()` do not count administrators whose own deletion is scheduled. `ask_deletion()` checks support access,
the user name typed, the last administrators, then the password (and code) with `take_signature(…, "deletion")`
(`signatures.MEANINGS`), or a single sign-on session opened within `deletion.SSO_RECENT_SECONDS`; with mail and an
address it issues a link (`tokens.issue(user, "delete")`, 24 hours) and sends `deletion-confirm`, otherwise
`schedule_deletion()` closes the account and sends `deletion-scheduled`. `tokens.peek()` and `consume()` take the purposes
a caller accepts (`PASSWORD_PURPOSES` by default), so a deletion link never sets a password nor the reverse.
`delete_due_accounts()` (in `HOUSEKEEPING`) sends `deletion-done` with `final=True` (`notify.send()`: the job carries
`final`, which `run_mail_job()` sends although the account is gone), runs `clean_up(…, revoke_keys=True)`, removes the
user (`users.remove()`, which still refuses the last server administrator), logs `deletion: account <name> deleted` and
journals `account-delete` with the counts. `remove_user()` runs `clean_up(…, revoke_keys=False)`.

Delivery 2 (an organisation deleted with its last enabled administrator, ADR 0086 §2.3, §4.3, §5, §6.2):
`tenant_closing(tenant)` is the organisation's scheduled deletion (`tenants.deletion` `{at, requested, by, records}`) or
`None`; `requester(account)` says whether the account asked for its organisation's deletion (its own `deletion` has
`organisation` true). `schedule_organisation(tenant_id, username, value)` stores the organisation's deletion with the
account's day (`tenants.set_deletion()`) and ends the sessions of its other people; the organisation is **not** marked
`disabled`, so its API keys keep working: `app.tenant_blocked(account, person=True)` blocks a person of a closed
organisation but its requester, and `api_v1` calls it with `person=False`. `cancel(username)` also opens the
organisation when the account asked for it; `cancel_organisation(tenant_id)` opens the organisation and its requester's
account. `kept_keys(lines)` are the keys of summary lines with a record under a recall in force (every record of such a
key stays, §5.2); `records_plan(lines)` counts `records`, `recalls` (the records kept) and `deleted`.
`remove_organisation(tenant, tenant_list)` removes what the organisation owns besides its records and people — domains
(`domains.remove()`, then any claim left), brands and forwarding rules of its prefixes, single sign-on, API keys,
`request_daily` of its prefixes, alerts and `alert_history`, `safety_checks`, `linkcheck_budget`, `pending_changes`, its
jobs and the export archives they made — and returns the counts. `clean_up()` leaves the jobs `KEPT_JOBS` (messages and
the organisation's own job).

In `app.py`: `organisation_lines(tenant_id)` reads the organisation's summary lines (`None` when the resolver does not
answer) and `organisation_counts()` gives the dialog `people`, `records`, `recalls`, `deleted`, `domains` and `apiKeys`.
`ask_deletion()` requires `organisation: true` from the last administrator (409 `deletion.lastAdmin` otherwise) and
`records` in `deletion.RECORDS`; the choice travels in the e-mailed link (`tokens.issue(user, "delete", data)`: the token
keeps `data`, which `peek()` and `consume()` return) and `schedule_deletion(…, choice)` closes the organisation and sends
`organisation-closing` (`tell_organisation_closing()`) to its other people and to the server administrators
(`monitor.recipients(None)`) with the records that will be deleted and kept. The link's confirmation refuses (409
`deletion.lastAdmin`, the link kept) a link for the account alone from someone who has since become the last
administrator. `delete_due_accounts()` first runs `queue_due_organisations()`, which queues one job of type
`organisation-delete` (`deletion.ORGANISATION_JOB`, `{tenant}`, the requester as `user`) per organisation whose day has
passed, and leaves the requester's account to it. `run_organisation_job()` ends quietly (`skipped`) when the deletion was
cancelled or is not yet due; otherwise, in a request context scoped as the requester with the reason
`deletion.REASON` (*Organisation deleted*), it deletes — when `records` is `delete` — the records of each key not kept,
a key at a time (`delete_organisation_key()`: the key read again, left whole when a recall started meanwhile, each record
through `journal_first()` and `delete_one_record()`), checking for a cancellation between keys and deferring the job 10
minutes when the resolver or the journal does not answer (the next run goes on from the records left); then
`remove_organisation()`, each person (`deletion-done` with `final=True`, `clean_up(…, revoke_keys=False)`,
`users.remove()`, journal `account-delete`), `tenants.remove()`, the journal's `tenant-remove` (the choice, `deleted`,
`left`, `people` and the counts) and `organisation-deleted` to the server administrators. Its prefixes, and the records
left, pass to the operator.

### `targets.py` — the hosts an organisation's targets may point to

[ADR 0037](adr/0037-target-addresses.md), section 2.2. `hosts(tenant_id, tenant=None)` (`{hosts, updated, updatedBy,
max}`: the tenant's `targetHosts`, `targetHostsUpdated`, `targetHostsBy`, or the setting `targets.hosts` `{hosts,
updated, updatedBy}` for `None`, the operator's scope); `set_hosts(tenant_id, value, user)` → (the list, whether it
changed); `clean(value)` (a list of names or a text, separated by lines, commas or spaces; a leading `*.` or dot dropped;
each passing `gs1.host_problem()`, which refuses a scheme, path, port or `@` as well; `ascii_host()`: lower case, NFKC, Punycode; repeats
removed, sorted; at most `MAX_HOSTS`, 50 or `PORTAL_TARGET_HOSTS_MAX`, ADR 0037 §2.4); `allowed(url, listed)` (the host equal to a listed name or under one; any
when the list is empty) and `check(url, listed, position)` (`gs1.ValidationError` `link.urlNotAllowed` with `position`,
`url`, `host`). Errors are `TargetsError(code)` (`targets.invalid`, `targets.hostInvalid`, `targets.tooMany`),
answered 422. `app.target_hosts(anchor)` picks the list of the organisation holding the key (from `g.tenants`, whose
items carry `targetHosts`), the operator's for the other keys (read once per request); `build_document()` checks each
target against it, except the record's own page on the installation or a verified domain (`app.own_page()`).
[ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §2: `hosts()` also gives `scope` (the tenant's
`targetHostsScope`, or `scope` in the setting; `SCOPES` `all`, `safety`), which `set_hosts(..., scope)` keeps when it is
`None` (`targets.scopeInvalid` otherwise); `applies(link_type, scope)` says whether a list restricts a link
(`safetylinks.is_critical()` under `safety`), and `check(..., scope)` answers `link.urlNotAllowedSafety` under it.
`required_setting()` / `required()` / `set_required()` keep the installation's requirement (the setting
`targets.safetyRequired`; `targets.requiredInvalid`), and `without_list(tenant_list)` names the enabled organisations
(and whether the operator) without a list. `build_document()` applies the owner's list and the requirement
(`app.safety_list_required()`, read once per request; `link.safetyListRequired` with `position`) only to a key the
request may write (`allowed()`), so a refusal for another organisation's key comes from the access check and never
tells whether that organisation has a list.

### `bodies.py` — the shape of every JSON body, checked before its route

[ADR 0040](adr/0040-request-bodies.md) (findings F-023 and F-029). `FIELDS` names, once for every route, the kinds a
field may hold: `TEXT`, `FLAG` (true or false, never 0 or 1), `LIST`, `TEXTS` (a list of texts), `OBJECTS` (a list of
objects whose fields the same table checks: `links`, `attributes`), `NAMES` (an object of texts: `labels`, qualifiers
by AI), `RECORD` (an object the same table checks: `keyRecord`) and `LABELS` (the texts of a spreadsheet or an
overview, checked part by part by `LABEL_FIELDS`: `headers`, `sheets`, `languages`, `keys` objects of texts, `aliases`
an object of lists of texts (`ALIASES`), `linkTypes` either, `yes`/`no` a text or a list, any other part a text);
`domains` and `qualifiers` take two kinds.
`field_problem(body)` → the path of the first field of another kind (`links.2.url`), objects inside objects stopping at
`DEPTH` (3); `problem(body)` → `("request.jsonInvalid", 400, {})` for anything but an object, `("request.fieldInvalid",
422, {"field": path})`, or `None`. `null` passes for every field (the routes read it as absent) and a field not in
`FIELDS` is left to its route, which checks it with its own message code (the retention's days and sizes, export
limits, notification choices, `enabled` of forwarding and strict resolution, target hosts). `app.same_origin_only()`
calls it for every `POST`, `PUT` and `DELETE` sent as JSON with a body that is not empty, after parsing it itself
(`ValueError` or `RecursionError` → 400), so a route never sees a body of another shape. A new field a route reads
without checking its kind goes into `FIELDS`; `test_malformed.py` finds the one forgotten.

### `safety.py` — the warnings on safety-critical link types

[ADR 0022](adr/0022-answering-level.md), section 2.5. `check(pairs, informative, links, entries, strict)` → a list of
`{code, params}` for a record about to be saved, given the key's records as the data entry API returns them (a list,
or a `KeyRecords(entries)` that reads them once, indexed by qualifier set and folded batch or serial value, for many
calls on one key: the import's preview and `lacking()`, [ADR 0064](adr/0064-import-preview-in-turn.md)):
`warning.walkUp` (`types`, `level` — the qualifiers of the record that answers, ordered as the resolver walks up, `[]`
for the key's own —, `strict`: the strict mode withholds them because the level names none of the request's batch or
serial numbers), `warning.productLevel` (`types`, `count` and `values` of the key's batch or serial records,
`strict`), `warning.nearDuplicate` (`ai`, `value`, `existing`; values of AI 10, 21 or 235 equal under `fold()`:
upper case, without spaces, `-`, `.` and `/`, O and I read as 0 and 1), and from `language_warnings(links)`
([ADR 0028](adr/0028-language-fallback.md)) `warning.noLanguage` (`types` with a link that declares no language or
only `und`) and `warning.languageGap` (`gaps`: `[{type, missing}]`, the record's languages a safety-critical type
does not serve, by `serves(tags, wanted)`, the resolver's RFC 4647 lookup). `safety_types(links)` reads `linktype` or
`linkType`; `lacking(lines)` lists the batch and serial records of a summary that `check()` warns about. Used by
`app.py` (`saved_warnings()` for `POST /record` and the tenant API, `POST /record/warnings`, the import's preview,
`lacking_safety()` for the organisation's page); `strict_for(anchor)` reads the strict mode of the key's owner.

### `migrate.py`, `db_init.py`

`migrate.run(config_dir)` moves `users.json`, `records-meta.json` and `journal.jsonl` into empty collections
once, under the `migration` lock, with fixed `_id`s so that an interrupted import finishes at the next
start; the files become `*.migrated` (journal events sealed one by one as they are inserted). `db_init.py` (the
`portal-db-init` service) connects with the root `MONGO_URI` and creates the portal's user, or updates its password
and roles (`readWrite` on its database, `read` on `resolver_log`, `requestLogPrune` — the `remove` action on
`resolver_log.requests` only — for the retention set in the portal, and `journalAppend` in `<PORTAL_DB_NAME>_journal` —
`find`, `insert`, `listIndexes` on `journal`, the same and `update` on `journal_heads`, `journal_privileges()` —, roles it
creates or updates with `ensure_role()`); it refuses `admin`, `local`, `config`, `resolver_ce` and `resolver_log` as the
portal's database. Then, as root, through `store.py` and `journal.py` (`connect_store()`): the indexes of both
databases; `move_journal()`, once, the journal of an earlier version from the portal's database into its own (in
batches, an event already there skipped, one whose `(chain, seq)` is taken inserted without its seal; nothing dropped
unless every document is found by `_missing()`; the marker `journal_moved {_id: "moved", at, events}`, which the
portal cannot write; a collection that reappears afterwards printed as a WARNING and left); `journal_upkeep()`:
`apply_retention()`, `seal_unsealed(ids)` for the events it moved unsealed, and a WARNING for any other unsealed event.
`record_examples(database, names)` keeps in the portal's settings (`security.examples`, `{names, at}`) which secrets it
alone sees still hold the example of `.env.example` (`MONGO_URI`'s root password; none in development) for the
monitoring (ADR 0062). `app._bootstrap_admin()` does not create the first user with the example `PORTAL_ADMIN_PASSWORD`
outside development.

Before the portal's user it makes the official services' users ([ADR 0030](adr/0030-least-privilege-services.md)),
`service_users(client, portal_db)`: in `admin`, the roles `resolverService` (`resolver_privileges(portal_db)`: `find`
on `resolver_ce.gs1resolver` and on `RESOLVER_PORTAL_COLLECTIONS` — `tenants`, `domains`, `settings`, `branding`,
`forwarding_rules` — of the portal's database; `insert`, `update`, `createIndex` on `resolver_log.requests` and
`request_counts`) and `dataEntryService` (`data_entry_privileges()`: `find`, `insert`, `update`, `remove` on
`resolver_ce.gs1resolver`), then for each of `SERVICES` the user `RESOLVER_DB_USERNAME` / `DATA_ENTRY_DB_USERNAME`
(defaults `resolver_web`, `resolver_data_entry`) with that role only and the password of `.env` (`ensure_user()`:
created, or password and roles updated). An empty password leaves that user alone with a WARNING; MongoDB's root user
(`root_username()`: `MONGO_INITDB_ROOT_USERNAME`, else the user of `MONGO_URI`) is refused as a service's user. It warns
about MongoDB's example root password outside development (`example_secrets`). A collection the resolver starts to read
needs its name in `RESOLVER_PORTAL_COLLECTIONS`: `dev-tests/install/test_least_privilege.py` scans the resolver's code.

### `create_user.py`

`docker compose exec portal-service python create_user.py <name> [--role …] [--prefixes …] [--tenant …] [--email …] [--remove]`
creates a user or sets a password (asked twice), role, prefixes and e-mail, or removes a user. `--tenant`
(name or id) puts a new user in an organisation; without it the user is the operator's. `--reset-second-factor`
removes the user's second factor, ends its sessions and journals `second-factor-reset` by `command-line` (the last
server administrator who lost the phone and the recovery codes; ADR 0072 §2.2).

## 6. Portal front end (`portal/static/`)

No framework and no build step: plain HTML, CSS and JavaScript served as static files.

| File | Role |
|---|---|
| `index.html` | the portal page: header with language and user menus, editor (three steps, other records, history), label block, record list, users, audit, dialogs (options, import), the template of a target row |
| `about.html`, `about.js` | the public About page (ADR 0024), for anyone: what the software is, the version and its commit, source and licence, the documents at the running commit, the origin, the components of `third_party.json` in four groups, trademarks |
| `privacy.html`, `privacy.js` | the public privacy notice (ADR 0017), for anyone; `PrivacyText.render()` turns the plain text into elements with `textContent` only (also the preview of the administrators' screen) |
| `login.html`, `login.js` | sign-in page; with e-mail also *Forgotten your password?* and the page a link opens (`#invite=…` / `#reset=…`: the token is read, removed from the address bar at once and posted; a link pasted into an open page is caught by `hashchange`); the second step of a sign-in (`#code-form`: the app's code, or a recovery code; ADR 0072) |
| `password.js` | show/hide button in every password field |
| `i18n.js` | message catalogue (pt-BR, en-GB) and translation engine: `SUPPORTED` (twelve languages, ADR 0014), `byScript()` and `MENU` (the menus' order, ADR 0014 §7), `ENDONYMS`, `LOCALE_MATCHERS`, `load(tag)` fetching `locales/<tag>.json` once, `ready` (the detected language loaded before the first render; `app.js`'s `init()` and `login.js` wait for it), `setLocale()` (async), `dir="rtl"` for Arabic, English as every message's fallback |
| `locales/<tag>.json` | the catalogues of `es`, `fr`, `de`, `it`, `zh-Hans`, `ja`, `ko`, `hi`, `ar`: English's keys (the AI names, `ai.*`, are Portuguese's only), served by `GET /portal/locales/<tag>.json` to anyone (the sign-in page needs them); `portal/tools/i18n_catalogue.py` exports the English and checks each file |
| `requests-map.js` | the map of requests (ADR 0006 §10; also on the overview, §13): `RequestsMap.render(box, data)` draws `GET /requests/places` with d3 (countries shaded, cities as circles, zoom, a country's regions and cities beside it); `load()` fetches the files below once, when the map is first opened |
| `d3.min.js`, `topojson-client.min.js`, `world-countries.json`, `iso3166.json` | d3 7.9.0 and topojson-client 3.1.0 (ISC), the countries of world-atlas 2.0.2 (Natural Earth 1:50m, public domain) and ISO 3166 alpha-2 → numeric codes; served after sign-in (`PRIVATE_ASSETS`) |
| `app.js` | everything else; a map of its sections is at the top of the file |
| `app.css` | styles; media queries after the rules they change |

**Views.** The address fragment chooses the view (`#overview`, `#records`, `#requests`, `#users`, `#audit`,
`#organisation[?id=…]`, `#alerts[?tenant=…]`, …, otherwise the editor, also `#editor`), so the browser's back button
and bookmarks work (`applyView()`, `VIEWS`). Signing in opens `#overview` (`login.js`).

**Navigation and dialogs ([ADR 0013](adr/0013-administration-and-navigation.md)).** `buildSidebar()` copies the user
menu's `a.nav-item` entries (with their `needs-*` classes) into `#sidebar-list`, shown from 1,100 px
(`app.css`); `foldSidebar()` folds it to icons (`body.sidebar-folded`, remembered in `localStorage`
`portal.sidebar`); `markCurrent(view)` sets `aria-current` in both. `ask(text, {danger})` opens `#ask-dialog` and
resolves true or false (`close("ok")`, Escape: false): every confirmation of the page goes through it, none through
`confirm()`. `prefixRows(container, values, {editable})` makes a list of one prefix per row (*Add GCP*, ×, a check as
typed) with `values()`, `valid()` and `mark(prefix)` for the server's refusal (`params.prefix`); it is the new
organisation's form and the prefixes tab. `prefixPicker(available, selected)` is a `<details>` with a search box and
checkboxes over an organisation's prefixes (`tenantPrefixes()`: `CONFIG.tenant.prefixes` or the users list's
`tenants`), `getValues()`, a longer prefix inside one added from the search box; without prefixes to pick (operator's
users) a text field with the same `getValues()`. `#organisation-view`: `loadOrganisation()` (`GET organisation[?id=]`),
`renderOrganisation()` and `orgPanel()` per tab (arrow keys move between tabs), `orgManage()` linking to the screen that
changes a part, or support access for another organisation's brands and API keys; `saveOrgPrefixes()`. The first
tab, *Details* (ADR 0079), is `orgDetails()` (`DETAILS_GROUPS`, the countries named and sorted in the screen's language by
`countryName()` through `Intl.DisplayNames`, the GLN's note, the declaration, read only in support access) and
`saveOrgDetails()` (`PUT organisation/details`; a refusal's `field` named in the screen's language). The last tab,
*Export everything* (ADR 0085), is `orgExportAll()` (what goes into the archive and what never leaves, the support
access note `#data-export-support-note` for a server administrator, `#data-export-start`, `#data-export-list`),
`loadDataExports()` (`GET organisation/exports`, every 2 seconds while one is queued or running), `dataExportState()`,
`sizeText()` and `startDataExport()`; *Options → Your data* (`#your-data`) is `downloadMyData()` (`POST account/export`,
the ZIP saved from a blob). *Organisations → Import an organisation…* (`#org-import-open`, `#org-import-dialog`, ADR 0085
§5): `openOrgImport()`, `chooseOrgImportFile()` (the file in parts of `IMPORT_PART`, 512 kB, `POST
organisation/import/parts`, then `check`), `showOrgImportArchive()` (the manifest and the targets), `orgImportTarget()`,
`startOrgImportPreview()`, `pollOrgImport()` (every second), `orgImportTable()` (the parts, the reasons as pills by
`reasonLabel()`, the items named under a `<details>`), `showOrgImportPreview()` (the notice of healthcare, `#org-import-health-note`, when the records to write hold safety-critical links: the preview's `safetyCritical`), `applyOrgImport()` (through
`sendWithReason()`, kind `import`: a reason or a signature asked when the organisation requires them),
`showOrgImportResult()`, `orgImportStep()`, `orgImportStatus()`. The audit trail's origin (`#audit-origin-box`,
`showAuditOrigins()`) lists the imports whose journal the trail holds; `loadAudit()` sends `origin`, and
`verifyAudit()` names imported chains `audit.importedChain`. The Security
tab's `orgApproval()` and `saveOrgApproval()` set the approval by a second person (ADR 0073 §4). `#approvals-view`
(`needs-approvals`: `body[data-approvals]` from `CONFIG.approvals`): `loadApprovals()`, `renderApprovals()`,
`approvalRow()` (the lines by `changeLine()`; *Approve* through `ask()`, *Reject* through `#reject-dialog` and
`askReason()`, *Withdraw* for one's own, *Open record* by `openFromList()`); the editor's `showHeld()` after a 202 and
`showPendingNotice()` (`#approval-notice`) from `pendingApproval`; an import's row `pending` with `changeSummary()`.
`#alerts-view`:
`loadAlerts()` with `#alerts-filters`; `loadOrganisations()` fills the organisation selectors of the overview and the
alerts (server administrators outside support access).

**Translation.** Elements declare their texts: `data-i18n="key"`, `data-i18n-params='{…}'`,
`data-i18n-attr="placeholder:key;aria-label:key"`. `I18N.apply()` renders them all; `I18N.set(el, key,
params)` sets one; `t(key, params)` returns a string. The language comes from the saved choice, the
`gs1resolver_lang` cookie (shared with the home page and the resolver's pages) or the browser. Server
answers carry codes (`save.updated`, `key.checkDigit`…) with parameters, rendered by the same catalogue.

**Validation.** `readKey()` and `readQualifiers()` repeat the server's rules for instant feedback, from the
checks, patterns, lengths and order the server sends in `CONFIG.rules` (`gs1.browser_rules()`, built from the
dictionary); nothing in `app.js` repeats a length or a format. The server checks again and is the authority.

**E-mail ([ADR 0004](adr/0004-e-mail.md)).** `body[data-mail="on"]` (from `CONFIG.mail.enabled`) shows the
`.needs-mail` elements: the invitation box of the new-user form, the *E-mail* section of Options
(`fillPreferences()`, `savePreferences()`). `mailLink(u)` tells whether a reset goes by e-mail (the question and
the button's label follow it). `init()` signs out and goes back to the sign-in page when it finds an invitation or
recovery fragment (a link opened while someone was signed in: the sign-in page redirected here).

**API keys ([ADR 0005](adr/0005-tenant-api.md)).** The `#apikeys` view (administrators) lists the keys of the
account's own scope (`loadApiKeys()`, `apiKeyRow()`), creates one (`createApiKey()`: the key and an example are
shown once) and revokes (`revokeApiKey()`). `forgetNewKey()` removes a new key from the page when the view is left.

**Requests ([ADR 0006](adr/0006-resolver-request-log.md)).** The `#requests` view (every user) draws the last 30
days (`loadRequestDays()`: one bar per day from `/requests/daily`, answered and not found stacked, automated requests
counted apart), lists the latest requests (`loadRequests()`, `requestRow()`, pages with `next`, the filters of
`requestsQuery()`), exports them (`downloadRequests()`) and, for administrators, the tenant API's calls in a second
tab (`showRequestsTab()`, `loadApiCalls()`). `body[data-requests-whole]` (from `CONFIG.requestLog.whole`) shows the
organisation column. Rows carry `data-label` for the phone layout. Since item 9.5 the device cell adds the browser,
the *Location* cell links a city to Google Maps searched by its names (`placeText()`, `mapLink()`), `#requests-geo`
credits DB-IP when a row has a location, the filters add `browser` and `country`, and a third tab, *Retention*
(`loadRetention()`, `renderRetention()`, `saveRetention()`), sets the installation's days and each organisation's and
shows the space (`formatBytes()`). The overview adds browsers, countries and cities (`placeFromKey()`).

**Overview ([ADR 0007](adr/0007-overview-indicators.md)).** The `#overview` view (every user) asks `GET /overview` for
the period of `#overview-days` (`loadOverview()`, a newer request winning over a slower older one) and draws it
(`renderOverview()`): tiles (`tile()`, the change on the previous period from `changeText()`, green or red by
`better`), the bars per day (as on the Requests screen), tables of codes (a code opens the editor through
`openFromList()`), share tables with bars (`shareTable()`), the operation facts and, when the answer has it, the
governance group (`.needs-admin`). `loadOverviewMap()` then asks `GET /requests/places` for the period's `from` and
`to` (and the organisation chosen) and draws the map of requests into `#overview-map`, under the most scanned codes
(`.overview-map`: one column, a country's places under the map; ADR 0006 §13); `renderOverview()` draws it again from
`overviewState.places` when the language changes. `exportOverview()` posts the period and every `overview.*` text of the current
language (`overviewLabels()`, `I18N.keys()`) and saves the file. The tables stay tables on a phone.

**Domains ([ADR 0009](adr/0009-tenant-domains.md)).** The `#domains` view (administrators) lists the scope's domains
as cards (`loadDomains()`, `domainCard()`: the TXT record while pending, defaults, stem and mode to change, *Verify*,
*Test*, *Remove*) and adds one (`createDomain()`); `refreshDomainConfig()` reloads `CONFIG.domains` after a change.
The label panel's `#opt-domain` (`fillDomainOption()`) offers the default, the installation and the verified domains;
`domainBase()` repeats the server's rule for the address drawn under the code, and `labelOptionsQuery()` and the
preview's request pass `domain`.

**Validity dates ([ADR 0077](adr/0077-link-validity-dates.md)).** Each target row of the template has `.row-state` (a
chip) and `.row-dates`: `.dates-toggle`, `.dates-summary` and `.dates-box` with `.valid-from-date`, `.valid-from-time`,
`.valid-until-date`, `.valid-until-time` and `.dates-zone`. `setupRowDates(li, data)` (from `addRow()`) fills them with
`localFields()` (a stored instant in `CONFIG.timeZone` through `zoneParts()`, an end at midnight as the day before),
opens the box when the link has dates and refreshes on every change; `rowDates(li)` gives what `collect()` sends
(`YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`, read by the server in its time zone); `rowState(li)` (`ended`, `scheduled`,
`ending` within `CONFIG.linkWarningDays`, by `zoneMs()`, which finds the zone's offset by reading the clock twice) and
`refreshRowDates(li)` set the chip (`link.state.*`), the summary (`link.datesNone`, `link.datesFrom`, `link.datesUntil`,
`link.datesBetween`) and the class `is-ended`. `checkLinks()` leaves out ended rows; `restoreVersion()` brings the
dates back; `withZoneWhen()` shows a message's `at` (`link.defaultGap`, the warnings, an import's row error) in the time
zone; `renderWarnings()` and `warningShort()` show `warning.linkEnded` (under the qualifiers' box) and
`warning.safetyEnds` (with the safety warnings). `SHEET_COLUMNS` adds `validFrom` and `validUntil`. The warnings (§7):
`fillStateFilter()` offers `ending`, `ended` and `scheduled` (records whose `dates` count them) beside `nokey` and
`rules`, and the list marks a record with a link ending soon (`.records-ending`, `link.state.ending` with
`dates.nextEnd`); the overview's records group adds the tiles `overview.r.linksEnding`, `overview.r.linksEnded` (with
`overview.r.inRecords`) and `overview.r.datesRequests`; the Requests screen's outcome filter adds `dates` and a row with
`dates` carries the mark `requests.dates.ended` / `.scheduled`; the Alerts screen and the overview's alerts know the kind
`linkdates`.

**The answer map ([ADR 0082](adr/0082-answer-map.md)).** `portal/answers.py` mirrors the resolver's rules of
`web_logic.read_document()` on the v3 records the data entry API gives: `stored_item()` rebuilds the stored linkset item
(the derived `gs1:defaultLink`, `gs1:defaultLinkMulti`), `templates()` and `substituted()` fill a template's variables,
`current()` sets aside the links outside their dates, `switched_off()` keeps a switched-off level's safety-critical
links, `with_multi()`, `choose()`, `unserved()` and `level_answer()` answer one level, `levels_for()` orders the levels
(a serial number or TPX first), `answer()` answers one request (linkset, recall, walk-up, strict mode); `requests()`
draws the kinds of request (§3, at most `MAX_LINES`, the linkset last, `NONE_VALUE` `…` for a batch or serial number
without a record), `build()` the map with `_stations()` and the links no line reaches (`_why()`).
`dev-tests/resolver/test_answer_parity.py` compares every line with the resolver's own code. The editor's
`#answer-map-toggle` (shown for a record that exists) opens `#answer-map`; `loadAnswerMap()` asks `record/answers` and
`drawAnswerMap()` writes the SVG (`svgNode()`, presentation attributes only: no style attribute, ADR 0038), the list of
stations per line for narrow screens (`.map-rows`, below 48rem), the chips, the legend and the links no line reaches;
a save draws an open map again.

**Records switched off ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §7).** `POST /record/switch`
(`switch_record()`) reads the key's records, takes the one named (404-like 422 `record.notFound` otherwise) and, with
`others` on the key's own record, the key's other records, and `switch_entries()` writes each one not already in that
state with one `PUT {qualifiers, switchedOff}` (the instant now in UTC, or `null`) inside `journal_first(...,
"update", detail="switch-off"|"switch-on")`: each a version of the record in the journal with the reason
(`take_reason()`), never held for approval nor told as a safety-critical change (the five types stay). `journal_first()`
takes `detail`. `GET /record` gives `switchedOff`; `visible_records()` gives each record's `switchedOff` and `recall`
(`since`); `GET /config` gives `safetyTypes`; the check of every link (`start_link_job()`) leaves out the links a record
switched off sets aside (`safetylinks.is_critical()`). The tenant API's record carries `switchedOff`, and a `PUT` with
`switchedOff` true or false calls `switch_entries()` after `store_record()` (`bodies.FIELDS`: `off`, `others` and
`switchedOff` are flags). `overview.record_quality()` adds `recordsOff`; `dates_requests(scope, per, reasons)` counts
`dt` `ended` and `scheduled` (`datesRequests`) or `off` (`offRequests`); `requestlog.event_query()`'s outcome `dates`
selects `dt` `ended` or `scheduled`, and `off` the requests that reached a record switched off. In `app.js`:
`showSwitched()` (the notice `#switch-notice` with `switch.notice` in the time zone, `#switch-off` for an existing
record that is on), `markSwitchedRows()` (`.is-switched-off` and a `switch.chip` on targets whose type is not in
`CONFIG.safetyTypes`, `isSafetyType()`), `switchOff()` (the dialog `#switch-dialog`: the code, the safety-critical
targets kept, `switch.keptNote` or `switch.noneKept`, `switch.batchNote` for a batch or serial record of a key with a
record of its own, `switch.others` for the key's record with others, a reason), `switchOn()` (after `ask()`) and
`sendSwitch()`; `fillStateFilter()` offers `off`, the list marks `records.off`; the overview's tiles
`overview.r.recordsOff` and `overview.r.offRequests`; `REQUEST_OUTCOMES` adds `off`.

**Recalls ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §6).** `POST /record/recall` (`recall_record()`)
takes the reason and the signature, checks the notice (`recall_notice()`: `gs1.normalise_url()`, the organisation's
list of hosts and the installation's requirement as for a target, a language) and calls `change_recall(anchor, pairs,
start, notice, precondition=None, author=None)`: `recalls.covers()` (the key's own record a product, AI 10 alone a
batch; otherwise 422 `recall.notAllowed`), `record.notFound` (a batch without a record is created only to start, and
only for a key with records), `recall.already`, `recall.notInEffect`; then `recalls.started()` (the record's links, the
current `gs1:recallStatus` ones ending at `since`, scheduled ones of the notice's languages dropped, the notice from
`since`, `recall {since}`; a new batch's record with the notice only, its description the key record's) or
`recalls.ended()` (`recall: null`), written by `store_record()` with `g.recall_change` set: `safety_found()` adds
`recalls.changes()` (a line `{change: recall-started | recall-ended, covers, after: the notice}`, written by
`safetylinks.line()` as `! recall-started (batch) https://…`) to the safety-critical changes, so `require_reason()` and
`hold_for_approval()` ask for the reason and the signature and hold it as for a changed link (the pending change
keeps `recall {action, start, notice}`, and `approve_change()` writes it anew with `change_recall()` from the record as
it is then, `since` the approval's time); `journal_first()` adds `recall-started` / `recall-ended` to the event's
detail (before the approval's); `tell_safety_changes()` stays silent and `tell_recall()` sends `recall-started` or
`recall-ended` (alerts: the record, its description, the records covered, the notice, who, the approver, the reason)
to `monitor.recipients()` of the key's owner. `store_record()` refuses, while a recall lasts, a save leaving no
`gs1:recallStatus` link without an end (422 `recall.noticeOpen`), and `remove_record()` a delete (422
`recall.deleteRefused`). `no_default()` lets a record with qualifiers hold no link of the key's default type when the
key has its own record (the document then names the key's default type; 422 `default.required` without one; a
record of a key with explicit default links that has none keeps none; ADR 0078 §4.6). `GET /record` adds `recall`,
`recallCovers`, `recallCount` and the key's `recalls`; `visible_records()` gives `recall`;
`overview.record_quality()` adds `recallsProduct` and `recallsBatch`, and `dates_requests(..., recall=True)` counts the
people's requests with `rc` (`recallRequests`); `requestlog.event_query()`'s outcome `recall` selects them. The tenant
API's record carries `recall`; `POST /v1/recalls/<key>/<value>` and `DELETE` call `change_recall()` (`bodies.FIELDS`:
`start` is a flag). In `app.js`: `showRecall()` (the notice `#recall-notice`: `recall.banner` with the notice's address
from `noticeOf()`, or `recall.bannerUnder` on a record under its product's recall; `#recall-start` on the key's own
record or a batch's, `#recall-end`), `recallStart()` (the dialog `#recall-dialog`: the product or one batch,
`refreshRecallDialog()` with `recall.batchOwn` / `recall.batchNew` and `recall.effectProduct` / `.effectBatch`, the
notice prefilled with the record's recall status link, a reason; sent through `sendWithReason()`, errors shown in
`#recall-msg`), `recallEnd()` (after `ask()`), `recallDone()` (opens the record again; held: `approval.sent`);
`changeSummary()` and `changeLine()` write a recall's line with `recallChange()`; `refreshDefault()` says
`default.none` for a record with qualifiers without a target of the key's type; `fillStateFilter()` offers `recall`,
the list marks `records.recallProduct` / `records.recallBatch`; the overview's tiles `overview.r.recalls` and
`overview.r.recallRequests`; `REQUEST_OUTCOMES` adds `recall` and a row with `recall` carries `requests.recall.*`.

**Item page ([ADR 0011](adr/0011-item-page.md)).** The editor's `#landing-page` (step 3) is sent as `landingPage` by
`collect()` and is part of `editorSnapshot()`; with it, `#links` gets the class `landing` (no row marked as the
default) and `currentDefaultType()` is `gs1:defaultLink`. `refreshDefault()` compares the first row's type with the
shared default only in a key without explicit default links and with the page unticked (`default.shared`,
`default.sharedLocal`); with the page ticked in such a key it says the others keep their targets (`landing.switches`).
`renderLandingUse()` (called by `renderOthers()`) fills `#landing-others` above the targets with the key's other
records by their choice (`landing.othersPage`, `landing.othersOwn`, `landing.more`); a new record starts with
`keyRecordLanding`. The `#branding` view (administrators;
`loadBranding()`, `renderBranding()`, `brandCard()` with a preview in the brand's colours, `textOn()` choosing the
text colour as the resolver does, `saveBranding()` reading the logo with `FileReader`) adds, edits and removes brands.
The overview shows *Item page views* and *Clicks* once either period has any; the Requests screen filters the outcomes
`page` and `click` and tags the form `landing`.

**Record list.** `loadRecords()` fetches `/records` once; `renderRecords()` filters in the browser by key
type (`#records-key`), qualifier (`qualifierMatches()`), author, link problems and text (`fold()` ignores
case and accents). `parseCode()` reads a pasted GS1 Digital Link or bracketed element string, and
`codeRank()` orders the records by their relation to it (exact, more general, more specific).
`filtersToAddress()` writes the filters into the address (`#records?text=&key=&qualifier=&user=&state=&problems=1`,
`history.replaceState`) and `filtersFromAddress()` reads them when the list opens; `applyView()` and
`isRecordsView()` look at the part before `?`. With filters on, `exportSheet()` sends `only` (the ids of
`records.shown`).
`scannedText()` recognises what a scanner (`SCANNED`) or an RFID reader (`EPC`) sends; `readScanned()` asks
`/code/read` once per text (250 ms after typing stops, kept in `scans`) and `parseCode()` then reads the bracketed
answer like a typed element string, the hint saying how it was read.

## 7. Portal API

Base `/portal/api`, session cookie, JSON. Writes need the portal's own `Origin` and a JSON body: one object whose
fields hold the kinds `bodies.FIELDS` lists, else 400 `request.jsonInvalid` or 422 `request.fieldInvalid` before the
route runs (ADR 0040). Every
call checks the role and limits identifiers to the scope of the request (the user's tenant, a support
access, or the operator) and to the user's GS1 Company Prefixes. Errors answer `{"code": "...", "params": {...}}`.
"admin" below means a tenant administrator or a server administrator; "server admin" an administrator of the
operator.

| Method and path | Role | Purpose |
|---|---|---|
| `POST /login` `{username, password}` | — | Sign in (429 `auth.wait` with `seconds`, or `auth.locked` with `minutes` beyond 90 seconds, and `Retry-After` when throttled) |
| `POST /login/code` `{code}` | — | The second step of a sign-in ([ADR 0072](adr/0072-second-factor.md) §2.3): after a right password for an account with a second factor, `POST /login` answers `secondFactor.codeNeeded` with `secondStep: true` and opens no session; this call, within 5 minutes and with the password's fingerprint unchanged, takes a code of the app or a recovery code and opens it (`auth.welcome`, `recoveryLeft` after a recovery code); 401 `secondFactor.codeWrong`, `secondFactor.expired`, or `secondFactor.tooMany` after five wrong codes of the user name in 15 minutes (the password asked again, the owner told) |
| `POST /logout` | — | Sign out: the session's record is removed, so a copy of the cookie stops working too (ADR 0034) |
| `POST /password` `{currentPassword, newPassword}` | any | Change password; other sessions end (their records are removed) and this one gets a new id; a security message when mail is on; 422 `password.breached` for a password in the list of breached passwords (ADR 0076 §2) |
| `GET /sessions` | any | The signed-in user's open sessions: `{sessions: [{id, via, browser, system, created, seen, current}]}`, this browser's first ([ADR 0066](adr/0066-list-of-sessions.md)) |
| `DELETE /sessions/<ref>` | any | Ends one other session of the user, named as on the list (`sessions.ended`; 404 `sessions.unknown`; 400 `sessions.isCurrent` for this browser's); journal `sessions-end` |
| `POST /sessions/end-others` | any | Ends every other session of the user (`sessions.endedOthers` with `count`); journal `sessions-end` with the count |
| `POST /account/export` `{}` | any | The person's archive ([ADR 0085](adr/0085-data-export-and-import.md) §2; [export-format.md](export-format.md) §6), made at once: `application/zip`, `Content-Disposition` `<user>-<date>.gs1suite.zip`; journal `data-export` (`account`) in the person's own trail |
| `GET /account/deletion` | any (also while closing) | What deleting the person's account would do ([ADR 0086](adr/0086-account-and-organisation-deletion.md) §3.1): `graceDays`, `mail` (confirmed by an e-mailed link), `confirm` (`password` or `sso`), `withCode`, `ssoRecent`, `apiKeys` (the keys the person created that still work), `lastAdmin` (the organisation's last enabled administrator), `lastServerAdmin`, `organisation`, `organisationCounts` (for the last administrator: `people`, `records`, `recalls`, `deleted`, `domains`, `apiKeys`; the records `null` when the resolver does not answer), `records` (the choices: `delete`, `operator`), `support`, `scheduled` (`deletion_view()`) |
| `POST /account/deletion` `{username, password, code, organisation, records}` | any, not in support access (403 `deletion.readOnly`) | The person asks for their account's deletion — the organisation's last administrator with `organisation: true` and `records` `delete` (default) or `operator`, the organisation then closed with the account and `organisation-closing` sent to its other people and the server administrators: 422 `deletion.nameWrong` (the user name typed is not theirs), 422 `users.lastAdmin`, 409 `deletion.lastAdmin` `{organisation}` (the organisation not chosen), 422 `deletion.recordsInvalid`, 409 `deletion.already` `{day}`, 422 `signature.invalid` (password or code, counted by the throttles of a signature), 403 `deletion.signInAgain` (single sign-on only, no sign-in within 15 minutes); with mail and an address 202 `deletion.linkSent` `{email}` (journal `deletion-request` with the signature, message `deletion-confirm`), otherwise 200 `deletion.scheduled` `{day}` (journal `deletion-scheduled`, message `deletion-scheduled`; the person's sessions end) |
| `DELETE /account/deletion` | any (also while closing) | The person cancels their scheduled deletion: `deletion.cancelled`, 404 `deletion.none`; journal `deletion-cancel`, message `deletion-cancelled` |
| `GET /second-factor` | any (also while a set-up is due) | The user's second factor: `{on, since, recoveryLeft, fewRecovery, required, sso}` ([ADR 0072](adr/0072-second-factor.md)) |
| `POST /second-factor/setup` · `POST /second-factor/confirm` `{code}` | any (also while a set-up is due) | A new secret, pending 15 minutes (`{secret}` in groups of four, `uri` (otpauth), `qr` (SVG data URI), `minutes`); then confirmed with a code of the app (`secondFactor.on`, the ten `recovery` codes once, `ended` sessions; 422 `secondFactor.codeWrong`, `secondFactor.setupExpired`); the other sessions end, journal `second-factor-on`, message `second-factor-on` |
| `POST /second-factor/recovery` `{password}` · `DELETE /second-factor` `{password, code}` | any | New recovery codes (`secondFactor.newCodes`; journal `second-factor-codes`); turning it off with the password and a code or a recovery code (`secondFactor.off`; 422 `secondFactor.isRequired`, `secondFactor.notOn`, `secondFactor.codeWrong`, `password.currentWrong`; journal and message `second-factor-off`) |
| `GET /login/options` | — | `{passwordRecovery}`: whether the sign-in page offers recovery (mail on) |
| `POST /password/forgot` `{login, language}` | — | Recovery link by e-mail to the account of that user name or address, when it may sign in and has an address; always `password.recoverySent` (404 `password.recoveryOff` when mail is off, 429 `password.recoveryLimit`) |
| `POST /password/link/check` `{token}` · `POST /password/link` `{token, newPassword, language}` | — | A single-use link: `{user, purpose, min}` or 410 `password.linkInvalid`; then the password set (`password.set`, `purpose`), the link used up (429 `password.linkLimit` after ten invalid links from one address); 422 `password.breached` (the link kept) |
| `POST /account/deletion/check` `{token}` · `POST /account/deletion/confirm` `{token}` | — | A deletion's e-mailed link ([ADR 0086](adr/0086-account-and-organisation-deletion.md) §3.3; tokens of purpose `delete` only): `{user, day, graceDays, organisation, records}` (the organisation's name and the records' choice when it goes too) without using it; then the account closed, the link used up: `deletion.scheduled` `{day}`, `user` (journal `deletion-scheduled`, message `deletion-scheduled`); 410 `deletion.linkInvalid`, 409 `deletion.already`, 429 `password.linkLimit` after ten invalid links from one address |
| `GET /preferences` · `PUT /preferences` `{language, notify: {jobs}}` | any | The user's e-mail address (read only), the language of his messages and the optional categories (`preferences.saved`, `preferences.languageInvalid`, `preferences.categoryUnknown`) |
| `GET /config` | any | User, role (the one that applies), `mustChange` and `mustChangeReason` (`breached`, ADR 0076 §2.3), `accountRole`, `serverAdmin`, `tenant` and `support` (`{id, name, disabled}` or `null`), prefixes, resolver address, link types, keys with qualifiers and shapes, languages, import limits, data attributes, session limits (`session`: `idleSeconds`, `warningSeconds`, `endsIn`, `maxHours`), `mail` (`{enabled}`), `requestLog` (`{days, whole}`: the log's retention, 0 when off, and whether the user sees the whole installation), `exportLimit` (the most rows the user may export, `null`: no limit; ADR 0012 §8), `gcpTable` (`{date, count}` of GS1's GCP length table, or `null`; ADR 0015), `epc` (each key with an EPC and what a record needs first: `{qualifier}`, `{serialAfter}` or `{}`; ADR 0010 §8), `approvals` (whether the *Approvals* screen is offered: the scope's editors and administrators when it requires approval or has pending changes; ADR 0073 §4.9), `timeZone` and `linkWarningDays` (the time zone of the links' validity dates and the days of the warning before an end; ADR 0077) and `preferences` (as `GET /preferences`) |
| `GET /session` | any (also while a new password or a second factor's set-up is due) | Renews the session; answers the same session limits |
| `GET /record?key=&value=&qualifiers=/10/L1` | reader | One record: `exists`, `description`, `links`, `defaultLinkType`, `sharedDefaultLinkType`, `digitalLink`, `otherEntries` (each with `informative`), `qualifiers` (the record's own), `informative` (typed) and `storedInformative`, `hasKeyRecord`, `revision` (also the `ETag`; `null` and no header for a record that does not exist, [ADR 0058](adr/0058-record-revision.md)), `pendingApproval` (its change waiting for a second person, as `GET /approvals` lists it, or `null`; [ADR 0073](adr/0073-safety-critical-links.md) §4.8) |
| `POST /record` `{key, value, qualifiers, description, links:[{linkType, url, title, hreflang, validFrom?, validUntil?}], keyRecord?, reason?, signature?}` | editor | Create (201) or replace (200); the first link is the default. `validFrom` and `validUntil` ([ADR 0077](adr/0077-link-validity-dates.md)): a date alone, a date and time in `PORTAL_TIME_ZONE`, or an instant with its offset; 422 `link.validFromInvalid`, `link.validUntilInvalid`, `link.validityOrder` (`position`), `link.validityOverlap` (`first`, `second`), `link.defaultGap` (`at`, the key's own record only); `GET /record` gives them in UTC. With a serial number, 22 and 10 in `qualifiers` are stored as informative. `keyRecord: {mode: copy\|target, description, url}` also creates the key's own record first (`save.createdWithKey`, `keyRecordCreated`). The answer carries `warnings` (`safety.check()`, [ADR 0022](adr/0022-answering-level.md) §2.5; never a refusal) and the new `revision` (and `ETag`). Optional `If-Match` / `If-None-Match: *`: 412 `record.changed`, nothing written, when the record is no longer the one read (ADR 0058). With approval required (ADR 0073 §4), a change of a safety-critical link answers 202 `approval.pending` (`pending`, `expiresAt`, `url`, `changes`) and nothing is written; 409 `approval.pendingExists` (`author`, `at`) while another waits. `DELETE /record` likewise. `reason`: the reason for change (ADR 0075 §2), kept in the journal event; required, 422 `change.reasonRequired` (`record`, `changes`), when the organisation requires one and the save changes a safety-critical link; 422 `change.reasonTooLong` beyond 500 characters |
| `GET /record/answers?key=&value=&qualifiers=` | reader | The map of the record's answers ([ADR 0082](adr/0082-answer-map.md) §5): `answers.build()` on the key's records as `read_entries()` gives them and the organisation's strict mode (`strict_for()`): `tiers` (`serial`, `batch`, `variant`, `key`, each with `records` and `open`), `lines` (each `request` {`kind`: key, language, record, otherBatch, serial, type, typeOtherBatch, linkset; `qualifiers` — `…` for a batch or serial without a record —, `linkType`, `language`, `tier`}, `stations` [{`tier`, `state`: pass, answer, withheld; `reason`: noRecord, noLink, ended, scheduled, off, recall}], `answer` {`status`, `kind`: redirect, choice, linkset, recall, noLink, withheld, unknown; `link`, `count`, `level`, `tier`, `match`, `fallback`, `recall`, `dates`}), at most 20; `unreached` [{`level`, `tier`, `link`, `reason`: ended, scheduled, off, other; `since`}], `strict`, `records`, `recalls`, `now`; the record's own refusals (`check_access()`, the key's checks) |
| `POST /record/switch` `{key, value, qualifiers?, off, others?, reason?}` | editor | Switches the record off (`off: true`) or on ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §7.1): `switchedOff` written through the data entry API, each record a version in the journal (detail `switch-off` / `switch-on`, the reason); `others` with the key's own record switches the key's other records too; `{code: record.switchedOff\|record.switchedOn, count, switchedOff, revision}` (`count`: the records written, a record already in that state left alone); 422 `record.notFound`, `request.fieldInvalid` (`off`) |
| `POST /record/recall` `{key, value, qualifiers, start, url?, title?, hreflang?, reason?, signature?}` | editor | Starts (`start: true`, with the notice) or ends a recall of the key's own record or a batch's ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §6): `recall` and the notice written through the data entry API (a batch without a record gets one with the notice only), a version in the journal (detail `recall-started` / `recall-ended`), `recall-started` / `recall-ended` to the organisation's administrators; a safety-critical change: 422 `change.reasonRequired`, `change.signatureRequired`, 202 `approval.pending`, 409 `approval.pendingExists` as for a save; 422 `recall.notAllowed`, `recall.already`, `recall.notInEffect`, `record.notFound`, `default.required`, the target's refusals for the notice; 200 `recall.started` / `recall.ended` with `since`, `revision` and the warnings |
| `POST /record/warnings` (the body of `POST /record`) | editor | The warnings of ADR 0022 §2.5 for the record the editor holds, before saving; nothing written: `{warnings: [{code, params}]}` (`warning.walkUp`, `warning.productLevel`, `warning.nearDuplicate`, `warning.noLanguage`, `warning.languageGap`, `warning.linkEnded`, `warning.safetyEnds`); an empty list for a key or qualifier not yet valid or outside the user's scope |
| `DELETE /record?key=&value=&qualifiers=&reason=` (body `{signature?}`) | editor | Delete one record, keeping the others of the key; optional `If-Match` (412 `record.changed`, ADR 0058); `reason` as for `POST /record`; `signature` `{password, code?}` in the JSON body, never in the address (ADR 0075 §3) |
| `GET /records` | reader | Every record with kind, qualifiers, `informative`, description, default link type, number of links, created/updated by and when, `noKeyRecord`, `breaksRules`, `dates` (`linkdates.summary()`: links ending within 14 days with `nextEnd`, ended, ended in the last 14 days, not started; `null` without dated links; ADR 0077 §7) |
| `POST /export` `{format: xlsx\|csv, labels, only}` | reader | Spreadsheet of every record, or of those in `only` (`anchor\|qualifier path`, what a filtered list shows); the export limits apply (ADR 0012 §8) |
| `POST /import/preview` `{filename, data (base64), labels, checkLinks}` | editor | Validation and comparison; `token`, `records` (with `informative`, `informativeBefore`, `noKeyRecord`, `warnings` of ADR 0022 §2.5 computed on the key's records as they will be after the import), `errors`, `counts`, `warningCount` (valid records with a warning), `links`, `keysWithoutRecord` |
| `POST /import/apply` `{token, createKeyRecords?, reason?, signature?}` · `GET /import/status?token=` · `POST /import/cancel` `{token}` | editor | Queue a previewed import for the worker (with `createKeyRecords`, the keys' own records first; `reason`, one reason for change for every record, ADR 0075 §2.2: a record that needs one fails with `change.reasonRequired` without it); `state` (`queued`, `running`, `finished`, `failed`, `cancelled`), `done`, `total`, `stalled`, `cancelling`, `error`, and the results when finished or cancelled; stop it (the user's own; answers the status) |
| `POST /links/check` `{urls}` | editor | Check addresses (editor) |
| `POST /links/jobs` `{scope: all\|urls}` · `GET /links/jobs/{token}` · `POST /links/jobs/{token}/cancel` · `GET /links/last` | editor · editor · editor · reader | Background link check (status: `state` `queued`\|`running`\|`finished`\|`failed`\|`cancelled`, `done`, `total`, `stalled`, `cancelling`, `error`); stop it (the user's own; answers the status) |
| `GET /history?key=&value=&qualifiers=` | reader | Versions of a record made in the scope of the request, with content |
| `GET /users` · `POST /users` `{username, role, prefixes, email, tenant}` · `PUT /users/{name}` `{role, prefixes, email, disabled, ssoForget}` · `POST /users/{name}/reset` · `DELETE /users/{name}` | admin | User administration: a server admin manages every user (`tenant` chooses the organisation; the answer to GET adds `tenants`), a tenant administrator the users of his tenant; `tenantName` and `invited` on each user; temporary passwords in the answer; an organisation's administrator who met 5 `users.exists` in 15 minutes gets `users.nameLimit` (429, ADR 0036). With mail on: `POST /users` with `invite` and an address answers `users.invited` without a password; `reset` answers `users.resetSent` (a link by e-mail) for a user with an address |
| `DELETE /users/{name}/second-factor` | admin | An administrator removes a user's second factor ([ADR 0072](adr/0072-second-factor.md) §2.2.5): an organisation's administrator for its users (another's: 422 `users.unknown`), a server administrator any; not one's own (`users.notSelf`), never in support access (403 `secondFactor.readOnly`); 422 `secondFactor.notOnUser`; the user's sessions end, journal `second-factor-reset` in the user's organisation's trail, message `second-factor-off` with who did it (`secondFactor.reset`) |
| `DELETE /tenants/{id}/deletion` | server admin | A server administrator cancels an organisation's deletion during the grace period ([ADR 0086](adr/0086-account-and-organisation-deletion.md) §4.4, mock-up 70): the organisation and its requester's account open again; `deletion.cancelledOrganisation` `{name}`, 404 `deletion.none`, 404 `tenants.unknown`; journal `deletion-cancel` (`<user> by <administrator> with the organisation <id>`), message `deletion-cancelled` to the requester |
| `DELETE /users/{name}/deletion` | admin | An administrator cancels the scheduled deletion of an account they manage ([ADR 0086](adr/0086-account-and-organisation-deletion.md) §4.4; another organisation's: 422 `users.unknown`): `deletion.cancelledFor` `{user}`, 404 `deletion.none`; journal `deletion-cancel` (`<user> by <administrator>`), message `deletion-cancelled`. `GET /users` gives each account's `deletionAt` |
| `GET /tenants` · `POST /tenants` `{name, prefixes}` · `PUT /tenants/{id}` `{name, prefixes, disabled}` · `DELETE /tenants/{id}` | server admin | Organisations; GET adds `users`, `records`, `deletion` (`deletion_view()` with `by` and `records` while the organisation is closed for its deletion, ADR 0086) and `prefixChecks` (each prefix against GS1's table, ADR 0015) per tenant, `operatorRecords`, `exportMaximum`, `gcpTable` and `targetsRequired` (as `PUT /targets/required` answers; ADR 0074 §2.2) |
| `GET /gcp` · `POST /gcp[?confirm=1]` (body: GS1's XML, `application/gzip` or `application/xml`) | server admin | GS1's GCP length table ([ADR 0015](adr/0015-gcp-length-table.md)): `table` (`date`, `count`, `lengths`, `uploadedBy`, `uploadedAt`, `sha256`, or `null`) and `age` (`date`, `days`,
`maxDays`, `old`: `monitor.gcp_age()`, ADR 0008 §3.1; `null` without a list); the upload answers `gcp.loaded` (`date`, `count`) with `table`, 409 `gcp.older` (`date`, `current`) unless `confirm=1`, 422 with the parser's code, 403 `gcp.readOnly` in support access; journal `gcp-upload`. The only routes that take a body other than JSON (`RAW_UPLOADS`), with types a form of another site cannot send |
| `GET /forwarding` · `PUT /forwarding/fallback` `{enabled, url}` · `POST /forwarding/rules` `{prefix, target, mode, enabled, note}` · `PUT /forwarding/rules/{prefix}` `{target, mode, enabled, note}` · `DELETE /forwarding/rules/{prefix}` | server admin | Forwarding ([ADR 0018](adr/0018-forwarding.md)): `fallback` (`enabled`, `url`, `default`, `updated`, `updatedBy`), `rules` (each with `organisations`, the organisations whose prefixes it overlaps), `readOnly` (support access); every change answers the same with a message code (`forwarding.fallbackSaved`, `fallbackOff`, `ruleSaved`, `ruleRemoved`) and is a journal event (`forwarding-fallback`, `forwarding-rule-create`, `-update`, `-remove`); 422 `forwarding.*`, 404 `forwarding.unknownRule`, 403 `forwarding.readOnly` during support access |
| `GET /appearance` · `PUT /appearance` `{title, colour, action, accent, logo, icon}` · `DELETE /appearance` | anyone · server admin | The installation's appearance ([ADR 0019](adr/0019-appearance.md)): `appearance.public()`. PUT saves it (`logo`, `icon`: base64 or a data URI to replace, `""` for the project's, absent to keep; 422 `appearance.titleInvalid`, `colourInvalid`, `colourContrast`, `actionContrast`, `branding.logo*`), DELETE restores the original; both answer `appearance.saved` / `appearance.restored` with `appearance`, 403 `appearance.readOnly` during support access; journal `appearance-save` (`title=… colour=… action=… accent=… logo=yes\|no icon=yes\|no`), `appearance-reset`. For anyone too: `GET /portal/appearance.css` (cached 60 s), `GET /portal/appearance/logo` and `GET /portal/appearance/icon` (the operator's logo and icon, cached a day, or `logo.svg` and `favicon.png`) |
| `GET /about` | anyone | The About page's facts ([ADR 0024](adr/0024-name-and-about.md)): `version` (`git describe --tags`), `commit`, `date` (each `null` when unknown), `repository` (public `https://`; the official repository when unknown), `operator` (`RESOLVER_ORG_NAME` or `null`), `components` (`name`, `group`, `licence`, `url`). The page itself: `GET /portal/about`, for anyone |
| `GET /privacy[?version=n]` · `PUT /privacy` `{text, note}` | anyone · server admin | The privacy notice ([ADR 0017](adr/0017-privacy-notice.md)): `notice` (the version in force or asked for, `null` before the first; 404 `privacy.unknown`), `current`, `versions` (newest first, no text), `operator`, `days`. PUT publishes a new version (422 `privacy.*`; 403 `privacy.readOnly` during support access); journal `privacy-publish`. The page itself: `GET /portal/privacy`, for anyone |
| `POST /legacy-records` `{format: json\|csv\|xlsx, labels}` | server admin | Records outside the rules ([ADR 0056](adr/0056-records-outside-the-rules.md)): JSON (the default) `total`, `anchors`, `targets`, `byProblem` and the first 20 `rows` (`legacy.rows()`), read from `GET /summary?links=true` of the whole installation; `csv`/`xlsx` every row as a file (`records-outside-the-rules-<stamp>`), the export limit of the role, journal `legacy-export` (`<format> anchors=N targets=M`); 422 `legacy.format`, 403 `access.serverAdmin` in support access, 502 when the data entry API cannot be read. Changes nothing |
| `GET /gcp/lookup?key=&value=` | any | The key's GS1 Company Prefix by the table: `prefix`, `length` (0: not a GS1 Company Prefix; `null`: no entry), `date`; `{table: null}` without a table |
| `PUT /exports/maximum` `{maximum}` | server admin | The most rows one export may hold in any organisation ([ADR 0012](adr/0012-single-sign-on.md) §8), `null` or empty lifts it: `exports.maximumSaved` (`max`) or `exports.maximumCleared`, `maximum`; 422 `exports.maximumInvalid` (`max`); 403 `exports.readOnly` in support access; journal `export-maximum` |
| `PUT /targets/required` `{enabled}` | server admin | Whether the installation requires a list of hosts before an organisation (or the operator) saves safety-critical links ([ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §2.2): `targets.requiredOn` / `targets.requiredOff` with `targetsRequired` (`enabled`, `updated`, `updatedBy`, `organisations`: the enabled ones without a list, `operator`: whether the operator has none); 422 `targets.requiredInvalid`; 403 `targets.readOnly` in support access; journal `target-hosts-required` |
| `PUT /targets/hosts` `{tenant, hosts, scope}` | admin | The hosts the organisation's targets may point to ([ADR 0037](adr/0037-target-addresses.md) §2.2; `tenant` its id, or `operator` for the keys no organisation holds; `hosts` a list of names or a text; `scope` `all` or `safety`, kept when absent, ADR 0074 §2.1; 422 `targets.scopeInvalid`): an organisation's administrators their own (another's or the operator's: 404 `tenants.unknown`), a server administrator any; `targets.saved` (or `targets.savedAny` for an empty list) with `targets` (as on the organisation's page); 422 `targets.invalid`, `targets.hostInvalid` `{host}`, `targets.tooMany` `{max}`; 403 `targets.readOnly` in support access; journal `target-hosts` (`hosts=` the names or `-`) when it changes |
| `PUT /resolution/strict` `{tenant, enabled}` | admin | The strict mode for safety-critical link types ([ADR 0022](adr/0022-answering-level.md) §2.4; `tenant` its id, or `operator` for the keys no organisation holds): an organisation's administrators their own (another's or the operator's: 404 `tenants.unknown`), a server administrator any; `resolution.strictOn` or `resolution.strictOff` with `resolution` (as on the organisation's page); 422 `resolution.invalid` (not a boolean); 403 `resolution.readOnly` in support access; journal `resolution-strict` (`strict=on` or `off`) when it changes |
| `PUT /second-factor/required` `{tenant, enabled}` | admin | Whether the organisation (`operator`: the operator's own editors) requires a second factor of its editors and administrators ([ADR 0072](adr/0072-second-factor.md) §2.4), set as the strict mode is: an organisation's administrators their own (another's: 404 `tenants.unknown`), a server administrator any; `secondFactor.requiredOn` or `secondFactor.requiredOff` with `secondFactor` (as on the organisation's page); 422 `secondFactor.invalid`; 403 `secondFactor.readOnly` in support access; journal `second-factor-required` when it changes. While a second factor is required of a signed-in account that has none (a server administrator always), every other call answers 403 `secondFactor.setupRequired` but `/config` (`secondFactorSetup: true`), `/session`, `/password`, `/logout` and the set-up's |
| `PUT /approval/required` `{tenant, enabled}` | admin | Whether changes of the organisation's safety-critical links wait for a second person ([ADR 0073](adr/0073-safety-critical-links.md) §4.1), set as the strict mode is (another organisation's: 404; in support access 403 `approval.readOnly`); 422 `approval.tooFew` (`count`) while fewer than two enabled editors or administrators could approve; `approval.requiredOn` / `approval.requiredOff` with `approval` (`required`, `updated`, `updatedBy`, `approvers`, `editable`); journal `approval-setting` |
| `POST /organisation/export` `{tenant}` | admin | An organisation's archive ([ADR 0085](adr/0085-data-export-and-import.md) §3), as a job of the worker (type `export`): `tenant` its id, or `operator`; an organisation's administrators their own (another's or the operator's: 422 `tenants.unknown`), a server administrator any (support access: journal in the organisation's trail with `support-access`, the message `data-export-support` to its administrators) and the operator's; 202 `dataExport.started` with `export` (a row as below); 409 `dataExport.running` while one of that organisation is queued or running; journal `data-export` (`organisation`). When ready, the message `data-export-ready` to who asked |
| `GET /organisation/exports?tenant=` | admin | The organisation's exports of the last 30 days, newest first (at most 20): `exports` [{`id` (only for who asked), `requestedAt`, `by`, `support`, `state`, `done`, `total`, `stalled`, `error`, `size`, `until` (while the file lasts), `expired`, `download`}], `fileHours`; the same scope rules |
| `GET /organisation/exports/<token>` | admin | The archive, for who asked only (else 404 `dataExport.unknown`) while they may still export that organisation: `application/zip`, `<organisation>-<date>.gs1suite.zip`; 410 `dataExport.gone` `{hours}` before it is ready or after its day; journal `data-export-download` |
| `PUT /organisation/time-zone` `{tenant, timeZone}` | admin | An organisation's time zone ([ADR 0087](adr/0087-organisation-time-zone.md)): an IANA name, or `""` for the installation's; its administrators their own, a server administrator any (404 `tenants.unknown` for another's), not in support access (403 `details.readOnly`), never the operator's (422 `timeZone.operator`); 422 `timeZone.unknown`; `timeZone.saved` / `timeZone.unchanged` `{zone}` with `timeZone` (`timezones.view()`); journal `time-zone` (`<before> -> <after>`, `installation` for none). `GET /organisation` gives `timeZone` (`zone`, `installation`, `installationOffset`, `updated`, `by`, `editable`, `choices`); `GET /config` `timeZone` (the request's zone) and `timeZoneOrganisation` (the organisation's name when the zone is its own); `GET /tenants` each organisation's `timeZone` |
| `PUT /organisation/details` `{tenant, details}` | admin | An organisation's details ([ADR 0079](adr/0079-organisation-details.md)): `tenant` its id, or `operator` for the keys no organisation holds; `details` `{legalName, gln, glnDeclared, registration, street, postalCode, locality, region, country, email, telephone, website, published}`, replacing the details kept; an organisation's administrators their own (another's or the operator's: 404 `tenants.unknown`), a server administrator any and the operator's; `details.saved` or `details.unchanged` with `details` (as on the organisation's page); 422 `details.invalid`, `details.textInvalid` `{field, max}`, `details.glnInvalid` `{detail}`, `details.glnOutside` `{gln, prefixes}`, `details.glnOther` `{gln}`, `details.countryInvalid`, `details.emailInvalid`, `details.telephoneInvalid`, `details.websiteInvalid`; 403 `details.readOnly` in support access; journal `organisation-details` (`fields=` the names of the fields changed, `published=true\|false` when the switch changed; never the values) |
| `PUT /signature/required` `{tenant, enabled}` | admin | Whether changes of the organisation's safety-critical links, and their approval, need an electronic signature ([ADR 0075](adr/0075-reason-for-change-and-signature.md) §3.1; it implies the reason), set as the reason is (another organisation's: 404; in support access 403 `signature.readOnly`); 422 `signature.invalidSetting`; `signature.requiredOn` / `signature.requiredOff` with `signature` (`required`, `updated`, `updatedBy`, `editable`); journal `signature-required` when it changes. Where it is on, `POST /record`, `DELETE /record`, `POST /import/apply` and `POST /approvals/<id>/approve` take `signature` `{password, code?}`: 422 `change.signatureRequired` (`record`, `changes`, `withCode`, `user`; `approval` or `importing`) when it is missing, `signature.invalid`, `signature.unavailable`, `auth.locked` |
| `PUT /reason/required` `{tenant, enabled}` | admin | Whether changes of the organisation's safety-critical links need a reason for change ([ADR 0075](adr/0075-reason-for-change-and-signature.md) §2.1), set as the approval is (another organisation's: 404; in support access 403 `reason.readOnly`); 422 `reason.invalid`; `reason.requiredOn` / `reason.requiredOff` with `reason` (`required`, `updated`, `updatedBy`, `editable`); journal `reason-required` when it changes |
| `GET /approvals` | editor | The scope's pending changes, newest first: `{required, approvers, days, pending: [{id, record, anchor, description, qualifiers, kind, changes, author, via, created, expiresAt, state, own}]}` (ADR 0073 §4.9; not in support access, where the role is a reader's) |
| `POST /approvals/<id>/approve` · `POST /approvals/<id>/reject` `{reason}` · `DELETE /approvals/<id>` | editor | Approve (written by the normal path with the record's revision: `approval.approved`, or 409 `approval.recordChanged` and the change closed as `conflict`), reject (an optional reason told to the author: `approval.rejected`) or withdraw one's own (`approval.withdrawn`); 403 `approval.ownChange` (approve or reject one's own), `approval.notOwn` (withdraw another's), `access.prefix` (outside the approver's prefixes); 404 `approval.unknown` (another scope's); 409 `approval.closed` (no longer open); journal `approval-approved`, `-conflict`, `-rejected`, `-withdrawn` |
| `PUT /safety/checks` `{tenant, frequency}` | admin | How often the organisation's safety-critical links are checked by the portal itself (`daily`, `weekly`, `off`; [ADR 0073](adr/0073-safety-critical-links.md) §3), set as the strict mode is: an organisation's administrators their own (another's: 404 `tenants.unknown`), a server administrator any and the operator's; `safety.checksSaved` with `safetyChecks` (as on the organisation's page); 422 `safety.frequencyInvalid`; 403 `safety.readOnly` in support access; journal `safety-checks` when it changes |
| `PUT /exports/limits` `{tenant, limits: {reader, editor, api}}` | admin | An organisation's limits per role (`tenant` its id, or `operator`), each `null` (the maximum) or 0 to the maximum: an organisation's administrators their own (another's: 404 `tenants.unknown`), a server administrator any and the operator's; `exports.saved` with `exports` (as on the organisation's page); 422 `exports.invalid` (`max`); 403 `exports.readOnly` in support access; journal `export-limits` |
| `POST /support` `{tenant, reason}` · `DELETE /support` | server admin | Open and close read-only support access to a tenant, recorded in its audit trail; an opening is told to the tenant's administrators (`support-open`, ADR 0068) |
| `GET /audit` · `GET /audit.csv` (`user`, `from`, `to`, `q`, `limit`, `origin`) | admin | Audit trail of the scope: a tenant's; the operator's plus what operator users did to tenants; a tenant's during support access; with `origin` (an import's token) the journal imported into the trail with that import, read only, each event with `imported` and `origin` (ADR 0085 §5.5). `imports`: the imports whose journal the trail holds (`id`, `origin`, `at`, `events`). Events carry `tenant`, `tenantName`, `byOperator` and a record change's `reason` and `signatures` (ADR 0075); the CSV adds `organisation`, `by_operator`, `reason`, `signed_by`, `signature_meaning`, `signature_method` and `signed_at` (two signatures joined by ", "); `q` also searches the reasons |
| `POST /organisation/import/parts` `{upload?, index, data}` | server, not in support access (403 `access.serverAdmin`) | One part of an archive to import ([ADR 0085](adr/0085-data-export-and-import.md) §5), base64 of at most 512 kB, in order from 0 (the first without `upload`: a new one): `{upload, received}`; 422 `dataImport.partInvalid` (out of order, empty, too large, not base64), `dataImport.tooLarge` `{mb}` past `PORTAL_IMPORT_MAX_MB` (the parts discarded). Kept in `export_files` for 24 hours, for the administrator who sent it |
| `POST /organisation/import/check` `{upload}` | server, not in support access | Step 1: the archive checked (`datatransfer.open_archive()`): `archive` (`format`, `version`, `madeAt`, `madeBy`, `suiteVersion`, `installation`, `files`, `organisation` `{id, name, prefixes, operator}`, `counts` per file, `bytes`, `sha256`), `targets` (`operator`, `new` `{possible, code?, params?}`, `existing` [{`id`, `name`}]); 422 with the archive's refusal, `dataImport.uploadGone` |
| `POST /organisation/import/preview` `{upload, target, name?}` | server, not in support access | Step 2: the target checked (`dataimport.target_of()`: 422 `dataImport.prefixHeld`, `prefixesOutside`, `notOperator`, `operatorOnly`, `noPrefixes`, `tenants.nameExists`, `tenants.unknown`), then the preview queued as a job (type `data-import`, phase `preview`): 202 `dataImport.previewStarted` `{token}` |
| `POST /organisation/import/apply` `{token, replace, reason?, signature?}` | server, not in support access | Step 3: the import queued from a preview finished within 30 minutes (422 `dataImport.previewExpired`; once: `dataImport.alreadyApplied`; 409 `dataImport.running`; `dataImport.uploadGone`); into an existing organisation that requires a signature or a reason, 422 `change.signatureRequired` / `change.reasonRequired` as for a spreadsheet import (ADR 0075). 202 `dataImport.started` `{token}`; journal `data-import` in the target's trail when done |
| `GET /organisation/import/<token>` | server | A preview's or an import's state (`jobs.status()`), `phase`, `target`, `name`; failed: `error`, `params`; finished: `preview` (per part `added`, `identical`, `differs`, `refused`, `reasons`, `items`; `journal`, `after`, `items`, `target`, `archive`) or `results` (`created`, `users` [{`user`, `how`}], `settings` refused, `parts`, `journal`, `apiKeys`, `tenant`). Only for who started it (404 `dataImport.unknown`) |
| `GET /audit/verify` (`receipt`) | admin | The hash chains of the scope verified ([ADR 0026](adr/0026-journal-integrity.md) §2.4): an organisation's (also in support access), every chain for a server administrator outside support access. `chains` (each `journal.verify()`: `chain`, `events`, `first`, `last`, `head` as `<chain>:<seq>:<hash>`, `keyed`, `otherKey`, `ok`, `problem` `{kind, seq}`, `receipt` when one was given, `tenantName`), then each journal imported into the trail (ADR 0085 §5.5:
`dataimport.verify_imported()`, `imported`, `import`, `origin`, the chain `imported:<origin>/<trail>/<category>`), `keyed`; 422 `journal.badReceipt` for a receipt that is not one or names a chain outside the scope. Any record change answers 503 `journal.unavailable` when its journal entry cannot be written first |
| `POST /digital-link` `{key, value, qualifiers, attributes:[{ai, value}]}` | reader | Digital Link with data attributes checked by the engine; nothing stored |
| `GET /qrcode?key=&value=&qualifiers=&format=png\|svg\|pdf\|zip&hri=full\|key\|none&version=auto\|1-40&ecl=l\|m\|q\|h&size=80…200&linear=none\|auto\|upce&domain=&attr=AI:value` | reader | Label; headers `X-QR-Version`, `X-QR-Level`, `X-QR-Modules`, `X-Linear-Symbol`; 422 `qr.tooSmall` / `qr.tooLong`, `label.sizeInvalid`, `label.linearInvalid`, `label.linearNotPossible`, `domains.unusable` |
| `GET /keys` · `POST /keys` `{name, scopes, days, prefixes, addresses}` · `DELETE /keys/{id}` · `PUT /keys/{id}/addresses` `{addresses}` | admin | API keys of the account's own scope (a tenant administrator's organisation; the operator for a server administrator, also during support access): the list with `scopes`, `maxDays`, `defaultDays`, `ratePerMinute`; creation answers `key` (shown once) and `item`; delete revokes; `addresses`: the addresses and networks the key may be used from (ADR 0076 §3; 422 `apikeys.addressInvalid`, `apikeys.addressTooMany`, `apikeys.notActive`; `apikeys.addressesSaved`; journal `apikey-addresses` with the counts) |
| `GET /requests?from=&to=&code=&outcome=&device=&browser=&country=&automated=&before=&limit=` | any | Resolver requests in the scope of the request ([ADR 0006](adr/0006-resolver-request-log.md)), newest first, at most `limit` (1–500, 200): `events` (`at`, `method`, `form`, `epc`, `key`, `value`, `anchor`, `qualifiers`, `attributes`, `linkType`, `status`, `outcome`, `level`, `target`, `ms`, `language`, `device`, `referrer`, `country`, `browser`, `region`, `city`, `path`, and `organisation` for the whole installation), `next`, `days` (the scope's retention), `whole`; 422 `requests.badDate` / `requests.badFilter`, 503 `requests.unavailable` |
| `GET /requests/places` (same filters, and `tenant=<id>\|operator`) | any | The map of requests (ADR 0006, section 10): `countries` (`[code, n]`), `places` (`country`, `region`, `city`, `position` or `null`, `requests`; the 5,000 most frequent), `total`, `located`, `whole`; `tenant`: the overview's map of a server administrator's view of one organisation or the operator (`scoped_view()`, ignored for anyone else; ADR 0006 §13), 422 `tenants.unknown` |
| `GET /requests.csv` (same filters) | any | Up to 50,000 of them as CSV (UTF-8 with BOM, `;`, cells protected); journal `requests-export` |
| `GET /requests/daily?days=30` | any | `days`: `[{day, total, automated, outcome}]`, oldest first, in the scope (past days from `request_daily`, today from the events); `timeZone` |
| `GET /requests/retention` · `PUT /requests/retention` `{days}`, `{tenant, days}` or `{maxMegabytes}` | any · admin | How long requests are kept (ADR 0006, section 8): `enabled`, `default` (`RESOLVER_LOG_DAYS`), `days` (the installation's), `max`, `scopeDays`, `canSetGlobal`, `organisations` (`id`, `name`, `logDays`, `days`, `editable`, `space`: every one for a server administrator, the own for an organisation's administrators, none for others), `space` (the whole log: `events`, `bytes`, `indexBytes`, `dataBytes`, `used`; server administrators), `maxBytes` and `maxMegabytes` (the most space and its largest value; server administrators, otherwise `null`). PUT `{days}` or `{maxMegabytes}` (`null`: no limit; 422 `requests.spaceInvalid` with `max`; journal `requestlog-space`): server administrators outside support access; `{tenant, days}` (`null`: the installation's): the organisation's administrators or a server administrator; 422 `requests.retentionInvalid` (`max`), `requests.retentionOff`; journal `requestlog-retention` |
| `GET /requests/api?from=&to=&key=&before=&limit=` | admin | The tenant API's calls of the scope (every organisation's for a server administrator): `calls` (`at`, `key`, `keyName`, `organisation`, `method`, `operation`, `status`, `ms`), `next`, `whole` |
| `GET /domains` · `POST /domains` `{domain, mode, stem}` · `PUT /domains/{domain}` `{mode, stem, defaultFor}` · `POST /domains/{domain}/verify` · `POST /domains/{domain}/check` · `DELETE /domains/{domain}` | admin | The organisations' own domains ([ADR 0009](adr/0009-tenant-domains.md)) of the account's scope (a server administrator lists every domain with `organisation`; support access: read only, 403 `domains.readOnly`); each domain's `certificate` (ADR 0009 §7); `hostRun` (`at`, `ok`, `late`) for server administrators outside support access, else `null`; `domains.*` codes |
| `GET /organisation[?id=<tenant id>\|operator]` | admin | An organisation's page ([ADR 0013](adr/0013-administration-and-navigation.md)): `id`, `name`, `operator`, `prefixes`, `disabled`, `records`, `users` (public), `domains`, `brands`, `sso` (no secret), `apikeys`, `alerts` (the last 20 of the history), `exports` (`maximum`, `limits`, `effective` per role — `reader`, `editor`, `admin`, `api` —, `editable`), `resolution` (the strict mode, `editable`, and `lacking`: `{count, records}` — the first ten batch or serial records lacking a safety-critical type a broader record of their key holds, `safety.lacking()` — or `null` when the resolver cannot be read), `targets` (the hosts its targets may point to and their `scope`, `targets.hosts()`, `editable`, `required`: the installation's requirement; ADR 0037, ADR 0074), `secondFactor` (`required`, `updated`, `updatedBy`, `editable`, `missing`: the names of whom it is required and who have none; ADR 0072), `safetyChecks` (`frequency`, `updated`, `updatedBy`, `lastRun`, `count`, `failing`, `waitingBudget`, `editable`; ADR 0073), `recallWalkups` (`checkedAt`, `state`, `count`: requests, `codes`, `groups`: the first 20 `{code, level, requests}`, `noLog`: the scope keeps no request log; ADR 0074 §3), `approval` (`required`, `updated`, `updatedBy`, `approvers`, `editable`; ADR 0073 §4), `reason` (`required`, `updated`, `updatedBy`, `editable`; ADR 0075 §2), `signature` (the same; ADR 0075 §3), `details` (`details`, `updated`, `updatedBy`, `prefixes`, `glnWithin`, `editable`, `countries`: the ISO 3166-1 alpha-2 codes; ADR 0079), `prefixChecks` and `gcpTable` (ADR 0015), `canEditPrefixes`, `readOnly`; an organisation's administrator always gets their own, a server administrator any (the operator's without `id`), in support access the organisation in support; `tenants.unknown` 404 |
| `GET /alerts?tenant=&kind=&from=&to=` | admin | The alert history, newest first, at most 500: `alerts` (`check`, `kind`, `tenant`, `organisation`, `raisedAt`, `endedAt`, `endedAs`, `detail`), `kinds`, `historyDays`, `tenants` (server administrators); an organisation's administrators see their organisation's only; `tenant` `-` for the installation's own checks; `alerts.kindUnknown`, `alerts.dateInvalid` |
| `GET /branding` · `PUT /branding/{prefix}` `{name, colour, accent, verified, logo}` · `DELETE /branding/{prefix}` · `GET /branding/{prefix}/logo` | admin | Brands of the item's page ([ADR 0011](adr/0011-item-page.md)) of the account's scope: `brands`, `prefixes`, `installationDefault` (`*`, server administrators outside support access), `maxLogoKB`, `verifiedOn`, `readOnly`; `logo` a base64 PNG, JPEG or WebP (a `data:` URI or bare), `""` removes it, absent keeps it; journal `branding-save`, `branding-remove`; `branding.*` codes; support access read only (403) |
| `POST /code/read` `{text}` | any | What a scanner or an RFID reader sent, as `{bracketed, source}`: `scan` read by `syntax.ENGINE.read_scan()` (scan data with a symbology identifier, or an element string with `^` or GS for FNC1), `epc` read by the resolver through the proxy (`read_epc()`: `<eh…>?linkType=linkset`, the linkset's anchor); 422 `code.unreadable` (the engine's reason), `code.engineUnavailable`, `code.epcInvalid`, `code.epcNoRecord`; 502 `code.epcUnavailable` |
| `GET /epc?key=&value=&qualifiers=&filter=0…7&prefixLength=6…12&domain=` | reader | The EPC of any key with a scheme (`epc.encode()`, ADR 0010 §8: SGTIN, SSCC, SGLN, GRAI, GIAI, GSRN, GSRNP, GDTI, SGCN, CPI, ITIP; the 96-bit scheme for numeric values without leading zeros, else the longer one; filter 1 by default for a GTIN or ITIP, 0 otherwise; 422 `epc.unsupported`, `epc.needsQualifier` (`qualifier`), `epc.needsSerial` (`serialAfter`), `epc.notEncodable`): `scheme`, `hex` (the tag's EPC bank, padded to a 16-bit word: an SGTIN-198 has 52 digits; ADR 0010 §9), `base64`, `tagUri`, `pureIdentity`, `compressedHex` (`epc.Epc.link_hex`, padded to a digit only)/`compressedBase64` on the label's domain, `prefixLength` and `prefixFrom` (`chosen`; `table`: GS1's GCP length table, ADR 0015, with `tableDate`; `prefixes`: `epc.prefix_length_of()` of the organisation's or the user's prefixes), in that order; 422 `epc.notGcp` (`date`: the table marks the range 0, no length chosen), `epc.prefixLength`, `epc.filterInvalid` |
| `POST /records/fix-serials` `{key, value}` or `{all: true}` | editor | Serial numbers registered with their batch or variant (rule 2 of §2.5.9) registered again as the serial number alone with the batch and variant as `informativeQualifiers` (`fix_serial_records()`, a key at a time: each new record checked with `POST /api/validate`, then written with `POST /new` before the old one is removed with the record-level delete, ADR 0023; a true duplicate of the serial number's own record removed; a key with a conflicting record left whole): `rules.fixed`, `rules.fixedSome`, `rules.fixedNone` with `fixed`, `conflicts`, `refused`; journal `fix-serials` and the records' `delete`/`create` |
| `POST /sso/start` `{email, language}` · `GET /portal/sso/callback` | — | Single sign-on ([ADR 0012](adr/0012-single-sign-on.md)): `{url}` of the provider (422 `sso.*`); the provider's answer, then a redirect to `/portal/#overview` or to `/portal/login?sso=<reason>` |
| `GET /sso` · `PUT /sso/{scope}` `{issuer, clientId, clientSecret, domains, enabled, passwordOff, emailVerifiedOptional}` · `DELETE /sso/{scope}` · `POST /sso/{scope}/test` · `POST /sso/{scope}/verify` `{domain}` | admin | Configurations of the scope (`scope` the tenant or `operator`; a server administrator every one, `every`, `organisations`); `callback`; `test` also for the organisation in support access, never the operator's for an organisation's administrator; `verify` looks up a domain's TXT record (`sso.domainProved`, 422 `sso.txtMissing`, `sso.domainTaken`, `sso.domainNotListed`); journal `sso-save`, `sso-remove`, `sso-domain`; support access read only |
| `POST /sso/{scope}/approve` `{domain}` | server admin | A domain approved without a DNS record ([ADR 0025](adr/0025-sso-domain-proof-and-subject.md)): `sso.domainApproved`, 422 `sso.domainUsed` (accounts of another organisation at the domain), `sso.domainTaken`; journal `sso-domain` |
| `GET /overview?days=7\|30\|90[&tenant=<id>\|operator]` | any | The overview of the scope ([ADR 0007](adr/0007-overview-indicators.md)): `period`, `whole`, `scoped`, `organisation`, `logDays`, `usage`, `quality`, `records` (with `lastCheckAt` and the scope's active `alerts`; `linksEnding`, `recordsEnding`, `linksEnded`, `recordsEnded` and `datesRequests`, the period's requests that missed a link because of its dates, ADR 0077 §7.2; `recordsOff` and `offRequests`, the records switched off and the period's requests that reached one, ADR 0078 §7.3), `operation` (server administrators outside support access only, the installation's whatever the filter; otherwise `null`), `governance` (administrators; otherwise `null`); `tenant`: a server administrator's view of one organisation or the operator (`scoped_view()`, ignored for anyone else; ADR 0013); 422 `overview.badPeriod`, `tenants.unknown`, 503 `requests.unavailable` |
| `POST /overview/export` `{format: xlsx\|csv, days, labels}` | any | The overview as a file (lists up to 100); journal `overview-export` |
| `GET /portal/healthz` | — | `{"portal": "ok", "resolver": "ok"\|"unavailable", "worker": "ok"\|"unavailable", "mail": "on"\|"off"}` |

The **tenant API** (`/portal/api/v1`, an API key instead of the session) is described in `portal/openapi.json`
and in the README (*Tenant API*): `GET /`, `GET /records`, `GET`/`PUT`/`DELETE /records/{key}/{value}`,
`GET /labels/{key}/{value}`, `GET /stats` (scope `stats:read`, ADR 0007), `GET /openapi.json`.

## 8. Portal data

The portal's database (`PORTAL_DB_NAME`, default `resolver_portal`), and the journal's (`<PORTAL_DB_NAME>_journal`:
`journal`, `journal_heads`, `journal_imported` and the marker `journal_moved`, where the portal's user may read and
insert only; ADR 0026 §2.5.2, ADR 0085 §5.5), both included in the daily MongoDB dump (every database).
Decisions and the reasons for them: [ADR 0001](adr/0001-portal-state-in-mongodb.md).

| Collection | `_id` and content | Indexes |
|---|---|---|
| `users` | user name; `hash` (empty while invited, or after a reset by link), `role`, `prefixes`, `tenant` (absent for the operator's users), `email` (optional), `disabled`, `mustChange`, `created`, `lastLogin`, `invited`, `language`, `languageChosen`, `notify`, `sso` (`iss`, `sub`, `at`: the provider's subject bound at the first single sign-on; [ADR 0025](adr/0025-sso-domain-proof-and-subject.md)), `uid` (random, given at creation), `sessionsEnded` (`at`, `keep`, `only`: when sessions were ended other than by signing out; ADR 0041 §2.4), `totp` (`secret` sealed for `totp:<user>:<uid>`, `since`, `step`: the last step accepted, `recovery`: HMAC-SHA256 digests of the recovery codes) and `totpPending` (`secret` sealed, `at`: a set-up not yet confirmed, 15 minutes; [ADR 0072](adr/0072-second-factor.md)), `mustChangeReason` (`breached`: the password is in the list of breached passwords; [ADR 0076](adr/0076-breached-passwords-and-api-key-addresses.md) §2.3), `deletion` (`requested`, `at`, `organisation`, `records`: a deletion the person confirmed, the account closed until `at`; [ADR 0086](adr/0086-account-and-organisation-deletion.md)) (the last eleven absent when empty) | — |
| `tenants` | `t-` + 12 hexadecimal digits; `name`, `prefixes`, `disabled`, `created`, `createdBy` ([ADR 0002](adr/0002-tenants.md)); `logDays` (ADR 0006 §8); `exportLimits` `{reader, editor, api}` (ADR 0012 §8); `strictSafety`, `strictSafetyUpdated`, `strictSafetyBy` (ADR 0022 §2.4; read by the resolver); `targetHosts`, `targetHostsUpdated`, `targetHostsBy` (ADR 0037 §2.2), `targetHostsScope` (`all`, `safety`; ADR 0074 §2.1); `secondFactorRequired`, `secondFactorRequiredUpdated`, `secondFactorRequiredBy` (ADR 0072 §2.4); `safetyChecks` (`daily`, `weekly`, `off`), `safetyChecksUpdated`, `safetyChecksBy` (ADR 0073 §3); `approvalRequired`, `approvalRequiredUpdated`, `approvalRequiredBy` (ADR 0073 §4); `reasonRequired`, `reasonRequiredUpdated`, `reasonRequiredBy` (ADR 0075 §2); `details`, `detailsUpdated`, `detailsBy` (ADR 0079; the published ones read by the resolver); `deletion` (`at`, `requested`, `by`, `records`: the organisation closed for its deletion with its last administrator's account; ADR 0086 §4.3); `timeZone`, `timeZoneUpdated`, `timeZoneBy` (its own IANA time zone; ADR 0087) | — |
| `record_meta` | record key (GTIN records by the 14 digits, other keys by `AI/value`, plus the qualifier path); `createdAt`, `createdBy`, `updatedAt`, `updatedBy`, `tenant` (absent for the operator) | — |
| `journal` | ObjectId (`jsonl-<line>` for migrated events); `at` (date), `user`, `action`, `category`, `tenant` (absent for the operator), `byOperator`, `anchor`, `qpath`, `doc`, `detail`, `reason` (the reason for change of a record change or an import, ADR 0075), `signatures` (its electronic signatures, the author's then the approver's, `{by, meaning, method, at}`, ADR 0075 §3), `ref` (`change-failed`: `{chain, seq}` of the attempt), `expiresAt`; the seal of [ADR 0026](adr/0026-journal-integrity.md): `chain`, `seq`, `prev`, `hash`, `mac`, `kid`, `sealed` (`upgrade` for events sealed at the upgrade). Record actions `create`, `update`, `delete` (with the record's content, written before the change), `import`, and `change-failed`; others `login`, `login-failed`, `login-refused`, `logout`, `sessions-end` (other sessions ended by the user, the count in `detail`, ADR 0066), `password-change`, `export`, `user-create`, `user-update`, `user-reset`, `user-remove`, `tenant-create`, `tenant-update`, `tenant-remove`, `support-open` (the reason in `detail`), `support-close`, `password-recovery`, `password-reset`, `invite-accepted`, `preferences`, `mail-failed` (never an e-mail address), `api-key-create`, `api-key-revoke`; changes made through the tenant API carry the user `api:<key id>`; a `login-failed` by `-` with `count` stands for that many failed sign-ins naming no account in the hour its `detail` gives (`failcount.py`, ADR 0031), a `login-failed` naming a user for one failure of an existing account | date; record + date; user + date; tenant + date; category; TTL on `expiresAt`; unique `(chain, seq)` for sealed events |
| `journal_heads` | the chain (`<tenant id or operator>/<category>`); `seq`, `hash`, `at` of its newest event, kept outside the retention ([ADR 0026](adr/0026-journal-integrity.md) §2.2) | — |
| `journal_imported` | `<import token>:<n>`; `import`, `into` (the organisation it went into, absent for the operator), `origin` (the source installation), `importedAt`, `chain` (`imported:<origin>/<the archive's trail>/<category>`), `at` (the event's date), `expiresAt` (this installation's retention of its category), `event` (the archive's event as it was sealed). Read only, in the journal's database ([ADR 0085](adr/0085-data-export-and-import.md) §5.5) | into + import + date; into + import + chain + `event.seq`; TTL on `expiresAt` |
| `login_failures` | `key` (`user-addr:<name>|<address>` for the delay, `addr:<address>` for the address's limit, `user:<name>` for the owner's notice only, `password-user:<name>` for the password change; recovery requests `forgot-user:<entry>` and `forgot-addr:<address>`; invalid links `link-addr:<address>`; user names already taken that an organisation's administrator tried `name-taken:<administrator>`, ADR 0036), `at` | key + date; TTL 15 minutes on `at` |
| `linkcheck_cache` | address; `result`, `expiresAt` | TTL on `expiresAt` |
| `linkcheck_budget` | `<tenant or ->\|<day>`; `tenant`, `day`, `n` (addresses asked for that day), `expiresAt` (ADR 0060) | TTL on `expiresAt` |
| `jobs` | token; `type` (`import`, `linkcheck`, `mail`, `export`, `data-import`, `organisation-delete`), `user`, `state`, `created`, `queuedAt`, `startedAt`, `finishedAt`, `heartbeat`, `worker`, `attempts`, `done`, `total`, `expiresAt`, `error`, `notBefore`; imports `plan`, `keyRecords`, `results`, `tenant`, `accountCreated` and `accountUid` (the account that prepared it, ADR 0041), `session` and `appliedAt` (the session that applied it and when, ADR 0041 §2.4); link checks `scope`, `urls` (`[{url, records}]`), `problems`, `records` (`[{record, problems}]`); messages `to`, `subject`, `text` and `html` (removed once sent or failed), `template`, `tries`, `lastError`, `sent` or `skipped`, `final` (an account's last message, sent although the account is deleted: ADR 0086 §6.1); exports `kind` (`organisation`), `scope` (a tenant id or `operator`), `support`, and once finished `size`, `sha256`, `counts`, `fileUntil` (the archive's day), with `expiresAt` 30 days on (ADR 0085); imports of an organisation's archive (type `data-import`) `phase` (`preview`, `apply`), `upload`, `target`, `name`, a preview's `preview` and `differs` (`[[record, revision]]`) and `applied`, an import's `previewToken`, `differs`, `replace`, `reason`, `signatures`, `accountUid`, `session`, `appliedAt`, `createdTenant`, `results` (ADR 0085 §5); an organisation's deletion (type `organisation-delete`) `tenant`, and once finished `deleted`, `kept` or `skipped`, `cancelled` (ADR 0086 §5.3) | state + creation; TTL on `expiresAt` |
| `export_files` | `<token>:<n>`; `export` (the job's token, or an upload's id `import-…`), `n`, `data` (at most 4 MB of the archive; an upload's part at most 512 kB), `user` and `upload` (an archive sent for an import, for the administrator who sent it), `expiresAt` (24 hours: `datatransfer.FILE_SECONDS`) | export + n; TTL on `expiresAt` |
| `api_keys` | 12 hexadecimal digits (the key's id); `hash` (SHA-256 of the secret), `name`, `tenant` (absent for the operator), `scopes`, `prefixes`, `created`, `createdBy`, `expiresAt`, `lastUsed`, `revoked`, `revokedBy`, `expiryNotice` ([ADR 0005](adr/0005-tenant-api.md)), `addresses` (networks in CIDR notation, absent: any address), `addressesUpdated`, `addressesBy` ([ADR 0076](adr/0076-breached-passwords-and-api-key-addresses.md) §3) | tenant + creation; expiry |
| `api_rate` | `<key id>:<minute>`; `n`, `at` | TTL 2 minutes on `at` |
| `sessions` | SHA-256 of the session id in the cookie; `user`, `via` (`password`, `sso`), `created`, `seen` (last renewal), `expiresAt` ([ADR 0034](adr/0034-session-records.md)); `browser`, `system` (names read from the User-Agent at sign-in, [ADR 0066](adr/0066-list-of-sessions.md)) | user; TTL on `expiresAt` |
| `tokens` | SHA-256 of a single-use link's token; `purpose` (`invite`, `reset`, `delete`: a deletion's confirmation, 24 hours, ADR 0086), `user`, `created`, `expiresAt`, `data` (what a deletion's link confirms: `organisation`, `records`) ([ADR 0004](adr/0004-e-mail.md)) | user + purpose; TTL on `expiresAt` |
| `workers` | worker name (`host:pid:mode`); `seen`, `mode`, `job` | TTL 10 minutes on `seen` |
| `request_daily` | `<day>\|<AI>\|<value>` (a key's day) or `<day>\|*` (the installation's day); `day`, `ai`, `v`, `cp`, `total`, `automated`, `outcome`, `device`, `form` (counts by name), `language`, `linkType` (`[[name, count]]`, 20 at most), `ms` (sum), `msMax`, on the installation's day also `keys`, `p50`, `p95`, `p99`; `run`, `expiresAt` ([ADR 0006](adr/0006-resolver-request-log.md)) | day; company part + day; TTL on `expiresAt` |
| `domains` | the domain (lower case, Punycode), or `"<name> <tenant or ->"` for a claim not yet verified ([ADR 0035](adr/0035-domain-claims-and-lapsed-proofs.md)); `name`, `tenant`, `mode`, `stem`, `defaultFor`, `token`, `verified`, `verifiedAt`, `seenAt`, `lapsedAt`, `expiresAt` (claims), `check`, `created`, `createdBy` | `name`; TTL on `expiresAt` (read by the resolver too: verified domains only) |
| `domain_hosts` | the domain; `state` (`served`, `failed`), `checkedAt`, `attempts`, `nextAttemptAt`, `error` (`nginx`, `certificate`), `certificateUntil` — written by `scripts/custom-domains.sh` as root, read by the portal (ADR 0009 §7) | — |
| `branding` | the prefix or `*`; `name`, `colour`, `accent`, `verified`, `logo` (`type`, `data`, `etag`, `width`, `height`), `updated`, `updatedBy` | — (read by the resolver too) |
| `sso` | `operator` or the tenant; `issuer`, `clientId`, `clientSecret`, `domains`, `enabled`, `passwordOff`, `emailVerifiedOptional`, `token`, `proofs` (`domain`, `how` — `dns`, `admin`, `upgrade` —, `at`, `by`, `seenAt` and `lapsedAt` for DNS proofs, ADR 0035), `updated`, `updatedBy`, `lastLogin`, `lastError` | — |
| `alerts` | `resolver`, `settings`, `backup`, `certificate`, `logspace`, `gcptable`, `journal`, `secrets`, `hostname`, `404:*`, `404:<tenant id>`, `safety:*`, `safety:<tenant id>` (ADR 0073), `recallwalk:*`, `recallwalk:<tenant id>` (ADR 0074 §3); `state` (`ok`, `alert`, `unknown`), `since`, `checkedAt`, `failures`, `detail`, `notifiedAt`, `resolvedAt`, `tenant` | — (a handful of documents) |
| `forwarding_rules` | the prefix; `target`, `mode` (`path`, `fixed`), `enabled`, `note`, `created`, `createdBy`, `updated`, `updatedBy` | — (read by the resolver too; the setting `forwarding.fallback` is in `settings`) |
| `privacy_notice` | the version number; `text`, `note`, `at`, `by` | — (never updated or deleted) |
| `gcp_table` | `current`: GS1's GCP length table in use — `date`, `count`, `lengths` (entries per length), `sha256`, `uploadedBy`, `uploadedAt`, `data` (gzip of `prefix length` lines) ([ADR 0015](adr/0015-gcp-length-table.md)) | — |
| `alert_history` | `<check>@<time>`; `check`, `kind` (`resolver`, `backup`, `certificate`, `404`, `safety`), `tenant`, `raisedAt`, `endedAt`, `endedAs`, `detail`, `expiresAt` ([ADR 0013](adr/0013-administration-and-navigation.md)) | `raisedAt`; `tenant` + `raisedAt`; TTL on `expiresAt` (400 days) |
| `safety_checks` | `*` (the operator's codes) or a tenant id; `firstSeen`, `lastRun`, `count` (addresses checked), `failedOnce` (the addresses that failed at the last run), `failing` (`url`, `problem`, `params`, `records`: those that failed twice in a row), `waitingBudget` ([ADR 0073](adr/0073-safety-critical-links.md) §3) | — |
| `pending_changes` | 24 hexadecimal digits; `tenant`, `anchor`, `pairs`, `qpath`, `record`, `kind` (`save`, `delete`), `doc`, `keyDoc`, `revision`, `author`, `via` (`editor`, `import`, `api:<key id>`), `changes`, `created`, `expiresAt` (7 days), `state` (`pending`, `approving`, `approved`, `rejected`, `withdrawn`, `expired`, `conflict`), `closedAt`, `closedBy`, `reason` (a rejection's), `changeReason` (the author's reason for change, ADR 0075), `signature` (the author's electronic signature, ADR 0075 §3), `purgeAt` ([ADR 0073](adr/0073-safety-critical-links.md) §4) | anchor + qpath + state; tenant + state + created; TTL on `purgeAt` (a day after the expiry while pending, 30 days after it was closed) |
| `api_requests` | ObjectId; `t`, `key` (absent without a valid key), `tenant` (absent for the operator), `m`, `op` (the route's template), `s`, `ms`, `expiresAt`; the calls without a valid key counted per minute (ADR 0031): `b` (`<minute>|<method>|<operation>|<status>`), `n` (calls), `ms` (their total), `t` the minute | date; tenant + date; unique `b` where present; TTL on `expiresAt` |
| `anonymous_failures` | `<kind>|<hour>`; `kind` (`sign-in`, `sso`), `hour`, `n`, `addrs` (the first 10), `journaled`, `expiresAt` (`failcount.py`, ADR 0031) | journaled + hour; TTL on `expiresAt` |
| `settings` | `organisation.details` (the operator's details, ADR 0079; read by the resolver when published), `lastFullCheck` (the operator's) and `lastFullCheck:<tenant>`, `journalRetention`, `journalCheckpoint` (the day of the last daily verification, ADR 0026), `migration`, `requestStats.finalUntil` (the last finished day counted), `requestLog.days` (the installation's retention, ADR 0006 §8), `domains.hostRun` (the last run of the host's domains task, ADR 0009 §7), `exports.maximum`, `exports.operator` and
`exports.seeded` (ADR 0012 §8), `forwarding.fallback` (ADR 0018), `resolution.strict` (ADR 0022 §2.4; read by the resolver), `second-factor-required` (`{enabled, updated, updatedBy}` for the operator's own editors, ADR 0072), `safety.checks` (`{frequency, updated, updatedBy}` for the operator's codes, ADR 0073), `safety.approval` (`{enabled, updated, updatedBy}` for the operator's codes, ADR 0073 §4), `safety.reason` (`{enabled, updated, updatedBy}` for the operator's codes, ADR 0075 §2), `safety.signature` (the same, ADR 0075 §3), `targets.hosts` (ADR 0037 §2.2; `scope`, ADR 0074 §2.1), `targets.safetyRequired` (`{enabled, updated, updatedBy}`, ADR 0074 §2.2), `appearance` (ADR 0019; read by the resolver too), and
the `lock:<name>` documents | — |

The resolver's own log is another database, **`resolver_log`**, which the portal's user may read and prune only: its
collection `requests` holds one event per resolution request (fields in [ADR 0006](adr/0006-resolver-request-log.md),
sections 3.1 and 8.3; indexes on time, company part + time, key + time, TTL on `expiresAt`), except automated clients'
requests and those without a key, which `request_counts` counts per quarter of an hour and per group of the daily
aggregates (`b`, the group's fields, `n`, `ms`, `msMax`, `expiresAt`; indexes on `b`, company part + `b`, TTL on
`expiresAt`; ADR 0006 §11). The daily backup keeps both.
A tenant's `logDays` (absent: the installation's) is how long its events are kept.

Journal retention: an event is kept for `PORTAL_JOURNAL_SESSION_DAYS` (180), `PORTAL_JOURNAL_RECORD_DAYS` (0)
or `PORTAL_JOURNAL_ADMIN_DAYS` (0) days from the end of the day it was made; 0 keeps it for ever.

The `resolver-portal-config` volume (`/app/config`, in the daily backup) keeps `secret.key`, the session key
used when `PORTAL_SECRET_KEY` is not set (shared by every portal process and replica on the same Docker host,
which mount the same volume), `data.key`, the data key used when `PORTAL_DATA_KEY` is not set (ADR 0044), and the
files of earlier versions renamed `*.migrated`.

## 9. Changes to the resolver (`web_server/`)

- `web_logic.py`: `normalise_linktype()` (every accepted form of a link type), `_parse_qualifier_path()`
  and `_entry_applies()` (walk-up: an entry applies when all its qualifiers are in the request, templates
  such as `{0}` matching any value; the most specific applicable entry answers first — a serial number or
  TPX (`_UNIT_QUALIFIERS`) before any batch or variant, then more qualifiers before fewer; informative
  qualifiers are never read), `answering_match()` (`exact` when the answering entry names every qualifier of the
  request or its serial number, otherwise `walk-up`; ADR 0022 §2.2), `_qualifier_path_from()` (values percent-encoded), `_substituted()` (a template's
  value put into a copy of the stored linkset or document string by string, percent-encoded inside an `href`, as it
  is elsewhere; used for qualifier templates and the `{0}`/`{1}` of serialised keys, never on JSON text), `_find_linktype_key()`,
  `_public_link()` (only public fields; `fwqs`, `validFrom` and `validUntil` dropped: `_UNPUBLISHED`),
  `format_linkset_for_external_use()` (RFC 9264 or JSON-LD); 404 when the link type is missing.
  Validity dates ([ADR 0077](adr/0077-link-validity-dates.md) §3): `read_document()` takes one instant per request
  (`now_instant()`, UTC in the stored form `YYYY-MM-DDTHH:MM:SSZ`, so that the texts compare in the order of time) and
  passes every linkset item of every applicable entry through `current_item()` before `with_default_multi()`: a link
  for which `link_state()` is `ended` (now ≥ `validUntil`) or `scheduled` (now < `validFrom`) is left out; a stored
  `gs1:defaultLink` whose target is no longer among the current links of the key's default link type becomes the first
  current one (target and title), or goes when none is; the link types whose every link was set aside are kept in the
  entry's `_aside`. The redirect loop keeps in `dates` the worse (`_worse()`: `ended` before `scheduled`) of the
  `_aside` of each level that answered 404 for the type asked (the default link type without `linkType`), and returns it
  as `_dates` with the answer, the 404 or the strict mode's withheld 404; a linkset whose levels hold no current link
  (`has_links()`) is 404 `noLink`. `web_namespace` passes `_dates` to `request_log.note(dates=…)` and, for a 404 with
  `ended`, `render_error(..., ended=True)` shows `error.404ended.title`/`.text` (no date).
  Records switched off and recalls ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §3, §5): an entry with
  `switchedOff` passes each item, after `current_item()`, through `switched_off_item()`, which keeps the five
  safety-critical types (`resolution.safety_term()`, any case) and `gs1:defaultLink`/`defaultLinkMulti` only when the
  default link type is one of them, and sets the others aside as `off` (`OFF`; `_worse()` ranks `off` before `ended`
  before `scheduled`, `_ASIDE_RANK`). `recall_since()` gives an entry's recall in effect (`recall.since` reached); the
  most specific applicable entry with one is the recall that covers the request: a plain scan or a `linkType` of
  `gs1:recallStatus` (any case) is answered by that entry's `gs1:recallStatus` links through `_handle_link_type()`
  before the strict mode and the walk-up, with `_recall` (`product` or `batch`); when they hold no current link the
  request goes on as without the recall. A linkset answer carries `_recall` (`{kind, anchor}`) and `_off` (the most
  specific level switched off). `web_namespace` passes `_recall` (a text) to `request_log.note(recall=…)`, the
  linkset's to `landing.render_page(recall=…, switched_off=…)` — `_recall_html()` draws the banner
  (`recall.product.title` or `recall.batch.title`, `recall.text`) with the notice's button, `web_pages.off_notice_html()`
  the notice `notice.off.*` —, and for a 404 with `off` lists the links kept (as for a missing link type) under
  `error.404off.*` (`render_error(..., off=True)`).
  Choosing a link (item 1.5): `_handle_link_type()` follows section 2.6.3 — without `linkType` only
  `gs1:defaultLink` and `gs1:defaultLinkMulti` compete, and a variant wins only when the request decides it;
  `choose_links()` (media type, then `_language_match()` with `language_ranges()` — q-values, RFC 4647
  lookup — then context) replaces the official `_match_*()` helpers; `with_default_multi()` publishes and
  uses several links of the key's default type as `gs1:defaultLinkMulti`; a 300 carries the anchor of its
  level. `format_linkset_for_external_use()` writes every link type key through `public_linktype_key()`, so
  clients see the `gs1:` namespace of section 2.14 (`GS1_VOC`, `https://ref.gs1.org/voc/`) while documents
  keep `https://gs1.org/voc/` keys, which `_find_linktype_key()` and the data entry code use. `_test_gs1_digital_link_syntax()` checks `https://id.gs1.org` + the encoded path with the engine's Digital Link
  parser (`data_str` for a URI, `ai_data_str` and `get_dl_uri()` for an element string): in the resolver's own
  process through `gs1_syntax.check()` — the engine's C library and Python binding, built into the image at the
  compose file's release (ADR 0003), one engine context per thread, the last 20,000 answers kept — and, only when
  that library cannot be loaded (a warning, once per process), through a toolkit process (`check`, below), as the
  official code did, with a new Node.js process, for every request. A Node.js process costs tens of milliseconds of CPU; a
  check in the process a few microseconds: a two-replica staging installation saturated at about 26 resolutions a
  second, its resolver containers at 100 % CPU. Every request to the GS1 Digital Link Toolkit goes through
  `_ask_toolkit(op, arg)` ([ADR 0047](adr/0047-toolkit-processes.md)): at most `TOOLKIT_PROCESSES` (2) Node.js
  processes in each server process (a `BoundedSemaphore`), each a `_ToolkitProcess` running
  `gs1-digitallink-toolkit/toolkit-server.js` (`TOOLKIT_SERVER`), started when first needed and kept in
  `_toolkit_idle` between requests (§2.7; the three limits read from `RESOLVER_TOOLKIT_PROCESSES`,
  `RESOLVER_TOOLKIT_WAIT_MS` and `RESOLVER_TOOLKIT_TIMEOUT_MS` by `_toolkit_setting()` when the process starts, a
  value outside `TOOLKIT_SETTINGS`'s range kept at the default and listed in `TOOLKIT_INVALID`, which `create_app()`
  warns about, §2.8): one request at a time, `{"op": "uncompress" | "compress" | "check",
  "arg"}` as a line of JSON on its input, `{"ok", "result" | "error"}` as a line on its output, read with `select`
  until the deadline; replaced after `TOOLKIT_REQUESTS` (10,000) answers or once ended; a turn waited for up to
  `TOOLKIT_WAIT` (1 s), a process that gives no answer within `TOOLKIT_TIMEOUT` (3 s), ends, or answers something
  that is not a JSON object killed; any of these raises `ToolkitBusy`, which `_test_gs1_digital_link_syntax()`,
  `_validate_and_fetch_document()` and `read_document()` let through and the routes answer with
  `web_namespace._unavailable()` (503, `Retry-After: 1`, the page's *error.other* texts or JSON).
  `uncompress_gs1_digital_link()` refuses a segment that is not 4 to 1,024 URI-safe base64 characters
  (`COMPRESSED_DL`) without a process, and `_uncompressed()` keeps the toolkit's answer for the last 4,096 segments
  (`functools.lru_cache`; `ToolkitBusy` is not kept); the toolkit's error output goes to the log, not to the client.
- The records' database not read (finding F-031, [ADR 0051](adr/0051-records-unavailable.md)): every read of a
  resolution goes through `web_logic._read()`, which raises `RecordsUnavailable` when `web_db.read_document()` answers
  5xx (a `PyMongoError`, logged there); `_validate_and_fetch_document()` answers it 503 with `RECORDS_UNAVAILABLE`, so a
  serialised key's search for a stored prefix stops too. `web_namespace._process_response()` adds `Retry-After`
  (`records_retry_after()`, the time budget below in whole seconds) and answers the page's *error.other* texts or
  JSON; only a 404 with the outcome
  `unknown` goes to the resolver of last resort, so a 503 never does; the request log counts `error`. `/_click`
  answers `_records_unavailable()` when `_page_linkset()` raises it.
- Repeated slashes read as one (finding F-034, [ADR 0071](adr/0071-adversarial-verification.md) §6):
  `CollapsedSlashes` in `__init__.py` collapses them in `PATH_INFO` and in the path of `RAW_URI`/`REQUEST_URI`
  (the query and percent-encoded slashes kept) before `domains.Middleware` and the routes see the path, and
  `app.url_map.merge_slashes` is off: Werkzeug answered `//01/<GTIN>` with a 308 built from the request's scheme
  and `Host`, which behind the proxy is the upstream's name (`http://resolver-web/api/…`).
- One time budget for a request's database reads (finding F-032, [ADR 0052](adr/0052-database-time-budget.md)):
  `db_budget.Budget` wraps the whole application, outside `CollapsedSlashes` and `domains.Middleware`, and runs each request inside
  `pymongo.timeout(db_budget.seconds())`: `RESOLVER_DB_TIMEOUT_MS` in milliseconds (500 to 60,000; 5,000 when unset or
  invalid, with a warning at start). The caches' loads (domains, forwarding, strict mode, retention, brands,
  appearance) and `web_db.read_document()` share it; once it is spent a read without a server fails at once, the
  caches keep their last values and the resolver answers 503. Background threads (the request log's writer) are
  outside it.
- The age of the portal's settings (finding F-033, [ADR 0053](adr/0053-settings-age.md)): each of the six caches
  (`domains.DomainMap`, `forwarding.Forwarding`, `resolution.StrictMode`, `landing.BrandMap`, `web_pages.Appearance`,
  `request_log.Retention`) has an `age` (`settings_age.Age`: `read()` after a good read, `failed()` after a failed one,
  `stale()`) and a public `refresh()`. `stale()` is true while its reads have failed since the last good one and for
  longer than `RESOLVER_SETTINGS_MAX_AGE_S` (60 to 86,400 seconds; 900 when unset or invalid, with a warning at start);
  it logs one error line when it becomes true, `read()` one information line when it ends. Once stale,
  `Forwarding.rule_for()` and `fallback()` answer `None`, `BrandMap` holds no brand and `Appearance.current()` is `{}`;
  the domains, the strict mode and the retention keep their values. `web_namespace.SETTINGS_CACHES` lists the six;
  `GET /heartbeat` answers `settings_age.state()` in `settings` (`current` or `stale`), which refreshes each first. The
  portal's `monitor.check_settings()` reads it through the proxy (`heartbeat_url()`) for the check `settings`.
- `web_namespace.py`: `_request_segments()` and `_resolve_path()` (the path from the raw request URI,
  `RAW_URI`, each segment decoded on its own, so `%2F` stays in its value), `_extract_query_strings()` (the
  raw query string), `_wants_html()` (browser, API client, or no `Accept` header: HTML),
  `_resolver_description()` (description file from `FQDN`, `RESOLVER_*` and `RESOLVER_TERMS_URL`, without
  `_id`), `_bad_request()`, `_append_query()` (query string joined with `&`), the 300 as a linkset or a page,
  `_latin1()` (safe `Location` headers), trailing slash accepted.
- `web_namespace.py`, item 1.6: `_handle_request()` sends a segment matching
  `epc_binary.COMPRESSED_EPC` (RE3) to `_resolve_compressed_epc()`: decode, check the data attributes with
  the path through `_test_gs1_digital_link_syntax()` (`_SAFE_GS1_PATTERN` admits `?`, `=`, `&` for this),
  then `_process_response()` with the decoded attributes followed by the request's query string; an
  `EpcDecodeError` answers 400 with its reason. Other single segments still go to the official toolkit
  (legacy compression of Digital Link 1.1).
- `epc_binary.py` (new, item 1.6), from EPCB 1.0.0, TDS 2.3 and TDT 2.2:
  - `compression_bits()` (`eh`: 4 bits per character; `ex`: 6 bits, RFC 4648 section 5 alphabet);
    `decode_binary()` picks the scheme by the 8-bit header (`prefixMatch` of the BINARY level; the `++`
    headers of `PLUS_PLUS` map to their `+` scheme); `decompress()` does both. The result, `DecodedEpc`, gives
    `path()` (primary key and its `gs1DigitalLinkKeyQualifiers` in order, values percent-encoded),
    `query()` (every other AI) and `uri(stem)`, plus the scheme, filter value, toggle bit and hostname.
  - Schemes before TDS 2.0, `_decode_tdt_scheme()`: the BINARY option whose `pattern` matches; each field
    as an integer or, with `compaction`, characters (`_decode_characters()`); padding from the output
    level or else the tag-encoding level (TDT figure 3-6); EXTRACT rules of BINARY and FORMAT rules of
    GS1_DIGITAL_LINK (`_call_rule()`: SUBSTR, CONCAT, GS1CHECKSUM, URL/URN encodings); the level's
    `grammar` filled in and read back as AI/value pairs. Nothing scheme-specific is in the code.
  - `+` and `++` schemes, `_decode_plus_scheme()`: toggle, filter and DSGTIN+ date from the artefact; the
    values of `encodedAI` with `_ai_value()` (Table F row → `_component()`, one branch per method of TDS
    14.5); `_hostname()` for `++` (URN Code 40 or 7-bit with the optimisation tables `_HOST_TABLE_A` and
    `_HOST_TABLES_B`, transcribed from TDS Tables 14-11 to 14-15); `_aidc_data()` for what follows (TDS
    15.3: Table K for the AI length, stop on fewer than 8 bits or a zero header with fewer than 72 bits).
  - A BINARY field of `length` 0 (the reference of a 12-digit company prefix in SGLN, GRAI, GDTI, SGCN) decodes to the
    empty string, not "0" (item 9.10; the earlier code gave a key one digit too long).
  - Strictness: bits after the data must be zero, values must be plausible (dates, digits, character sets,
    lengths), an AI may appear once. Final AI-level checks (associations, formats) are left to the GS1
    Barcode Syntax Engine in the web server.
  - `tdt/` holds GS1's files as published (2024-11-18 drafts for TDT 2.2), with `+` in the names as in
    the manifest; to update, replace the files and run `dev-tests/resolver/test_epc_binary.py`.
    `TDT_DIR` points elsewhere if needed.
- `domains.py` (new, [ADR 0009](adr/0009-tenant-domains.md)): `Middleware` wraps `app.wsgi_app` in `create_app()`;
  `request_host()` reads `X-Forwarded-Host` (else `Host`), lower case, without port; `DomainMap.lookup()` reads the
  verified `direct` domains and the tenants' prefixes from `PORTAL_DB_NAME` (`resolver_portal`) through
  `mongo.cx` at most every `CACHE_SECONDS` (60), keeping the last list when the read fails; for a domain, the
  stem is removed from `PATH_INFO` and `RAW_URI`/`REQUEST_URI` (after the `/api` mount) and the entry (`host`,
  `stem`, `prefixes` or the `excluded` prefixes of the operator's domains) put in `environ[ENV_KEY]`.
  `allows(environ, ai, value)` compares `request_log.company_part()`; `_process_response()` answers a refused key as
  `read_document()` answers an unknown one (404, outcome `unknown`) and does not list its link types on the HTML
  page; `public_name(environ)` is the name the request was made on (the domain and its stem; else the host in
  `X-Forwarded-Host` when it is one of `known_names()` — `FQDN` and the valid names of `FQDN_ALIASES`, read at each
  call, lower case, without port or final dot ([ADR 0039](adr/0039-known-public-names.md), finding F-022); else
  None), used by `web_logic.public_root()` for the linkset's anchors, its JSON-LD `@id` and
  the `Link` header, the `Resolution-Anchor` header, and by `_resolver_description()` for `resolverRoot`, `FQDN`
  when None (ADR 0009 §8).
- `landing.py` (new, [ADR 0011](adr/0011-item-page.md)): `BRANDS` (`BrandMap`, the portal's `branding` read like the
  domains, at most every 60 s, the last kept on failure; `for_part()` the longest prefix of the company part, else
  `*`; with them the organisations' details, ADR 0079: `owner_for()` the published details of the organisation whose
  longest prefix starts the company part, none for an organisation that did not publish, the operator's
  `organisation.details` for a key no organisation holds, none once stale); `owner_html()` (the block *About the brand
  owner* at the end of the page: the legal name, the address in lines with the country named from `COUNTRY_NAMES`,
  `country_names.json`, the website, `mailto:` and `tel:` links, the GLN and the registration number);
  `structured_data()` ([ADR 0080](adr/0080-structured-data-web-vocabulary.md): for a key AI 01 only, the product in the
  GS1 Web Vocabulary — `@context` written in it (`gs1`, `xsd`), `@id` the request's Digital Link URI on
  `web_logic.public_root()`, `gs1:gtin` in 14 digits, `gs1:hasBatchLotNumber` / `gs1:hasSerialNumber` from the request's
  AI 10 / 21, `gs1:productName` the description the page takes as its title, `gs1:brand` the prefix's brand, never
  `*`, `gs1:brandOwner` from `_organization()` of the details `owner_for()` gave: `gs1:organizationName`,
  `gs1:partyGLN`, `gs1:additionalOrganizationID`, `gs1:address`, `gs1:contactPoint`, `gs1:homepage`; empty fields and
  objects left out, no language tags), written by `render_page()` as a second JSON-LD block after the linkset's, `<` as
  `\u003c`; `page_levels()` (each level's links in the page's order, `defaultLink` left out); `render_page()` replaces
  `web_pages.render_linkset()` for browsers (brand, `ICONS` per link type, `group_links()` — each link type once, in
  the visitor's best language by `_preferences()` and `_rank()`, the language marked when not the page's, the type's
  other translations under *Other languages* (item 9.1) —, the brand's logo as favicon (`web_pages._page(icon=…)`),
  levels, `verified_url()` from `RESOLVER_VERIFIED_BY_GS1_URL` for 01 and 414 unless the brand switched it off, the
  stem of an organisation's domain in front of its own addresses); `click()` (`/_click`: `a` the record path, `l` the
  level, `i` the position, `t` the type, all checked against `page_levels()` of the record read again, `domains.allows()`
  too; `request_log.note(form="landing", outcome="click")`; 302, `no-store`); `logo()` (`/_brand/<prefix>`, a day's
  cache, `nosniff`). `web_namespace` notes `form="landing", outcome="page"` for `?linkType=linkset&view=page` in a
  browser; `request_log.outcome()` keeps those outcomes for answers below 400 and `event()` turns an automated
  client's back into `linkset` and `redirect`.
- The browser's rules ([ADR 0038](adr/0038-browser-hardening.md) §2.2–2.3): `web_pages._page()` passes the page through
  `_with_nonce()`, which draws a nonce (`secrets.token_urlsafe(18)`) into `g.csp_page` with the page's `fonts` flag and
  writes it into every `<style>` and `<script>` start tag the templates wrote (values are escaped, so none comes from
  data; the JSON-LD `<script type=…>` is left alone); `content_security_policy()` gives `PAGE_POLICY` with that nonce
  (`style-src` and `font-src` name Google Fonts only when the page loads fonts: never the item's page),
  `SWAGGER_POLICY` for the library's documentation page (`api.doc`) and `OTHER_POLICY` (`default-src 'none'`) for any
  other answer. `add_headers()` in `__init__.py` sets it with `X-Content-Type-Options: nosniff` and `Referrer-Policy:
  strict-origin-when-cross-origin` (`setdefault`, after the CORS headers).
- `request_log.py` (new, [ADR 0006](adr/0006-resolver-request-log.md)): `note()` (called by the routes; marks the
  request as one to log), `start()` and `record()` (the application's `before_request` / `after_request` hooks, set in
  `create_app()`), `event()` (the stored document: `qualifiers()` keeps only the AI of 21 and 235, `attribute_ais()`
  only the AIs of the query string, `masked_level()`, `ns` from the noted `unserved` for a redirect or choice
  (`UNSERVED`, ADR 0028 §6), `dt` from the noted `dates` (`DATES`: `off`, ADR 0078 §3.4, `ended`, `scheduled`, ADR 0077
  §8), `rc` from the noted `recall` for a redirect or choice (`RECALLS`, ADR 0078 §5.6), `device_class()` — automated first, then native app stacks,
  tablet, mobile, desktop —, `browser_family()` — apps and in-app browsers, then Edge, Opera, Samsung Internet,
  Firefox, Chrome, Safari, an iOS web view as an app, else `other` —, `language()`, `host_of()`, `company_part()`,
  the location from `geoip.py`, the expiry from `RETENTION`), `outcome()`, `Retention` (the setting
  `requestLog.days` and each tenant's prefixes and `logDays` from the portal's database, every 60 seconds, the last
  values kept when it cannot be read; `days_for(cp)`: the longest prefix decides, never more than the global), and
  `Writer`: a bounded
  queue per process (started at the first event and again after a fork), a daemon thread writing batches of up to 500
  with one retry, events lost counted (`lost_total`) and reported at most once a minute, `flush()` (tests, and at
  exit). `counted_only(doc)` (an automated client's request, or one without a key: `event()` keeps `ai`, `v` and `cp`
  only when the first segment is in `KEY_AIS`, the dictionary's primary keys, ADR 0006 §12) and `count_of(doc)` (its quarter
  of an hour `b`, `COUNT_FIELDS` and the `_id`, a SHA-1 of both): `_write()` inserts the batch's other events and
  adds these with one upsert per count (`$inc` `n` and `ms`, `$max` `msMax`, `$setOnInsert` the fields; the indexes of
  `request_counts` made at its first write; ADR 0006 §11). `create_app()` gives the writer `mongo.cx["resolver_log"]["requests"]` and `RETENTION` the portal's database
  unless a test set others.
- `forwarding.py` (new, [ADR 0018](adr/0018-forwarding.md)): `Forwarding` reads the enabled rules of
  `forwarding_rules` (longest prefix first) and the setting `forwarding.fallback` from the portal's database at most
  every `CACHE_SECONDS` (30), keeping the last ones when it cannot; `rule_for(ai, value)` (by `request_log.company_part()`)
  and `fallback()`; `join(base, path, query)`. `web_namespace._process_response()` applies a rule before reading the
  record (the key in the domain's scope, the path's syntax valid) and the fallback after a 404 whose outcome is
  `unknown`, both through `_forward()` (307, the outcome `forwarded` or `fallback` noted for the request log).
- `resolution.py` (new, [ADR 0022](adr/0022-answering-level.md) §2.4): `StrictMode` reads the tenants' prefixes with
  `strictSafety` and the setting `resolution.strict` from the portal's database at most every `CACHE_SECONDS` (60),
  keeping the last ones when it cannot; `on_for(ai, value)` (the longest prefix's organisation, else the operator's
  scope), `safety_term(linktype)` (the safety-critical term a bare link type names, in any case, or `None`: finding
  F-039), `applies(linktype, path_qualifiers)` (one of `SAFETY_CRITICAL`, in any case, with a batch or serial:
  `STRICT_QUALIFIERS` 10, 21, 235) and `may_answer(path_qualifiers, doc_qualifiers)` (the record names the request's batch or serial).
  `web_namespace._process_response()` passes `strict` to `web_logic.read_document()`, which returns a 404 with
  `_outcome` and `_match` `withheld` and `_anchor` the level holding the link when a record that may not answer would
  have; the answer carries `Resolution-Match: withheld` (JSON, HTML and HEAD), the request log the outcome `withheld`,
  and a browser `web_pages.render_error(walked=…)`: its own title and text (`error.404withheld.*`) naming the level
  asked, the notice of §2.3 and the links available.
- `web_pages.py` ([ADR 0019](adr/0019-appearance.md)): `Appearance` reads the setting `appearance` from the portal's
  database at most every `CACHE_SECONDS` (30), keeping the last one when it cannot (`APPEARANCE`, given the database by
  `create_app()` unless a test set another); `appearance()` gives `_page()` the title (else `PRODUCT_NAME`, also for a former default of `FORMER_TITLES`, as in
  the portal's `appearance.title_of()`; `RESOLVER_PRODUCT_NAME`, default *GS1 Digital Link Resolver Suite CE*, ADR 0024), the logo as
  a `data:` URI (else `LOGO_DATA_URI`) and the style `:root{--blue;--orange;--action}` of the colours that are
  `#RRGGBB` (`_hex()`), placed after the page's own tokens; `icon()` / `icon_address()` the operator's icon, the
  favicon of every page without one of its own (the item's page keeps its brand's logo) and the answer of
  `/favicon.ico` (`web_namespace.Favicon`). The description file keeps the official name of `public/gs1resolver.json`
  (ADR 0024 §2.1).
- `geoip.py` (new, ADR 0006 §8): `client_address(headers, remote_addr)` (the first address of
  `RESOLVER_LOG_ADDRESS_HEADER`, `X-Real-IP` by default, or the connection's), `Locator` (`maxminddb` in memory-mapped
  mode, opened at the first lookup, opened again when the file's modification time changes, looked for at most every
  `CHECK_SECONDS`; a missing or broken file costs only the location, said once) and `locate(address)` → `c`, `rg`, `ci`
  (English names) and, with a city, `ll` (the city's position rounded to `POINT_DECIMALS`, a tenth of a degree, by
  `_point()`; ADR 0006 §10) for a public address only; the address is never logged.
  `web_logic.read_document()` and `_validate_and_fetch_document()` add `_level` (the level that answered a 307 or 300)
  and `_outcome` (`unknown`, `noLink` or `withheld` on a 404) for the log, and `_anchor` and `_match` for the headers;
  `web_namespace._process_response()` pops them before answering and `_resolution_headers()` turns the last two into
  `Resolution-Anchor` (on `public_root()`, like the linkset's anchors) and `Resolution-Match` on a 307 or 300
  ([ADR 0022](adr/0022-answering-level.md) §2.2), both in `Access-Control-Expose-Headers` (`__init__.py`).
- A language or market not served ([ADR 0028](adr/0028-language-fallback.md)): `web_logic.unserved(links, ranges,
  context)` → `['language']`, `['context']`, both or none (links that declare no language, or only `und`, or no
  context serve every one; `und`, the resolver's value for an absent `Accept-Language`, and `*` are no preference);
  `_described()` gives the plain scan's `gs1:defaultLink` (stored as href and title) the languages and contexts of the
  link of the default link type with the same target. `_handle_link_type()` (the former body now `_answer_link_type()`)
  adds `_fallback` to a 307 or 300 and, with `offer_choice` (`read_document(offer_choice=…)`, set by
  `web_namespace._process_response()` from `_wants_html()`), turns a 307 for a safety-critical type (asked, or the
  key's default link type on a plain scan) that does not serve the request into a 300 with every link of the type at
  that level. `_process_response()` pops `_fallback` into `Resolution-Fallback` (exposed in `__init__.py`) and
  `request_log.note(unserved=…)` (the event's `ns`, ADR 0028 §6), and passes
  it with the context to `web_pages.render_linkset()`, whose `fallback_notices()` draws one notice per preference
  (`fallback.language.*`, `fallback.context.*` in `page_texts.json`) above the walk-up notice.
- `web_pages.py` (new): `render_error()` and `render_linkset()` (also the 300 choice page, with the linkset
  embedded as JSON-LD) in the twelve languages of `page_texts.json` (ADR 0014: `PAGE_TEXTS`, `SUPPORTED_LOCALES` in the menus' order by `_menu_key()`
  named in themselves, `LOCALE_MATCHERS`, `dir="rtl"` for Arabic; `landing.TEXT` reads the same file),
  `negotiate_locale()`, the operator footer, only `http(s)` targets as links. `_level_label()` names a level from its
  path, values decoded as printed; `level_notice()` and `notice_html()` (`_NOTICE`) write the notice of a page whose
  links come from a less specific level than the request named ([ADR 0022](adr/0022-answering-level.md) §2.3), on the
  readable linkset, the 300 page (`render_linkset(walked=…)`) and the item's page (`landing.render_page(walked=…)`):
  `web_namespace._process_response()` passes `walked` = (the request's path, the answering level) when
  `read_document()` reports `walk-up` — for a linkset, of the most specific level that applies.

The table of every behaviour change, with the clause of the standard, is in the extensions documentation
(*Resolver CE changes*).

## 10. Changes to the data entry API (`data_entry_server/`)

- `GET /api/summary[?links=true]` (`DocSummary` → `read_summary()` → `read_all_documents()`; a record with dated links
  adds `dates`, its `[validFrom, validUntil]` pairs, ADR 0077 §7, and a record switched off or recalled its
  `switchedOff` and `recall`, ADR 0078): one line per
  entry (anchor, qualifiers, description, default link type, number of links, optionally the links).
- `GET /api/index` now requires the token; every protected operation declares `security='BearerAuth'`.
- `browser_rules()` (an `after_request` hook in `create_app()`, [ADR 0038](adr/0038-browser-hardening.md) §2.3): the
  Swagger UI page (`api.doc`, `/api/docs`) gets `SWAGGER_POLICY` (inline start-up script and style allowed, this origin
  only, never framed), every other answer `OTHER_POLICY` (`default-src 'none'`); both `nosniff`.
- `create_app()` calls `example_secrets.refuse(['SESSION_TOKEN', 'DATA_ENTRY_DB_PASSWORD'])` and
  `example_secrets.warn(['MONGO_URI'], logger)` first ([ADR 0021](adr/0021-data-entry-api-closed.md) §2.7,
  [ADR 0030](adr/0030-least-privilege-services.md)): with `FQDN` naming a real host, the example token or the example
  password of its own database user stops the service with a `RuntimeError` naming the setting. It then connects with
  `service_db.uri('DATA_ENTRY', logger)`: `DATA_ENTRY_DB_URI`, else a URI built from `DATA_ENTRY_DB_USERNAME`,
  `_PASSWORD` and `_HOST` (default `database-service:27017`, `authSource=admin`, credentials percent-encoded), else
  `MONGO_URI` with a warning (a service started by hand: the composition blanks it); the log names the host only
  (`service_db.host_of()`). The resolver's `create_app()` does the same with `RESOLVER_DB_PASSWORD` and the prefix
  `RESOLVER`; the portal refuses the token and its example
  `PORTAL_DB_PASSWORD` (when `PORTAL_DB_URI` is empty) as `app.py` is imported. The proxy keeps the whole API closed
  to addresses that `DATA_ENTRY_API_ALLOW` does not list (section 11).
- `anchor_problem()` (first in `registration_problem()`; finding U-004,
  [ADR 0049](adr/0049-data-entry-anchors.md)): an anchor (a v3 entry's `anchor`, the one a v2 entry's
  `identificationKeyType` and `identificationKey` make: `entry_anchor()`) is `/AI/value` — `_ANCHOR`, an AI of
  `KEY_AIS` (the sixteen primary keys, equal to `portal/gs1.py` `PRIMARY_KEYS`), a value of printable ASCII without `/`
  or space — or 400 `anchor '…': an anchor is /AI/value, …`. A document id is the AI, `_` and the value; the AI is
  digits, so the first `_` ends it (`convert_path_to_document_id()`, which refuses any other shape with `ValueError`,
  and `document_id_to_anchor()`; `data_entry_db._reformat_id_for_db()` and `_reformat_id_for_external_use()`;
  `read_index()`; `_convert_mongo_linkset_to_v3()`). The routes `/{AI}/{value}` answer 400 (`ANCHOR_PATH_ERROR`) for an
  AI part with `_` (`_document_id()`), the route with more segments always; the resolver's `web_db._reformat_id()`
  turns only the slash after the AI's digits into `_`. Ids of `/AI/value` anchors written before are unchanged.
- Error answers (finding U-006, [ADR 0050](adr/0050-error-answers.md)): every answer made in an `except` block carries
  a fixed text (`data_entry_db.DATABASE_ERROR`, `INTERNAL_ERROR`, `INVALID_ID`, `data_entry_logic.INTERNAL_ERROR`;
  `web_logic.INTERNAL_ERROR` and `web_db`'s in the resolver), with the official status; the exception goes to the
  service's log with its traceback (`exc_info=True`). An answer that does use the exception carries `# own message`
  (the exception is the code's own refusal, its text written for the caller: `_qualifier_ais()`, `_Refused`, a missing
  field, `EpcDecodeError`) or `# log only` (passed to a function that only logs it: `_unavailable()`,
  `gs1_syntax._verdict()`); `test_data_entry_api.py` and `test_resolver.py` refuse any other. A duplicate key answers
  409 naming the document. The resolver's and the data entry API's images install no package from Debian's
  repository (the official ones installed `nano`; `test_least_privilege.py`).
- Validity dates ([ADR 0077](adr/0077-link-validity-dates.md) §2, §4): a link's `validFrom` and `validUntil`
  (`VALIDITY_FIELDS`) are kept in its linkset entry when given and returned by `_convert_mongo_linkset_to_v3()`;
  `bodies.py` takes a text or null for each. `validity_problem()`, called by `_author_db_linkset_document()` (so by
  every write: `POST /new`, the merge of a record that exists, `PUT`, a `DELETE` of links), answers 400 for a date not
  in the form `YYYY-MM-DDTHH:MM:SSZ` of a real instant (`_instant()`), a start not before its end, and two links of the
  same type, languages and context whose periods overlap (two undated ones excepted, as before). `_identity()` — link
  type, languages, context and `validFrom` — is what `_find_matching_link()` compares: a `PUT`'s merge, its
  `removeLinks` and a `DELETE`'s links name a version by its start, none naming the link without one.
- Records switched off and recalls ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §2, §4): an entry's
  `switchedOff` (an instant) and `recall` (`{"since": an instant}`) — `STATE_FIELDS` — are kept beside its qualifiers
  when given, returned by `_convert_mongo_linkset_to_v3()` and the summary, and part of the record's revision only when
  present (`revision.STATE`, the same in `portal/revision.py`). `bodies.py` takes a text or null, and an object with
  `since` or null. `state_problem()`, called by `_author_db_linkset_document()` with `validity_problem()`, answers 400
  for another form, a recall on a record naming a serial number or no batch (only the key's record or a batch's), and a
  recall without a `gs1:recallStatus` link without `validUntil` (its notice; any case) — so a `PUT`, `removeLinks` or a
  `DELETE` that would end or remove the last such notice is refused while the recall lasts. A `PUT` naming either sets
  it (`null` removes it); a `POST` of a record that exists sets it when given and keeps it otherwise
  (`_merged_entry()`, which now answers a refusal of `_author_db_linkset_document()` as itself). A record with
  qualifiers may hold no link of the default link type: it is stored without `gs1:defaultLink` (a batch's record made
  for its recall); the key's own record still needs one (400).
- `registration_problem()` (called by `create_document()` and `update_document()`): the qualifiers each key
  takes (`KEY_QUALIFIERS`, URI Syntax 1.7 §4.9), 415 needs 8020, and rules 1 and 2 of GS1-Conformant
  Resolver 1.2.1 §2.5.9 (235 alone; no 22 or 10 with 21).
- `value_problem()` (after it, on the same calls; conformance review F11): the key, the qualifiers and the
  informative qualifiers as one bracketed element string (`(` in a value written `\(`), checked by the image's GS1
  Barcode Syntax Engine through the toolkit's `callGS1encoder.js` (`TOOLKIT`, `_engine_accepts()`: `node` with the
  string as one argument, no shell; the engine's message returned in the 400). Template values (`{lotnumber}`) are
  left out; without the script (development outside the image) values are not checked, logged once.
- `target_problem()` (between the two, on the same calls and on `POST /api/validate`; finding U-003,
  [ADR 0048](adr/0048-data-entry-target-rule.md)): every target sent (`href` of a v3 entry's or a `PUT` body's links,
  `targetUrl` of a v2 entry's responses) follows the portal's target rule, copied in `target_rule.py`
  (`target_problem()`, `hrefs_problem()`: `https:` with a host, no spaces or control characters, no user information,
  no IP address, no private name, a numeric port; the codes and `PRIVATE_TOP_NAMES` of `portal/gs1.py`, and the
  installation's own private names from `TARGET_PRIVATE_NAMES`, ADR 0037 §2.4); a target
  already in the key's stored document (`_stored_hrefs()`, `target_rule.document_hrefs()`) is accepted as it is. 400
  `link N ('…'): <reason>`; a list is checked whole before anything is written.
- `POST /api/validate` (`validate_documents()`): what `POST /new` would refuse in one entry or a list
  (`registration_problem()`, `target_problem()`, `value_problem()`), nothing stored. The portal asks it before writing records it
  derives from stored ones (`rewrite_refusals()`: fixing serial numbers, turning a key to explicit default links), so
  that it never half-changes a key the API would then refuse (`record.rewriteRefused`).
- Links of type `gs1:defaultLink` (item 9.1, bug B1): the linkset member `https://gs1.org/voc/defaultLink` holds the
  derived default (one object, `href` and `title`) or, when the record has links of that type, those links (a list).
  `_convert_mongo_linkset_to_v3()` returns the list's links like any other (it skipped the member whatever it held, so
  `GET`, `/summary`, `PUT` and `DELETE` lost them) and still skips the derived object.
- `informativeQualifiers` (`INFORMATIVE_QUALIFIERS`): on a serial-number entry of 01 or 8006, a list like
  `qualifiers`, stored next to it in MongoDB, returned by `GET` and `/summary`, merged by `PUT` (absent:
  kept; empty list: cleared) and by an upsert on the same entry. Declared in the Swagger model.
- `POST /new` on an entry that exists (same qualifiers; `_process_document_upsert()`): `_merged_entry()` merges the
  links as `PUT` does — both entries through `_convert_mongo_linkset_to_v3()`, `_find_matching_link()` on (linktype,
  hreflang, context), back through `_author_db_linkset_document()` — and takes the item description sent; the key's
  default link type stays. The official code added the new linkset object to the entry, so the same record sent twice
  had every link twice (official pull request #128; its fix applied `_find_matching_link()` to the linkset objects,
  which carry no linktype, so a link in another language replaced the type's links). The portal sends it when two
  people create the same record at once.
- `POST /new` with a list holding several records of one key (`_author_db_linkset_list()` gathers them in one
  document): `_process_document_upsert()` takes each entry in turn, merging it into a stored entry, or one before it
  in the list, with the same qualifiers, adding it otherwise, and writes the document once. The official code returned
  after the first entry when the document existed (the others dropped, with a 201), and a new document kept a record
  sent twice as two entries with the same qualifiers.
- `PUT` and a `DELETE` of links name one entry by the body's `qualifiers` (none: the key's own entry):
  `_matched_record_index()`; when no entry of the key has them, 404 `Record not found: <id><qualifiers>`
  (`_record_not_found()`) and nothing is written. The official code fell back to the document's first entry, so a
  `PUT` for a batch the key did not have changed the key's first record, and a `DELETE` removed its links. The portal
  only sends them for entries it has just read; the stand-in (`mock_data_entry.py`) answers 404 too.
- Bodies that cannot be used answer 400 with `error` (`_json_body()` in `data_entry_namespace.py`): not JSON
  (`Request body is not valid JSON`; `POST /new`, `POST /validate`, `PUT`, a `DELETE` with a body) or, for `PUT` and
  a `DELETE` with a body, not an object (`Request body must be a JSON object`). The official handlers read the body
  inside their catch-all, so such a body answered 500, and a `DELETE` whose body was a list deleted the whole
  document. Then `bodies.problem(data, kind)` (`_json_body(kind=…)`: `entries` for `POST /new` and `/validate`, `put`,
  `delete`; [ADR 0067](adr/0067-data-entry-request-bodies.md)) checks the kind of each field the logic reads — a v3
  entry's `anchor`, `defaultLinktype` (required), `itemDescription`, `qualifiers` and `informativeQualifiers` (lists of
  objects of texts), `links` (required; each an object with `linktype` `prefix:name` in printable ASCII without spaces
  (a NUL in it, a field name of the stored document, answered 500: finding F-042), `title`, `hreflang` a list of
  texts, `type` a text or null, `context` a text or a list of texts, `fwqs` true or false; `href` left to the target
  rule); a v2 entry's key fields, `qualifierPath` (`/` or `/AI/value` pairs) and `responses`; a `PUT`'s fields and
  `removeLinks` (named by `linktype`); a `DELETE`'s `links` and `qualifiers` (a removal with `removeRecord` left to the
  route) — and answers 400 with the first field that does not have its kind (`links[2].hreflang must be a list of
  texts`). Fields the API does not read are ignored. A Resolver CE v2 entry with two languages for one link is merged
  into one link (`_convert_v2_to_v3()` read the other format's `language` and refused it). A record without a link of its default link type: 400 `No link of the default link type <type>`
  (`_author_db_linkset_document()`); `create_document()` returns every answer with its status (the official code
  returned some as a bare dictionary, which the namespace unpacked as body and status). A `DELETE` whose body names no
  link (`_names_links()`: `links` a non-empty list of objects; `{}`, the qualifiers alone, `"links": []`) answers 400
  and deletes nothing; the official handler deleted the whole document (and answered 500 to `links` as a string).
  Without a body, the whole document is deleted, as before; the portal sends a body only with the links it removes
  or the record it removes.
- One record removed, the key's others kept ([ADR 0023](adr/0023-record-level-delete.md)): a `DELETE` with
  `{"removeRecord": true, "qualifiers": [...]}` (`_record_qualifiers()`: a list of one-AI objects with string values;
  none or `[]` for the key's own record; 400 for `removeRecord` other than `true`, `links` in the same body or other
  qualifiers) calls `delete_record()`: it reads the document, finds the entry with `_do_qualifiers_match()` (404
  `_record_not_found()`; 404 for a key without a document) and writes the document without the entry, or deletes it
  when no entry is left, through `_write_document()` (below). 200 `{entry, removed: 1, remaining, result}`.
- Every write conditional ([ADR 0027](adr/0027-conditional-writes.md), finding F-009): `_process_document_upsert()`
  (`POST /new`), `update_document()` (`PUT`), `delete_links()` and `delete_record()` give `_write_document(document_id,
  change)` a function that builds the new document from a copy of the one read (`None` for a key without a document)
  and returns it with the operation's answer, or raises `_Refused(body, status)` for any other answer (404, 400).
  `_write_document()` writes a new key with `data_entry_db.create_document()` (409 for an `_id` created in the
  meantime) and any other with `data_entry_db.write_document_if_unchanged(document, expected)`: `replace_one` (or
  `delete_one` when no record is left) with a filter naming every field of the document read, so the document as read
  is the revision (409 when another writer changed or deleted it). On a 409 it reads again and applies the change on
  top, up to `WRITE_ATTEMPTS` (3) times, then answers 409 with nothing written. `data_entry_db.update_document()`, the
  official unconditional replace by `_id`, is gone. A list sent to `POST /new` stops at the first item not written and
  answers its status with `written` (the items written before it); `POST /new` on an existing key answers the write's
  own error (the official code answered 200).
- A record's revision ([ADR 0058](adr/0058-record-revision.md)): `revision.of()` (the first 20 hexadecimal digits of
  the SHA-256 of the v3 entry's qualifiers, description, links and informative qualifiers in canonical JSON; the
  default link type and the anchor left out), `revision.tags()` (the headers' entity tags: quotes, `W/`, lists, `*`),
  `revision.problem()`. `data_entry_namespace._precondition()` reads `If-Match` and `If-None-Match` for `POST /new`,
  `PUT` and both `DELETE`s and gives them to the logic, whose change functions call `_require()` on the record as
  `_write_document()` read it (`_entry_v3()`): `_Refused` 412 `{error, revision}` with nothing written, and the check
  runs again on each new read, so it and the conditional write are one step. The answers carry `revision` (the record's
  new one; `null` after the record-level delete; for `POST /new` when one record is named).
- A `PUT` that also removes links ([ADR 0059](adr/0059-save-in-one-write.md)): `remove_links_problem()` checks the
  optional `removeLinks` (a list of links named by `linktype`, `hreflang`, `context`; none also in `links`; 400
  otherwise); `update_document()` merges the links sent, then removes those named (one not found ignored) in the same
  change function, refuses a record left without links (400) and answers `removedLinks`.

## 11. Proxy and home page (`frontend_proxy_server/`)

`nginx.conf` serves `/` and `/home/…` from the image, sends `/` paths to web-service (the raw request URI,
`proxy_pass http://resolver-web/api$request_uri`, so that `%2F` and the query string arrive as sent; the upstream's
name is also the Host header the web server receives, so it must be a valid host name), `/api` and
`/swaggerui` to data-entry-service, and `/portal/` to portal-service (with `/portal` → `/portal/`). The
resolver's location also passes `X-Forwarded-Host: $host`, the public name asked (an organisation's own domain,
ADR 0009), which the resolver writes only when it knows the name (ADR 0039). `absolute_redirect off`: the redirects
nginx writes itself (`/portal`, `/home`) carry the path alone, never the client's `Host` (ADR 0039 §2.2; the host's
site for an existing certificate redirects plain HTTP to `$server_name`).
Each service is an upstream block (`resolver-web`, `data-entry`, `portal`) whose server is the service name
with `resolve` and a shared `zone`: nginx asks Docker's DNS (`resolver 127.0.0.11 valid=10s`) for every
replica's address, again every 10 seconds, shares the requests among them in turn, and goes on to another
replica when one refuses the connection. It starts even while a service has no address yet (that service's
paths answer 502 until it has). This needs nginx 1.27.3 or later; the image is `nginx:1.30-alpine` by digest
(a new security release of the 1.30 branch arrives as Dependabot's proposal of a new digest, ADR 0033).
`/api` and `/swaggerui` answer 403 unless the client's address is allowed (ADR 0021): the `geo
$data_entry_api_allowed` block includes `/etc/nginx/api-access.conf`, which `api-access.sh` writes when the container
starts (the nginx image runs `/docker-entrypoint.d/40-api-access.sh` before nginx) from three settings Compose passes
from `.env`, no secret among them: `DATA_ENTRY_API_ALLOW` (addresses or networks, or `all`; each becomes
`<entry> 1;`), `PROXY_TRUSTED_PROXIES` and `PROXY_BIND_ADDRESS`. The last two make the trusted proxies of the
`real_ip` settings in `/etc/nginx/real-ip.conf`, written by the same script: each `PROXY_TRUSTED_PROXIES` entry becomes
`set_real_ip_from <address>;`, and a loopback `PROXY_BIND_ADDRESS` adds the container's default gateway, read from
`/proc/net/route`, where the host's nginx arrives from. With `real_ip_header X-Forwarded-For` and `real_ip_recursive
on`, `$remote_addr` is the client: walking `X-Forwarded-For` from its end, the first address that is not a trusted
proxy (the connection's address when the peer is not one). `geo` matches that address, and every location sets it
alone in `X-Real-IP` and `X-Forwarded-For` (set, not appended), so the portal's `client_address()` (the last
`X-Forwarded-For` address: the sign-in, recovery and link throttles per address and the audit trail) and the resolver's
location lookup (`geoip.client_address()`, `X-Real-IP`) never read an address the client wrote (finding F-004, ADR 0021
§3). An entry that is not an address or a network is left out with a warning on standard error (nginx would refuse it
and not start); the image carries both files empty. `API_ACCESS_FILE`, `REAL_IP_FILE` and `API_ACCESS_ROUTES` let the
tests run the script outside the image; the development nginx is built with `--with-http_realip_module`, as the
image's is.
Request limits per client address (ADR 0031, finding F-013): `map $remote_addr $limit_client` keeps an IPv4 address
whole and reduces an IPv6 address to its `/64` (the first four groups when written out, else the groups before `::`);
`geo $limit_exempt` includes `/etc/nginx/limit-exempt.conf` (`<entry> 1;` for each `PROXY_LIMIT_EXEMPT` entry) and
`map $limit_exempt $limit_key` empties the key of an exempt address, which nginx does not count. `api-access.sh` writes
`limits-http.conf` (the zones `limit_resolve` and `limit_portal`, per second, `limit_signin`, per minute, on
`$limit_key`, 10 MB each, and `limit_conn_zone` `limit_conn`; a rate of 0 is written 1, unused) and the rules each
location includes: `limit-resolve.conf` (`/`, `/home/`, `= /`; burst twice the rate), `limit-portal.conf`
(`/portal/`; three times), `limit-signin.conf` (a regular-expression location for `/portal/api/login`,
`/portal/api/password/forgot`, `/portal/api/password/link`, `/portal/api/password/link/check`,
`/portal/api/sso/start` and `/portal/sso/callback`, before `/portal/`; half), all `nodelay`, and `limit-server.conf`
(`limit_conn limit_conn <n>;` for the server); a setting of 0 writes the file empty, a value that is not a whole number
keeps the default (`PROXY_LIMIT_RESOLVE` 50, `PROXY_LIMIT_PORTAL` 30, `PROXY_LIMIT_SIGNIN` 60,
`PROXY_LIMIT_CONNECTIONS` 100) with a warning. `limit_req_status` and `limit_conn_status` are 429, their refusals
logged at the level `access-log.conf` sets (below);
`error_page 429` sends nginx's own refusals to `@too_many` (plain text) or, in the portal's locations, `@too_many_json`
(`{"code": "proxy.tooMany"}`), both with `Retry-After: 1`; a 429 from a service passes through
(`proxy_intercept_errors` is off). `/api` and `/swaggerui` have no rate, only the connections. `LIMITS_DIR` lets the
tests write the files elsewhere; the image carries them empty (no limit).
Access log (ADR 0043, finding F-025): two formats, `minimal` (`$time_iso8601 $request_method $log_area $status
$body_bytes_sent $request_time`) and `full` (the former `main` with `$request_time`), and two `access_log` lines to
the same file with `if=$access_log_minimal` and `if=$access_log_full`. `map $request_uri $log_area` gives `/` for the
root, the path's first segment when it is 2 to 4 digits, `.well-known` or a lower-case word of at most 20 letters and
hyphens with an optional extension of 2 to 4 letters, else `/...` (nginx escapes non-ASCII bytes in its logs, hence
three dots); `$request_uri` and not `$uri`, which names the index file after an internal redirect. `api-access.sh`
writes `/etc/nginx/access-log.conf` from `PROXY_ACCESS_LOG` (`minimal`, the default; `full`; `off`; another value
`minimal` with a warning; case and spaces ignored): the two maps (`map $host $access_log_minimal { default 1; }`) and
`limit_req_log_level` / `limit_conn_log_level`, `info` (below the error log's `warn`: the refusals' lines name the
client and the request) except `warn` with `full`. `ACCESS_LOG_FILE` lets the tests write it elsewhere; the image
carries the minimal choice. gunicorn runs without `--access-logfile` in the three images, and the host's site
templates say `access_log off;` in each server; `scripts/access-log-off.awk` gives it to the servers of kept and
organisations' sites that lack it, and to Certbot's redirect server (ADR 0043 §2.5; see section 12).
`docker-compose.yml`'s `x-logging` anchor (`json-file`, `max-size` `${LOG_MAX_SIZE:-10m}`, `max-file`
`${LOG_MAX_FILES:-5}`) is given to every service.
HTTPS only (ADR 0038 §2.4, finding F-021): `map $http_x_forwarded_proto $strict_transport` is `max-age=31536000` when
the host's proxy says the request came over HTTPS, else empty (nginx then sends no header); the server adds
`Strict-Transport-Security $strict_transport` and so do the locations with `add_header` of their own (`@too_many`,
`@too_many_json`, `= /`, `^~ /home/`), which would not inherit it.
The portal on a host name of its own (ADR 0057, residual of finding F-021): `nginx.conf` includes
`/etc/nginx/portal-host.conf` in `http` and, first in the server, `if ($host_redirect) { return 302 $host_redirect; }`
(before any location, so before the request limits). `api-access.sh` writes the file from `PORTAL_ORIGIN`,
`RESOLVER_PUBLIC_URL` and `FQDN` (Compose passes the three): `origin()` keeps a plain `http(s)` origin in lower case
without its final slash; the resolver's origin is `RESOLVER_PUBLIC_URL`, else `https://FQDN`. When both are origins and
their hosts differ, `map $host $portal_name` is 1 for the portal's host (nginx's `$host`: lower case, no port) and
`map "$portal_name$uri" $host_redirect` gives: `1/portal` and below empty (served); any other path on the portal's name
the resolver's origin with `$request_uri`; on other names `/portal/api/v1` and below, `/portal/api/appearance`,
`/portal/appearance.css`, `/portal/appearance/logo`, `/portal/appearance/icon`, `/portal/logo.svg` and
`/portal/favicon.png` empty (exact strings, which `map` tries before its regular expressions), every other `/portal`
path the portal's origin with `$request_uri`. `$uri` is the decoded, normalised path the locations match, so
`/%70ortal/` is treated as `/portal/`; `stays()` prints the entries kept on other names. One origin (ADR 0045 §2.6,
F-027's residual (1)): with `PORTAL_ORIGIN` empty or on the resolver's host, and the resolver's host a name
(`is_name()`: not `localhost`, `*.localhost`, an IPv4 address or a bracketed IPv6 address), `$portal_name` is 1 for the
resolver's host, `localhost`, `~^[0-9.]+$` and `~^\[`, and on the other names the same entries plus
`/portal/healthz` are empty and every other `/portal` path is the resolver's origin with `$request_uri`. Otherwise (no
resolver's name, a resolver's host that is `localhost` or an address, a `PORTAL_ORIGIN` that is not an origin, with a
warning) the file is `map $host $host_redirect { default ""; }`, which the image also carries. `PORTAL_HOST_FILE` lets
the tests write it elsewhere.
`home/home.js` reads the operator from `/.well-known/gs1resolver` and shares the language choice with the
portal; its catalogue holds the twelve languages (Arabic right to left; `home.css` uses logical properties).

## 12. Scripts (`scripts/`)

- `install.sh`: installer for Ubuntu 22.04/24.04 (checks, the installation first — `full` or `core`, `INSTALL_PROFILE`,
  written to `.env` as `COMPOSE_FILE` by `compose_files()`, read back by `existing_profile()`, ADR 0084 — questions with earlier values as defaults,
  Docker, host nginx with Certbot or an existing certificate or an external proxy — installed or updated on every run,
  its package compared with the first carrying nginx's fixes of November 2026 by `check_host_nginx()`
  (`HOST_NGINX_FIXED` per Ubuntu release, 1.30.7 / 1.31.9 for nginx.org's builds), the HTTPS site over HTTP/1.1 only and
  a kept site turned to HTTP/1.1 by `turn_off_http2()`, [ADR 0042](adr/0042-host-nginx.md) — `.env` with generated
  secrets and the replica counts — not asked; 1, the environment or the existing `.env`, 1 to 20 —,
  start-up, backup cron). Safe to re-run; `--non-interactive` reads every answer from
  environment variables. Templates of the nginx site in `templates/`; `write_nginx_limits()` writes
  `templates/nginx-limits.conf` as `/etc/nginx/conf.d/gs1resolver-limits.conf` (`INSTALL_NGINX_LIMITS`) from
  `HOST_NGINX_LIMIT_CONNECTIONS` and `HOST_NGINX_LIMIT_RATE` (`whole_number()`; 0 drops the line), also beside a kept
  site, then `nginx -t` and a reload when it changed (ADR 0063). The portal's own host name (ADR 0057) is not
  asked: `portal_host()` reads `PORTAL_ORIGIN` from the environment or `.env` (empty or the resolver's own address:
  none; `https://<another name>`: that name, in lower case; anything else stops the installer) and `PORTAL_ORIGIN` is a
  managed key, written when set; `render_template()` adds the name to `server_name` in both templates, `site_names()`
  is what a kept Let's Encrypt site must serve, `obtain_certificate()` asks Certbot for both names with `--expand`,
  `portal_health()` and the final check ask on the portal's name (`-H Host:` through the port, or `https://<name>`), and
  the summaries give the portal's addresses on it.
- `resolver-backup.sh` + `resolver-backup.cron`: MongoDB dump through the container (every database, the
  portal's and the request log included) and archive of the portal volume, 14 days kept; a failed dump says
  `ERROR`, leaves no partial file and exits with status 1. Since ADR 0044 each archive goes through `age -r …` on its
  way to the disk (`*.archive.gz.age`, `*.tar.gz.age`; `pipefail`): the recipients are the public key of
  `BACKUP_KEY_FILE` (`age-keygen -y`; default `/etc/resolver-backup.key`, created with `age-keygen` and a `NOTICE` when
  neither it nor `BACKUP_RECIPIENTS` exists) and `BACKUP_RECIPIENTS`; `setting()` reads the environment, else `.env`;
  age missing is `ERROR` (recorded, nothing written); `BACKUP_ENCRYPTION=off` writes plain archives with a `WARNING`.
  `record()`'s fifth argument (`BACKUP_ENCRYPTED`, 1 or 0) gives `backup.last` its `encrypted` field (ADR 0044 §2.3);
  an unencrypted run records `ok` with the reason in `error`, and `portal/monitor.py` `check_backup()` answers `alert`
  with reason `unencrypted` (after `failed` and `late`; a record without the field: not judged).
  `install.sh` installs `age` with nginx (`install_prerequisites()`), makes the key in `backup_key()` (unless
  `BACKUP_RECIPIENTS`; `INSTALL_BACKUP_KEY_FILE` for tests) and names it in the summary; it generates
  `PORTAL_DATA_KEY` once, like `PORTAL_JOURNAL_KEY`.
- `geoip-update.sh` + `geoip-update.cron` (ADR 0006 §8): DB-IP's City Lite of the month (or the previous month's)
  into `geoip/dbip-city-lite.mmdb`, or `GEOIP_URL` (`.env` or the environment; its query string never printed),
  gzip-compressed or not, checked (size, the MMDB marker) and moved into place in one step; `ERROR` and status 1 keep
  the old file. `install.sh` asks `INSTALL_GEOIP` (yes by default), installs the cron file (monthly, the 3rd at 04:20)
  and runs the update once; a failed first download is a warning.
- `resolver-log-trim.sh` + `resolver-log-trim.cron` (ADR 0043 §2.6): `LOG_MAX_DAYS` (`setting()`: `.env`, else the
  environment; 14; 0 off; a value that is not 0 to 9999 warns and takes 14); for each id of `docker compose ps -a -q`,
  `docker inspect --format '{{.Name}} {{.LogPath}}'`; `first_time()` reads the first line's `"time"` (json-file's RFC
  3339 stamp); a rotated `<path>.<n>` whose first line is older than the limit is removed, the current file emptied with
  `truncate -s 0`; one line per change, `ERROR` and status 1 when a file cannot be changed. `install.sh`'s
  `schedule_logs()` installs the cron file as `LOGS_CRON_FILE` (`/etc/cron.d/resolver-logs`, daily at 03:40) on every
  installation.
- `custom-domains.sh` (ADR 0009): `list` and `apply` the organisations' verified `direct` domains (read with
  `mongosh` inside the database container): a site `gs1resolver-domain-<domain>` from `templates/nginx-site-http.conf`
  and `certbot --nginx` for each new one; a name that is not a host name never reaches a file or a command; sites of
  domains no longer verified are listed. Since section 7 of the ADR: `portal_js()` runs mongosh with the JavaScript and
  its values as environment variables of the container (`DOMAINS_JS` also gives each domain's failed attempts, next
  attempt, state and certificate end from `domain_hosts`; `RECORD_JS` reports a domain; `RUN_JS` the run, as
  `domains.hostRun`); `certificate_until()` (`openssl x509 -enddate` of the site's `ssl_certificate`); `wait_minutes()`
  (5 × 2^(n−1), at most 360); a served domain is reported again only when its state or certificate changed; `flock` on
  `LOCK_FILE`; `apply --quiet`. `custom-domains.cron` runs it every 5 minutes; `install.sh` installs it
  (`schedule_domains()`, `INSTALL_DOMAINS_CRON_FILE`) when `TLS_MODE` is `letsencrypt` and removes it otherwise.
  Only the resolver on an organisation's domain ([ADR 0045](adr/0045-organisation-domains-resolver-only.md)):
  `portal_origin()` (`PORTAL_ORIGIN`, else `RESOLVER_PUBLIC_URL`, else `https://FQDN`, as `portal/app.py`; a plain
  `http(s)` origin in lower case, else nothing); `write_rule()` writes `NGINX_SNIPPETS/gs1resolver-domain-paths.conf`
  when its content changes (`= /portal`, `^~ /portal/` → 302 to the portal's address, or 404 with a warning when there
  is none; `= /`, `= /home`, `^~ /home/` → 302 to `home_origin()`, the installation's own address, when there is one,
  ADR 0045 §2.8; `^~ /api`, `^~ /swaggerui` → 404); `add_rule()` puts `include <rule>;` before each `location / {` of a site,
  once (status 1 when already there, 2 when the site has none); `write_site()` calls it; `migrate_sites()` gives it to
  every site written before, tests nginx once and puts each changed site back on a refusal; `apply` writes the rule and
  migrates before the domains' loop and reloads nginx when either changed; `list` names the sites without the include.
  No access log on the host ([ADR 0043](adr/0043-access-logs.md) §2.5): `log_off_copy()` runs
  `scripts/access-log-off.awk` (`LOG_OFF`) on a site into a temporary file (status 0 changed, 1 unchanged, 2 unreadable
  or empty: never written back); `add_log_off()` writes it back (a warning on status 2); `keeps_access_log()`;
  `migrate_sites()` calls `add_log_off()` after `add_rule()` for every site, so one `nginx -t` and one putting back
  cover both changes (a site is "changed" when it differs from its copy); `tidy_sites()` (rule file, migration,
  reload) runs before the domains' loop and again after it when a certificate was added (Certbot's redirect server);
  `list` names a site with a server that keeps the log.
- `access-log-off.awk` (ADR 0043 §2.5): `access_log off;` in each server block without one at its own level (depth 1;
  braces counted outside `#` comments), after the server's first one-line `server_name`, with its indentation, else
  after the opening line; a server on one line gets it before its closing brace; the rest printed as read, an unclosed
  server unchanged. `install.sh` `turn_off_access_log()` (through `site_without_access_log()`) applies it to a kept
  Let's Encrypt site and after `obtain_certificate()`'s Certbot, tests nginx, reloads, or puts the site back byte for
  byte with a warning (status 1, the run goes on). `turn_off_http2()` (ADR 0042 §2.5) does the same with
  `site_without_http2()` (a `sed` taking `http2` out of each `listen` line and removing `http2 on;`) on a kept site,
  before the access log; both go through `change_site()` (status 0 changed and reloaded, 1 unchanged, 2 the filter
  could not read the site, 3 refused by nginx and put back; never an empty result).
- `resolver-backup.sh` also records each run in the portal's database (`backup.last`, ADR 0008; not in the resolver
  alone, whose `.env` names `docker-compose.core.yml` in `COMPOSE_FILE`: ADR 0084), and copies its
  archives to `BACKUP_COPY_TO` (rsync; a failed copy fails the run) when set (item 7.2).
- `restore-rehearsal.sh` (item 7.2): `mongorestore` of an archive into `docker run --network none` of the database
  service's image (`docker compose images -q`), document counts of every collection (`COUNT_JS`, mongosh) next to the
  live ones, `resolver_ce.gs1resolver` and `<PORTAL_DB_NAME>.users` required (the latter not in the resolver alone); the container removed by an `EXIT` trap.
  The newest of `resolver-*.archive.gz` and `*.archive.gz.age` by default; an `.age` archive goes through `age -d -i
  BACKUP_KEY_FILE` (an error naming the setting when the key is not readable; a key that does not open it fails the
  restore).
- `rotate-secrets.sh` (item 7.2; in the resolver alone the portal's secrets are left out of the default list and
  refused by name, status 2, ADR 0084): `SESSION_TOKEN`, `PORTAL_SECRET_KEY`, `PORTAL_DB_PASSWORD` and the MongoDB root
  password (`changeUserPassword` through `mongosh` with the new value on standard input, then `.env` and `MONGO_URI`);
  `.env.bak-<time>`; `docker compose up -d`. Named only: `journal` (`PORTAL_JOURNAL_KEY`), `data` (`PORTAL_DATA_KEY`,
  the former value written to `PORTAL_DATA_KEY_PREVIOUS`; ADR 0044) and `backup-key` (ADR 0044 §2.3: `age-keygen` into
  a temporary folder, the former identity appended to `BACKUP_KEY_FILE.previous` with a dated comment, the new one
  written over the key file, both mode 600; `BACKUP_KEY_FILE` from the environment, else `.env`; skipped, status 1,
  without age or a key file; no `docker compose up -d` when it is the only one named). `restore-rehearsal.sh` adds
  `-i BACKUP_KEY_FILE.previous` to `age -d` when the file is there.
- `upgrade-from-official.sh` (session 17): in the folder of an official installation (no `portal-service` in its
  `docker-compose.yml`, no uncommitted change to tracked files, the database service running and answering with the
  credentials of `.env` or `.env.example`), counts `resolver_ce`'s documents per collection (`COUNT_JS`), `mongodump
  --archive --gzip` through `age -r` (the public key of `BACKUP_KEY_FILE`, made with `age-keygen` when absent; `age`
  installed with `apt-get` when missing, else it stops before the backup; ADR 0044 §2.3) to
  `BACKUP_DIR/pre-upgrade-<time>.archive.gz.age`, `docker compose down --remove-orphans`, adds the
  remote `UPGRADE_REMOTE` (`UPGRADE_REPOSITORY`), checks out `UPGRADE_BRANCH` beside the official branch, appends the
  credentials, `MONGO_URI` and `SESSION_TOKEN` to `.env` when missing, runs `install.sh` (`INSTALL_ARGS`) and counts
  again (fewer documents: status 1). The body is one `{ … }` block, read before it runs, since `git switch` may replace
  the file; an `ERR` trap prints the way back.
- `install.sh`'s final checks also request a scan (`INSTALL_CHECK_CODE`, default `/01/09506000134352`: 307, 300, 200
  or 404 mean the resolver answered) and `/portal/healthz` through the public address.
- `install.sh` also writes `PORTAL_TIME_ZONE` (not asked: the environment, the existing `.env`, else the server's time
  zone from `timedatectl`, `/etc/timezone` or the `/etc/localtime` link, else UTC).

## 13. Development tests (`dev-tests/`)

No Docker needed; each program exits with status 1 on a failure. The portal programs use `mongomock`
(`PORTAL_DB_URI=mongomock://`, one database per program); with `PORTAL_DB_URI` set to a real MongoDB they
run against it. Setup and commands are in
`dev-tests/README.md`. The portal's browser programs import `dev-tests/portal/csp_guard.py`, which wraps
Playwright's `new_page()` to watch each page's console and fails the program on any Content-Security-Policy message
(ADR 0038 §2.6; 2 of its 23 mutations, an image source and a style attribute, caught by it). The programs that do not test the second factor import `dev-tests/portal/second_factor_off.py` after the
portal, which lifts only the requirement for server administrators in that process ([ADR 0072](adr/0072-second-factor.md));
`test_second_factor.py` and `test_second_factor_e2e.py` test the real one. Programs that write request-log events
"a few minutes ago" and read today's counts take the moment from `dev-tests/portal/today.py` (never before today's start
in `PORTAL_TIME_ZONE`), and those that make the day aggregates themselves hold `store.lock("request-stats")`, as
`requestlog.aggregate()` does, so the embedded worker's first housekeeping cannot store an older count after theirs.

| Program | Checks | Covers |
|---|---:|---|
| `resolver/test_resolver.py` | 316 | resolver and data entry code through Flask's test client: every key and qualified record, walk-up, link types, 404 rules, linkset schema, attributes passed on, description file schema, HTML pages, `/eh…` and `/ex…` requests; template records and the `{0}`/`{1}` of serialised keys: values with quotes, commas, slashes and question marks stay one encoded segment of the registered address (official code; 2 mutations, both caught); the level that answered (ADR 0022 §2.2): `Resolution-Anchor` and `Resolution-Match` on every 307 and 300 through product, variant, batch and serial levels, a unit's record exact for its batch and variant, on the name the request was made on, exposed to other origins, absent from a linkset and a 404 (6 mutations, all caught); the notice on the item's page and the 300 page when the links come from a less specific level, in the visitor's language, not when the request's own level answers, a batch value decoded and escaped, the linkset unchanged (6 mutations, all caught); the engine in the resolver's process (`gs1_syntax.py`): the same answers as Node.js for valid and invalid URIs and element strings, no Node.js process for a resolution, the fallback to Node.js without the library (reported once), the cache, eight threads at once, the time of a check; the project's logo embedded in the pages (item 7.3); the footer's link to the privacy notice (ADR 0017; 1 of its 21 mutations); the 300 page's notice of a language not served ([ADR 0028](adr/0028-language-fallback.md)); `Resolution-Anchor` on a name listed in `FQDN_ALIASES` and on `FQDN` otherwise (ADR 0039); the toolkit's Node.js processes ([ADR 0047](adr/0047-toolkit-processes.md)): one-segment paths that cannot be compressed links refused without a process, a real compressed link decompressed by the real toolkit and then answered from memory, a process that never ends killed within the limit (503 with `Retry-After`, JSON and HTML, not remembered, every slot given back), every slot taken (503, no process), the fallback syntax check and a compression answering 503 when the toolkit is busy (13 mutations, all caught); since §2.7 processes kept between requests: a hundred new codes answered by one process in a few milliseconds each, compression through it, a process ending with its input and one found ended replaced, one that answers something other than JSON killed, sixteen requests at once never more than two processes, kept, a process replaced after `TOOLKIT_REQUESTS` (10 mutations, all caught); the limits as settings, by default and set, a blank value the default, a wrong one kept at the default with a warning naming its range, each in `.env.example` (§2.8; 7 mutations, all caught); document ids ([ADR 0049](adr/0049-data-entry-anchors.md)): a key value with `_` resolved to its own record, a `%2F` in a value never reading it, the resolver's mapping (1 of its 15 mutations); error answers ([ADR 0050](adr/0050-error-answers.md)): no answer built from an exception's text in `web_server/src`, `web_db` on a failing database and a failure while choosing the link answered with a fixed text, the exception and its traceback in the log (6 of its 16 mutations); the records' database down ([ADR 0051](adr/0051-records-unavailable.md)): 503 with `Retry-After` and the fixed text, the page that asks to try again and not *no information registered*, a linkset, HEAD, a serialised key without a search, the database failing during the binary search and during the scan, an item page's button, an invalid code still 400, the answers back with the database (10 of its 12 mutations); one time budget for a request's database reads ([ADR 0052](adr/0052-database-time-budget.md)): 5 s by default, the setting in milliseconds, values refused, the budget around the whole application, with the real PyMongo client and no database a 503 within the budget as JSON and as the page, the next request too, the budget in the log, an invalid setting warned about (10 mutations) |
| `resolver/test_epc_binary.py` | 167 | EPC binary decoder: EPCB examples, every vector of TDS 2.3 annex E.3 (`eh` and `ex`), +AIDC data, `++` hostnames, refusals, RE3, TDT artefacts against their schema; 800 random EPCs against `epc-tds` when `EPC_TDS` is set (166 without; no 12-digit company prefix for SGLN, GRAI, GDTI, which it decodes one digit too long); SGLN, GRAI, GDTI and SGCN of a 12-digit company prefix against the standard (item 9.10) |
| `resolver/test_gs1_suite.py` | 332 | GS1's resolver test suite, its JavaScript unchanged in Chromium, against the web server code over HTTP; a Python version of its `tester.php`; eleven scenarios (also the item's page as the default target, and another name of the installation, listed in `FQDN_ALIASES`, ADR 0039); needs `GS1_RESOLVER_TESTSUITE` and `AJV_DIST` (skipped without) |
| `resolver/test_data_entry_api.py` | 258 | token on every protected operation; registration rules of §2.5.9 and informative qualifiers; `POST /new` on a record that exists merging its links; a list of a key's records written whole (a record sent twice merged); `PUT` and a `DELETE` of links for a record the key does not have (404, nothing changed); 400 for a body that is not JSON or not an object, for a record without a link of its default link type and for a `DELETE` whose body names no link (nothing changed); the record-level delete of ADR 0023 (one record removed, the others kept, in one conditional write; 404, 400 for malformed bodies, a document changed in between read again, 409 when it keeps changing; the database layer on mongomock); every write conditional (ADR 0027: `PUT`, `POST /new` and a `DELETE` of links racing another writer read again with both changes kept, two writers creating one key, 409 with nothing written when the key keeps changing, a list stopping at the item not written, a failed write no longer answered 200, the default link type in the filter, no unconditional replace left; 7 of its 8 mutations); values checked by the GS1 Barcode Syntax Engine (check digits, lengths, character sets, also of informative qualifiers; brackets in a value; templates left out; a list refused whole; `PUT`; no engine, no check); the browser's rules (ADR 0038): the Swagger UI's policy and the other answers', the Swagger UI in Chromium with nothing refused; 3 of the 23 mutations of ADR 0038, all caught; the target rule ([ADR 0048](adr/0048-data-entry-target-rule.md)): 18 targets refused by `POST /new` naming the link and the reason, a list refused whole, a v2 `targetUrl`, four accepted forms, `PUT` refusing a new target, a target the key already holds accepted by `PUT`, `POST /new` and `POST /validate` but not on another key, 47 addresses refused as the portal refuses them (14 mutations, all caught); anchors ([ADR 0049](adr/0049-data-entry-anchors.md)): 12 malformed anchors refused by `POST /new`, no anchor, a v2 key with a slash refused and a valid one accepted, a list refused whole, `POST /validate`, the primary keys the portal's, a value with `_` stored, read, listed and changed under its own anchor, paths whose AI part has `_` and paths with more segments refused, ids and anchors one to one, documents of other shapes listed and removable but never written again, the database layer's ids on mongomock (12 of its 15 mutations); error answers ([ADR 0050](adr/0050-error-answers.md)): no answer built from an exception's text in `data_entry_server/src`, `POST /new`, `PUT` and both `DELETE`s on a failure, a failing write and the route's own `abort()` answered with a fixed text and logged with the traceback, a body neither an object nor a list not repeated, the database layer on a failing database (six operations, an invalid id, a duplicate key) (8 of its 16 mutations); a record's revision ([ADR 0058](adr/0058-record-revision.md)): the data entry API's and the portal's functions equal, what it covers, the headers read as written; `If-Match` and `If-None-Match` on `PUT`, `POST /new` (a list stopping at the key that holds a record), a `DELETE` of links and the record-level delete: 412 with nothing written and the current revision, the new revision answered; another writer on the same record between the read and the write refused, on another record of the key written (3 of its 16 mutations); a link type outside printable ASCII refused and a target with a character IDNA drops refused by both rules (findings F-041, F-042) |
| `resolver/test_data_entry_bodies.py` | 11 | malformed request bodies sent to the data entry API ([ADR 0067](adr/0067-data-entry-request-bodies.md), finding F-023): bodies that are not JSON or not objects on every write route; each field of `bodies.py` of another kind named; the sweep of every place of every route's valid body by 18 values, never 500 and every refusal saying why; a removal and a target keeping their own refusals; a Resolver CE v2 entry with two languages for one link |
| `resolver/test_mock_parity.py` | 88 | the portal's stand-in for the data entry API against the real one (item 9.1): the same calls in the portal's order (`POST /new`, also on a record that exists and with a list of a key's records, `PUT` merging, the shared default, informative qualifiers, `DELETE` of links, both 404 for a record the key does not have, both 400 for a `DELETE` whose body names no link, the record-level delete (ADR 0023: 200, 404, 400, the last record taking the document), `GET`, `/summary?links=true`, links of type `gs1:defaultLink`: the item's page and explicit default links) give the same records; the real API returns `gs1:defaultLink` links (bug B1); malformed anchors and a path whose AI part has `_` answered 400 by both (ADR 0049; 2 of its 15 mutations). 2 of the 24 mutations of item 9.1, all caught; `If-Match` and `If-None-Match` against the portal's revision of each one's `GET`: both write and answer the same revision, both refuse a stale one with 412 (ADR 0058; 1 of its 16 mutations); `validFrom` in a link's identity (ADR 0077 §4.1): two versions kept, a `PUT` updating the version it names, `removeLinks` and a `DELETE` removing it (1 of its 29 mutations); a record's `switchedOff` and `recall` kept by a `POST`, left by a `PUT` that does not name them, removed by `null`, in the summary and the revision, and a batch's record holding a notice only (ADR 0078; 2 of its 35 mutations) |
| `resolver/test_domains_resolver.py` | 62 | organisations' own domains in the resolver ([ADR 0009](adr/0009-tenant-domains.md)): a domain with a stem resolving its organisation's codes (also a batch with `%2F`, the raw URI stripped), refusing others with 404 and without their link types or linkset, the description file's `resolverRoot`; the anchors, `Link` header, JSON-LD `@id` and `resolverRoot` on the name requested (a domain's stem, another name listed in `FQDN_ALIASES`, none, a header that is not a host name); names nobody listed, an unverified and a redirecting domain answered with `FQDN` everywhere a name is written, `Resolution-Anchor` included, the list's parsing, the host's site redirecting to `$server_name` ([ADR 0039](adr/0039-known-public-names.md): 7 of its 9 mutations, all caught); a domain without a stem; `X-Forwarded-Host`, `Host`, ports, capitals, several hosts; the operator's domain; hosts that are not registered domains, pending ones, redirecting ones; the cache, a database that cannot be read; the proxy's header |
| `resolver/test_forwarding_resolver.py` | 32 | forwarding in the resolver ([ADR 0018](adr/0018-forwarding.md)): the resolver of last resort (off by default and when switched off; on with GS1's address or the operator's, the path, the query string and a '/' in a value kept, a GTIN-13; a compressed link sent uncompressed; a linkset request and HEAD; never a known key, a missing link type or an invalid request; the request log's `fallback` and the destination's host); prefix rules (every key of the prefix even when registered, the path kept or a fixed address, the longest prefix, a disabled rule ignored, GTIN-13, SSCC and GLN, an invalid request still 400, an organisation's own domain limited to its keys; `forwarded`); both together; the settings read again after the cache and kept when the database fails; the records' database down ([ADR 0051](adr/0051-records-unavailable.md)): a registered code, an unknown one and a compressed link answered 503 and never sent to the last resort, outcome `error`, a prefix rule still forwarding, an unknown code sent again once the database is back. 10 of the 32 mutations of ADR 0018 and 7 of the 12 of ADR 0051, all caught |
| `resolver/test_link_dates.py` | 66 | validity dates on links ([ADR 0077](adr/0077-link-validity-dates.md), first delivery), the real data entry application writing into a dictionary and the real web server resolving from it: `validFrom` and `validUntil` kept and given back, refused in six other forms, as a number, out of order or overlapping another link of the same type, languages and context (an undated one included), accepted when versions meet and in another language, null for none; `validFrom` in a link's identity (a `PUT` updating the version it names, adding one that overlaps refused with nothing written, `removeLinks` and a `DELETE` removing the version they name, none naming the link without a start); the resolver: `link_state()` at the instants of the change, the next version answering, an ended campaign 404 `noLink` (never 410) with the page saying the content is no longer available in the reader's language and without a date, a scheduled link 404, a choice without the ended link, the walk-up and the strict mode past a batch's ended links, the default link replaced by the first current link of its type, a key whose links all ended still known (not sent to the resolver of last resort) and its linkset 404, the linkset and the item's page without the links set aside and without any date (GS1's schema), the request log's `dt` (`ended`, `scheduled`, `ended` first, none when a version is replaced at the same level). 25 of its 29 mutations, all caught after two checks were added; one more found a redundant check, removed |
| `resolver/test_recalls_resolver.py` | 92 | records switched off and recalls ([ADR 0078](adr/0078-records-switched-off-and-recalls.md), first delivery), the real data entry application writing into a dictionary and the real web server resolving from it: `switchedOff` and `recall` kept, refused in another form, a recall only on the key's or a batch's record and only with a notice without an end (the notice's end or removal refused while it lasts), a batch's record without a default link, the revision and the summary; a record switched off keeping its safety-critical links (a plain scan `404` with `dt` `off` and the page *no longer offered* listing the links kept, a batch walking up, the linkset and the item's page, a safety-critical default link type); a recall's notice answering a plain scan and `gs1:recallStatus` of everything it covers (a batch's own link, any case, the strict mode, a serial number, the most specific recall, the language, a choice without one), other link types as usual, the item's page's banner and button, a recall ended or not yet started; `rc` |
| `resolver/test_strict_resolver.py` | 40 | the strict mode for safety-critical link types in the resolver ([ADR 0022](adr/0022-answering-level.md) §2.4): off by default (the walk-up); on for an organisation: a batch or a serial alone without its own link of the five types withheld (404, `Resolution-Match: withheld`, no `Location`, the request log's `withheld`), a batch value in another case, the URI form of a type, a variant's record not naming the batch; the batch's or unit's own record answers, a serial within a batch answered by the batch's record; another link type, the default link, the product without batch, the linkset and a type nobody registered unchanged; HEAD; the operator's keys and another organisation (the longest prefix) not affected; the browser's page (its title naming the batch and the type, the notice, the product's links, the visitor's language); the operator's scope; the setting read again after the cache and kept when the database fails. 8 mutations, all caught; a safety-critical type in another case withheld too (finding F-039) |
| `resolver/test_settings_age.py` | 38 | the age of the portal's settings in the resolver ([ADR 0053](adr/0053-settings-age.md), finding F-033): `RESOLVER_SETTINGS_MAX_AGE_S` (900 s; 60 to 86,400; a warning for another value); forwarding through Flask's test client within and past the limit (no prefix rule, no resolver of last resort), one error line and one information line, the database back; the age counted from the last good read and from the start; brands and appearance dropped; domains, strict mode and retention kept; the heartbeat's `settings` over the six caches |
| `resolver/test_language_resolver.py` | 33 | a language or market not served ([ADR 0028](adr/0028-language-fallback.md)): `Resolution-Fallback` (`language`, `context`, both) on a 307 or 300 for an app, exposed to other origins; a language served by a shorter tag or accepted at a lower weight, `*` and no `Accept-Language` without the header; links without a language or context serve everyone; a plain scan judged on the default link's own languages; the linkset unchanged; a browser asking one of the five safety-critical types receives the page of a choice (300) with every link of the type, the notice in its language (Portuguese, Arabic) naming the type or the market, the request log's `choice`; a language served, other link types, a plain scan of a key whose default type is not safety-critical and a leaflet without a language keep the redirect; a plain scan of a key whose default type is the leaflet gets the choice; `unserved()`. 10 mutations, all caught; the choice for a safety-critical type written in another case (finding F-039) |
| `resolver/test_landing.py` | 126 | the item's page in the resolver ([ADR 0011](adr/0011-item-page.md)): a scan of a record whose default is its page redirected there (a batch to its own), JSON clients and the linkset unchanged; the page (logged as a follow-up), its title, the brand of the longest prefix (name escaped, colours, text colour by contrast, the logo served by the resolver), a button per link with its icon, each link type once in the visitor's best language (marked when not the page's; Spanish then French, none the visitor reads), the brand's logo as favicon, levels, the readable code, JSON-LD, nothing from other sites; each record's own choice (the product's page, a batch's own target, a batch without a record reaching the product's page); automated clients' views and clicks logged as plain answers; `/_click` (302, `no-store`, the click's event) and its refusals (another type, positions, levels, paths, another domain), never a target from the request; a domain's stem kept; logos; Verified by GS1 (on, off, a brand's switch, GTIN, GLN, not an SSCC, never in the linkset); the cache and a database that cannot be read; the installation's appearance ([ADR 0019](adr/0019-appearance.md): the original, then the operator's title, embedded logo and colours on the item's page, an error page and the readable linkset, never in JSON nor the description file, the operator's icon as an error page's favicon and as `/favicon.ico` while the item's page keeps its brand's, a title escaped and a value that is not a colour ignored, the original again once removed). 20 of the 41 mutations of the item's page, 5 of the 24 of item 9.1 and 6 of the 42 of ADR 0019, all caught; the browser's rules (ADR 0038): a nonce per answer on every inline element of the item's page, a linkset page and the error pages, a value's element left as text, no fonts on the item's page, `nosniff` and the referrer policy, nothing allowed on the other answers, the pages in Chromium with nothing refused; 10 of the 23 mutations of ADR 0038, all caught |
| `resolver/test_structured_data.py` | 40 | the item's page's structured data in the GS1 Web Vocabulary ([ADR 0080](adr/0080-structured-data-web-vocabulary.md)), the portal's branding, tenants and settings in mongomock: a GTIN's page with two JSON-LD blocks (the linkset's, then the product's), its context written in it, its `@id` the linkset's (also on another name of the resolver), the GTIN in 14 digits (8, 12 and 13 digits padded), a batch (decoded) and a serial, the page's title as the name (none without a description), a value that cannot close the element, the prefix's brand (never the installation's, none without a name); the brand owner only when published (the organisation's, the operator's on the keys no organisation holds), each field as ADR 0080 §3 says, nothing more, no language tag, the same in every language; not for a GLN, nor in the linkset asked as JSON-LD; every class and property against `gs1voc-terms.json` (the vocabulary 1.19: class, property, domain, range, literal or node), the check itself failing on an unknown property and on a literal where a node is due. 28 mutations, all caught |
| `resolver/test_answer_parity.py` | 17 | the answer map against the resolver's own code ([ADR 0082](adr/0082-answer-map.md) §8): records authored with the real data entry code (language variants, a batch with its own leaflet, a serial record, a product and a batch recalled — one recall not started yet —, a record switched off, links ended and not started, the item's page as explicit default, a template batch), a serial record outranking a variant and batch's, a link in no language in particular, read back in the v3 format; every line of every record's map, strict mode on and off (222 requests), asked of `web_logic.read_document()`: the same status, link, choice, level, match, recall, language not served, outcome and dates; one request of each rule; the comparison seeing a mirror that differs. With `test_answer_map.py`, 26 mutations of `answers.py`: 18 caught at once, 5 after checks or records were added (a language not served, no `Accept-Language`, another batch from the code's own record, a serial number's record outranking a batch's: rule 4 and its match), 2 equivalent (the second at which a link ends; the default link is the first of its type, so it heads any pool it is in), 1 a dead branch then removed |
| `resolver/test_fuzz_paths.py` | 11 | fuzzing of the resolver's paths ([ADR 0071](adr/0071-adversarial-verification.md), threat model §10.3): requests from GS1 Digital Link's grammar, bent — keys as registered or bent (a GTIN-13, a wrong check digit, encoded digits, bytes that are not UTF-8), qualifiers in every order, values of character sets 82 and 39 percent-encoded in every way, too long, empty or with characters outside the sets, doubled and encoded slashes, compressed and EPC forms, query strings, `Accept`, `Accept-Language` and the public name — sent as the proxy sends them (`RAW_URI`, `Host` the upstream's, `X-Forwarded-Host`), to the resolver in process with the real syntax engine and records of five keys, each on a host of its own; never a 500, a redirect only to a target of the key asked for with the query string, the most specific level that applies answering, no other key's data, no unknown or internal name, the same answer twice, bounded time and reads; repeated slashes answered as single ones (finding F-034). `FUZZ_SEED` (20261204) and `FUZZ_CASES` (3,000, about 7 s) choose the run, `FUZZ_ONLY` replays a case. 8 mutations (the walk-up's order, a template value unencoded, the query string dropped, a qualifier not compared, a 500 on a key, the repeated slashes, the request's host written, another key's document), all caught |
| `resolver/test_validators_compared.py` | 8 | the three validators compared ([ADR 0071](adr/0071-adversarial-verification.md) §6): 2,500 seeded cases over the sixteen keys, valid or bent, with qualifiers the key accepts or not (the generator of `fuzz_gs1.py`, shared with the fuzzer), given to the portal's `gs1.normalise_key`/`normalise_qualifiers`/`split_informative`, the data entry API's `registration_problem`/`target_problem`/`value_problem` and the resolver through Flask's test client: what the portal accepts is stored and resolved, what the data entry API stores is resolved, the resolver accepts a GS1 Digital Link exactly when the engine accepts it whole, every other difference one of `EXPECTED` with its reason and each still met; the engine in the process (the data entry API's stand-in) compared with the toolkit's script on a sample (needs `GS1_SYNTAX_ENGINE_DIR`, `GS1_SYNTAX_ENGINE` and `node`) |
| `resolver/test_request_log.py` | 146 | the log of resolver requests ([ADR 0006](adr/0006-resolver-request-log.md); the preference not served, `ns`, [ADR 0028](adr/0028-language-fallback.md) §6) through Flask's test client into mongomock: every field of a redirect's event, levels, unit qualifiers kept as AIs only, every outcome (unknown code, missing link type, choice, linkset, invalid request, probe, compressed link, `?compress`, EPC binary string), HEAD, languages, what is never stored (address, User-Agent, full referrer, values of data attributes and serial numbers), routes not logged, answers unchanged, the country header, retention and the switch, indexes, device classes, and that a database that does not answer or fails never holds a request up (events lost and counted, batches of 500); browser families, the approximate location from a GeoIP database written by `mmdb-writer` (the address never kept, private addresses never looked up, the address header, the country header, a newer, broken or missing file) and the retention the portal sets per organisation (ADR 0006 §8); the city's position rounded to a tenth of a degree, dropped with the city when the country header disagrees (ADR 0006 §10). 11 of the 27 mutations of item 9.5 and 3 of the 12 of the map, all caught Automated clients' requests and those without a key counted per quarter of an hour, not stored, their counts adding up per group, with the retention's expiry and their indexes (ADR 0006 §11): 7 of its 20 mutations, all caught. A path whose first segment is no primary key counted as one without a key, a primary key with a wrong value still stored, the primary keys those of the dictionary (§12): 1 of the 7 mutations of §12 and §13, caught; the probes answered 400 by the real syntax check, `/heartbeat` 200 |
| `portal/test_dictionary.py` | 30 | the GS1 rules from the dictionary (ADR 0003): `gs1_dictionary.json` exactly what the pinned release's dictionary gives, the parser, keys, shapes, order and formats built from it with the portal's exceptions, a longer format or a new key handled with no code, an unknown linter or shape stopping the build, the rules sent to the browser, AIs (7041) and (8040)–(8043) and their Portuguese names, the comparison of the weekly issue |
| `portal/test_engine_messages.py` | 26 | the engine's messages (ADR 0003): `engine_messages.json` exactly what the pinned release's sources give, both languages of every message with the same parameters (the English one the engine's text), every message and linter's message recognised as itself, the portal's refusals carrying the message, the comparison of the weekly issue |
| `portal/test_keys.py` | 138 | keys and qualifiers, compared with the GS1 Syntax Engine |
| `portal/test_governance.py` | 35 | roles, prefixes, users, history, audit |
| `portal/test_sheet.py` | 59 | spreadsheets, limits per format; what a file holds once read ([ADR 0032](adr/0032-spreadsheet-reading-limits.md)): reading stopped at the first row past the limit, 64 columns, blank rows as one shared list with the row numbers kept, rows past Excel's last row, an XLSX that unpacks into more than 32 MB, bzip2 parts. 16 mutations, all caught |
| `portal/test_special_chars.py` | 58 | special characters; names of no account typed at sign-in never stored (ADR 0031) |
| `portal/test_data_attributes.py` | 86 | data attributes, decimal families, QR options (needs `GS1_SYNTAX_ENGINE_DIR`) |
| `portal/test_linkcheck.py` | 41 | link checker, SSRF guard; the daily budget ([ADR 0060](adr/0060-link-check-budget.md): counting, refusals with what is left, other organisations, the next day, 0, a database that cannot be written); [ADR 0029](adr/0029-outbound-requests.md): `http://` reported without a request (`linkcheck.insecureAddress`), user information invalid, internal addresses in IPv4 and IPv6 forms refused, a rebinding name never reaching the local server, at most 2 requests to one host at once while two hosts run side by side, a stop leaving the rest unrequested |
| `portal/test_outbound.py` | 55 | requests to addresses users choose ([ADR 0029](adr/0029-outbound-requests.md)): which addresses are global (IPv4-mapped, 6to4, NAT64 included); a name resolved once and every address checked; addresses refused before any request; DNS rebinding (the address checked dialled, never the next answer); Host, SNI and the certificate's check on the name over a local HTTPS server; a certificate for another name refused; no redirect followed; the next address tried, three at most; no proxy from the environment; single sign-on's requests and the domain check through it. 14 mutations, all caught |
| `portal/test_portal_config.py` | 15 | the first user never created with the example password outside development ([ADR 0062](adr/0062-example-secrets-watched.md)); configuration and start-up, session limits |
| `portal/test_session.py` | 110 | session limits (15 s idle in the test): server rules, the server-side session records of [ADR 0034](adr/0034-session-records.md) (finding F-016: a copied cookie refused after sign-out, a password change — this browser kept under a new id —, a reset, an account or organisation disabled and enabled again, an account removed; only the id's SHA-256 stored; renewal at most once per interval, capped at the absolute limit; a record of another user or a cookie without an id refused; 17 mutations, all caught), the list of one's sessions of [ADR 0066](adr/0066-list-of-sessions.md) (browser and system from the User-Agent, never the User-Agent itself; this browser first; named by part of the digest; another session ended, every other one ended, this browser's refused, nobody else's listed or ended, malformed names and patterns refused, the journal; the Options dialog in Chromium, in both languages; 12 of its 14 mutations caught, the other two a guard the route repeats and an equivalent change), the throttle and audit trail on the address the proxy set (not a forged first `X-Forwarded-For` address), the sign-in delay per user name and address with no lock by user name alone (F-005), warning, renewal on use, other tabs, absolute limit, both languages; community notice in the footer (about two minutes); failed sign-ins naming no account counted per hour, never journalled one by one, at most 10 addresses, one journal event per finished hour by the housekeeping (once, given back when the journal fails, sealed, counted by the overview; ADR 0031): 7 of its 27 mutations, all caught |
| `portal/test_second_factor_e2e.py` | 18 | the second factor in Chromium ([ADR 0072](adr/0072-second-factor.md)): a server administrator taken to a set-up that cannot be cancelled or closed (Escape too), the QR code and the key, a wrong and a right code, the recovery codes shown once, the Options; the sign-in's second step with a wrong code and a recovery code, the portal saying how many remain; the Organisation page's Security tab and who has not set it up; the users list's state; an organisation's editor asked to set it up; an administrator's reset |
| `portal/test_breached.py` | 22 | passwords found in breaches ([ADR 0076](adr/0076-breached-passwords-and-api-key-addresses.md) §2): the list kept with the portal (tens of thousands of passwords of 12+ characters, lower case, sorted, once each; compressed without a time stamp; letter case ignored; the image carries it; the tests' own passwords absent); a breached password refused in a password change, a recovery link (kept usable) and an invitation, `create_user.py` and the first administrator from `.env`; a correct one at sign-in: signed in, `mustChange` with the reason `breached`, `GET /config`'s `mustChangeReason`, other calls refused, journalled once, a new breached password refused, cleared by a password of one's own; a temporary password without the reason. 14 mutations with `test_portal_e2e.py`, all caught but one equivalent, then removed (the reason given only while a change is due) |
| `portal/test_api_addresses.py` | 24 | the addresses an API key may be used from ([ADR 0076](adr/0076-breached-passwords-and-api-key-addresses.md) §3): the list cleaned (addresses and networks of both families as networks, once each, in order; a text split; a value that is neither, `0.0.0.0/0` and `::/0`, more than 20 refused); `allowed()` (in a network, outside, IPv6, IPv4 written as IPv6, unreadable, no list); a key created with addresses (a refused one: nothing created; kept, shown, journalled with their count) and one without (no field); calls of the tenant API from another address refused (403 `api.addressNotAllowed`) before the rate, from a named address or network answered, the proxy's last address used, not the client's first; an unknown key still 401; changed later by the scope's administrator only (editors, another organisation, a refused list leaves it, journalled with the counts, followed at once, emptied to any), a revoked key refused. 17 mutations with `test_api_e2e.py`, all caught (one after a check of the creation form was added) |
| `portal/test_store.py` | 111 | the portal's database layer (`linkcheck_budget`'s TTL included): the journal's own database and its move, retention and sealing by `db_init.py` (ADR 0026 §2.5.2); connection settings, indexes, the shared lock (also between two administrators at once), users, record metadata, journal and its retention, its hash chains (ADR 0026: seals, every kind of tampering, racing writers, events sealed at the upgrade, receipts, keys, the daily checkpoint; 16 of the 25 mutations, all caught after one check was added), sign-in throttle and its progressive delay, migration of the old files (also interrupted and resumed) |
| `portal/test_tenants.py` | 113 | tenants ([ADR 0002](adr/0002-tenants.md)): an installation without tenants unchanged; tenants and their prefixes (names, overlaps, redundancy, operator users in the way); the operator's records and users; tenant administrators and their users; e-mail addresses, unique per organisation; another organisation's names and addresses (ADR 0036: refusals of taken names limited and journalled); records, history, record list, export and imports per tenant, and the worker's check before each record; prefixes moving between owners; the audit trail per tenant and its CSV; support access, each opening told to the tenant's administrators in every language ([ADR 0068](adr/0068-support-access-tells-organisations.md): 8 mutations, all caught); disabled and removed tenants; link check results per scope; ownership by key type; other organisations' names tried (ADR 0036: the 15-minute limit, the daily limit from the audit trail and its wait in hours, the settings); the command line; the messages of both languages (same keys, every key of the page and every message code of the server translated) |
| `portal/test_mail.py` | 142 | e-mail ([ADR 0004](adr/0004-e-mail.md)) against an SMTP relay of the test's own (`fake_smtp.py`: STARTTLS or TLS with a throwaway certificate, authentication, refusals on demand): settings that do not fit, sending with STARTTLS and TLS, headers and the HTML alternative, temporary and permanent failures, credentials never sent without encryption, the test command; the texts of both languages; single-use links (hash only, once, replaced, expired, purged); `notBefore` and `defer()`; with mail off nothing changes; invitations, password recovery (the same answer and time for every input, limits, who gets nothing, a link to each account of an address used in two organisations), resets by an administrator, security notices, preferences, notices of finished jobs; retries, failures, a message skipped for an account disabled meanwhile, no address in the journal; invitations of names already taken counted like any creation (ADR 0036), nothing sent; every message code translated. Every protection mutation-checked |
| `portal/test_api.py` | 92 | the tenant API and its keys ([ADR 0005](adr/0005-tenant-api.md)): keys created, listed and revoked only in the administrator's own scope (also during support access), the rules of a key (name, scopes, days, prefixes, 20 active), the full key once and only its hash stored, the creator told by e-mail; authentication (missing, wrong, revoked, expired, disabled organisation), sessions and keys kept apart; records listed in pages, read, written (GS1 rules, another owner's record refused, no CORS), deleted; labels; scopes, a key's prefixes, the operator's keys; the journal (`api:<id>`); the request limit and the last use; the expiry notice and the worker's housekeeping; the OpenAPI description against the routes and the answers; both languages. Every protection mutation-checked |
| `portal/test_datamatrix.py` | 69 | Data Matrix and scanning environments ([ADR 0010 §7](adr/0010-label-studio.md), item 9.3): a GS1 DataMatrix read back by zxing-cpp as `]d2` with its element string (FNC1 first and after the batch), square even where a rectangle is smaller; a Data Matrix with the URI as `]d1`; the QR code unchanged; data too long refused; SVG, PDF and zip naming the symbol and its data; each environment's ranges, symbols and sizes (with an EAN/UPC beside, a narrower linear range limiting them and setting its X); refusals; the HRI as text (Liberation Sans, OCR-B) or outlines, the modules the same; the portal's and the tenant API's options, headers, file names and refusals with the sizes allowed; `/config`; both languages; the OpenAPI description. 16 of the 22 mutations, all caught. Release 26.0 of the General Specifications (§7.6): each table's ranges and sizes, the QR code only where a table names one, the environments of each key and its default, an SSCC and a GLN drawn at their tables' targets, an environment of other keys refused with the key's. 8 of the 11 mutations of §7.6, all caught. The EAN/UPC's own size (§7.7): its sizes by its range alone, a 2D symbol at 200 % beside an EAN-13 at 100 % (both read back), its bars and the zip's README (percentage and magnification), refusals, `linearsize` through the portal (unused without `linear`) and `/config`'s `linearSizes`. 9 of the 16 mutations of §7.7, all caught; an attribute holding a parenthesis stays one value in the GS1 DataMatrix (finding F-040) |
| `portal/test_link_types.py` | 23 | every link type and language (item 9.4): `gs1_link_types.json` checked against the GS1 Web Vocabulary (`GS1_WEB_VOCABULARY`, pinned in the CI setup), only stable types, not the resolver's default ones; each grouped, every group in every key type's order, the order by key type; Portuguese default titles; the titles given before still the portal's; names in both languages; `/config`; a record with new types and their default titles by language; any well-formed language, a malformed one and a deprecated type refused; a spreadsheet with a new type. 9 of the 15 mutations, all caught |
| `portal/test_i18n.py` | 76 | every text in every language ([ADR 0014](adr/0014-interface-languages.md)): the twelve languages everywhere (portal, e-mails, the resolver's pages, the home page), each named in itself, Arabic right to left; every catalogue against the English (and the check itself finding a missing, empty, unknown or re-placeholdered message and a link type without its explanation), the e-mails, the pages and the item's page, the home page, every link type named; the catalogues served to anyone and nothing else; the resolver's language from `Accept-Language` and the cookie, Turkish among them; the resolver's language menu with the Latin alphabet's names first; pages in Japanese and Arabic. 6 of the 13 mutations of item 9.7, caught but for one equivalent, and 5 of the 12 of session 17's languages |
| `portal/test_admin_nav.py` | 42 | administration and navigation ([ADR 0013](adr/0013-administration-and-navigation.md), item 9.2): an organisation's page (prefixes, users without secrets, domains, brands, single sign-on, API keys, alerts; an organisation's administrator always their own, a server administrator any and the operator's, support access the one in support, editors refused, an unknown organisation 404); a refused prefix named; the account's organisation with its prefixes; the alert history (recorded once, closed as `ok` or `unknown`, a new entry later; an organisation's administrator their spikes only, a server administrator everything, by organisation, the installation's own, kind, dates inclusive; refusals); the overview by organisation (its figures equal to its administrators', the operator's, an unknown one refused, ignored for others), Operation for server administrators only, the lines moved to record quality, the export filtered; every new text in both languages; no `confirm()` left. 12 of the 24 mutations of item 9.2, all caught |
| `portal/test_overview.py` | 71 | the overview ([ADR 0007](adr/0007-overview-indicators.md)): the period and the previous one (a period refused), usage before and after the worker counted (past days from the aggregates, today from the raw events, the same figures either way), per day, the most scanned codes, shares, quality (a compressed link's answer counted as answered), unknown and noLink codes with whether the key has records; record quality (no key record, keys nobody scanned); operation; each scope (an organisation, a user's prefixes, the operator, the whole installation, its scans, shares and quality those of GS1 codes and its requests without a GS1 code apart, also in its export (ADR 0006 §14), but only codes in the lists, support access); 7 and 90 days; governance (changes by kind and user, within an administrator's prefixes; users; API keys expiring); `/v1/stats` and its scope, a key's prefixes; the exports (sheet names, labels, protected cells, the journal, the origin); the resolver or the log unreadable; the texts in both languages, the description, the sign-in's landing. 25 mutations, all caught (7 of ADR 0006 §14) |
| `portal/test_label.py` | 92 | the label studio ([ADR 0010](adr/0010-label-studio.md)): check digits, the symbol each GTIN takes and refusals, UPC-E's zero suppression, reference module patterns (EAN-13, UPC-A, EAN-8 and UPC-E for every check digit) read back by zxing-cpp when written, EAN-13 for every first digit read back by OpenCV; the default label identical to the previous version's (size and PNG pixels); sizes, the 2 mm text, the PNG's DPI; each symbol beside the QR code at 80, 100 and 200 % read back; bar heights, guard bars, quiet zones, digits; the PDF (structure, cross-references, page size, rectangles, no font, title); the zip; through the portal and the tenant API with refusals. 18 mutations, all caught |
| `portal/test_domains.py` | 112 | organisations' own domains in the portal ([ADR 0009](adr/0009-tenant-domains.md)): who manages which (organisation administrators, the operator's by server administrators who list every domain, support access read only, not editors); names, stems, modes, claims (several organisations, once per scope, the first proved keeps the name, deleted after 7 days, ignored once their time is up; [ADR 0035](adr/0035-domain-claims-and-lapsed-proofs.md)), Punycode, the limit; the DNS proof (refused with the record to add, verified, kept when the record goes, the daily look again); default prefixes (the organisation's, one domain each, the operator's not an organisation's); the address of the preview, the record, labels and the tenant API (default, installation, chosen, refused); the check of both modes (resolver, not the resolver, no answer, private address, a redirect that loses the path) and the real probe's guard; removal; the journal; both languages. 25 mutations with the resolver's, all caught; the certificate's state from the host's report and the server task's last run (ADR 0009 §7). 5 of the 16 mutations of item 9.6, all caught; stems the installation's proxy would give to something else refused, the same words further in accepted (ADR 0045: 4 of its 18 mutations, all caught); lapsed domains (missing 7 days at the daily look: journalled once, administrators told, no longer offered for labels, verified again, taken over by another organisation's proved claim with its host report, a claim of an earlier version unable to take over a domain that has not lapsed) and the upgrade of earlier documents (ADR 0035; 22 of its 32 mutations, all caught); stems saved before the rule refused them removed by the hourly housekeeping, journalled once, labels then without them, an accepted stem and one changed meanwhile left (ADR 0045 §2.7; 7 mutations, all caught) |
| `portal/test_item_page.py` | 89 | the item's page in the portal ([ADR 0011](adr/0011-item-page.md)): who brands which prefixes (an organisation's own or longer, the operator's and `*` by server administrators, not editors, not another organisation's), the rules of a logo (SVG, GIF, not base64, not an image, size, pixels), the colours and the name, a change keeping what it leaves out, the logo's preview and its scope, support access read only, removal, the journal; the editor's option (the page link and its address, read back hidden, the key's own record with its own page, unticked); each record's choice (item 9.1: a batch of a product using its page going to its own target through copies, read back, reordered; a key without the page turned when a batch takes it, its other records unchanged; unticking in such a key; a key holding a record the API would refuse left untouched; a `gs1:defaultLink` of another tool kept as a target); brands owned through their prefix (B2: a prefix moved from the operator, a stale owner ignored and removed) and domains' default prefixes read the same way; spreadsheets (exported as a row, read back as the option; no copies exported; a whole export read back unchanged; a new key's page and a batch's own target in one file); the tenant API (a record's own default type); the link check leaving the pages out; the overview's page views and clicks apart from scans; the Requests filter; both languages. 21 of the 41 mutations of the item's page and 17 of the 24 of item 9.1, all caught |
| `portal/test_titles.py` | 11 | default link titles in the link's language (F21, item 7.3): Portuguese for `pt`, `pt-BR`, `pt-PT`, English otherwise, typed titles kept, the portal's titles shown empty and following a change of language, an old English default on a Portuguese link corrected on saving, the tenant API, every type with a Portuguese title. 4 mutations, all caught |
| `docs/test_docs.py` | 22 | the documents in step (ADR 0016): the README's badges and sentence naming the GS1 Barcode Syntax Engine's release pinned in `docker-compose.yml` and the Dictionary and Tests of `portal/gs1_dictionary.json` (2 mutations, both caught); every feature of `features.md` cites checks, each reference found in the inventory; every program in the inventory, in this table with its count and in `dev-tests/README.md`; the API reference against `openapi.json`; the documentation index (every manual and decision record); the map of the resolution flow ([ADR 0081](adr/0081-resolution-flow-map.md)): every function it cites exists in its module, every step cites checks of the inventory, every route of the resolver and outcome of the request log named, a diagram in each stage that branches (10 mutations, all caught, one after the diagrams' check was made per stage); every relative link of the documents |
| `portal/test_gcp.py` | 79 | GS1's GCP length table with a test table in its format (ADR 0015): the parser (plain with a byte order mark and a comment, gzip, another offset to UTC; 18 refusals — not XML, broken gzip, unclosed, DOCTYPE, root, date, another element, a child of an entry, prefixes and lengths out of range, non-ASCII digits, a prefix twice, empty —, the entry named, too large plain and as a small gzip), the longest match, length 0 and no entry, the counts; one stored document, an older list refused unless confirmed, each process reading a changed list; the company prefix of a GTIN, GLN, SSCC, GRAI and GIAI; an organisation's prefix ok, longer, shorter, not a GCP or unknown; the routes (server administrators only, a form's type and another site refused, support access, 409 for an older list, the journal, `/config`, the lookup); the warnings on the organisation's page and the organisations' list; the EPC's partition (the table, the person's choice first, the prefixes without a table, `epc.notGcp` unless chosen); the command line (load, refusal, `--force`, info); the messages in both languages. 22 mutations of item 9.9, all caught |
| `portal/test_legacy.py` | 60 | Records outside the rules ([ADR 0056](adr/0056-records-outside-the-rules.md); residuals of U-004 and U-003): each anchor problem (a qualifier left in the value, `_`, a check digit, a GTIN-13 as typed, an AI that is not a primary key, other shapes) and each target problem (http, `javascript:`, `data:`, `mailto:`, empty, addresses, private names, a user name, a port, spaces inside and around, no host), value by value; the report's target rule against the data entry API's (`target_rule.py`) on 44 addresses; over the stand-in API: the counts and counts by problem, anchors first and one row per anchor, the target's qualifiers, link type and organisation, the record's page left out, nothing written, no journal event for a look; organisation administrators, the operator's readers, no session and support access refused; another format refused; CSV (BOM, `;`, the browser's labels, every row, formula protection, the journal event `legacy-export`) and Excel (sheet name, bold frozen header, a control character); the first 20 rows on the screen, every row in the files; an empty, a clean and an unreachable resolver. 18 mutations, all caught (with `test_legacy_e2e.py` and `test_i18n.py`) |
| `portal/test_privacy.py` | 30 | the privacy notice ([ADR 0017](adr/0017-privacy-notice.md)): no version yet (the operator's name and the days given), the page and its script, style and logo for anyone, the portal's own script still not; the default notice in every language with `{operator}` and `{days}`, the responsibility clause and "as is" in English and Portuguese; publishing only by a server administrator (not without signing in, not an organisation's administrator), five refusals and the limit named, nothing stored by a refusal; version 1 (line breaks, tabs, the note tidied), the journal, shown to anyone; version 2 in force, the list newest first without texts, version 1 still readable, unknown versions 404, no route to change or delete; two administrators at once (`privacy.conflict`); support access read only; every text in twelve languages and the resolver's footer label. 13 of the 21 mutations, all caught |
| `portal/test_about.py` | 36 | the About page ([ADR 0024](adr/0024-name-and-about.md)): the repository's public address (ssh and scp-like rewritten, `.git` dropped, user names, passwords and tokens removed; local paths, `localhost`, IP addresses, single names, odd schemes and characters refused); `version.json` read back in its four fields only, values of another shape dropped; git on a checkout with a tag and a tokened origin, the build stage's step writing the file, `{}` outside a checkout or without git; `build()` preferring the file, git for a broken file or one without a commit, unknown without both; `GET /portal/api/about` for anyone with its six fields, the operator, the checkout's commit, no secret, read once; the page, its script for anyone, the software's name not replaced by an operator's title, documents at the running commit, no `innerHTML`; the links in the user menu (every role, before Options), on the sign-in page and the home page, none on the resolver's pages; `third_party.json` in step with `Documentation/third-party.md`; the texts of every language. 6 mutations, all caught |
| `portal/test_forwarding.py` | 90 | forwarding in the portal ([ADR 0018](adr/0018-forwarding.md)): the resolver of last resort (off with GS1's address; on without an address, another address trimmed, off with the address kept; eight refusals: http, no host, credentials, spaces, too long, this installation, an organisation's verified domain, a non-boolean), who may (not without signing in, not an organisation's administrator, read only during support access), prefix rules (defaults, the note tidied, ten refusals, an overlap naming the organisations, the list by prefix, switched off, an unknown rule, removed), each change in the journal, the organisations a rule concerns told ([ADR 0046](adr/0046-forwarding-tells-organisations.md): the administrator, not an editor nor another organisation, with the prefix, destination, prefixes covered and time; the event in the organisation's own trail, by the operator, seen in its Audit trail; nothing for a note or a rule that stays off; another destination or mode, switched off, removed while on; rules shorter and longer than its prefix; two organisations; none; both messages in the twelve languages and their category), every setting as the resolver's own reader sees it, the overview's quality counts, the Forwarding group (last resort, top codes, rules and requests by rule) only for a server administrator on the whole installation, the CSV and XLSX exports, the Requests filter. 15 of the 32 mutations of ADR 0018 and the 16 of ADR 0046, all caught |
| `portal/test_strict_mode.py` | 27 | the strict mode in the portal ([ADR 0022](adr/0022-answering-level.md) §2.4): off by default on the organisation's page with the five types; an organisation's administrator switches it on and off (stored as the resolver reads it, with who and when; another organisation's and the operator's: 404); an editor refused; a value not true or false refused (422); a server administrator for any organisation and the operator's scope; an unknown organisation 404; support access read only (403); each change journalled once, labelled in both languages; the list of types and the stored names equal to the resolver's; the outcome `withheld` on the Requests filter, alone and among those not found, and counted apart by the overview. 5 mutations, all caught |
| `portal/test_targets.py` | 124 | target addresses ([ADR 0037](adr/0037-target-addresses.md)): every form refused for every organisation (user information, IPv4 and IPv6 addresses in any form a browser reads, full-width digits and ideographic full stops, localhost, names without a dot, private top-level names, empty labels, percent signs, a port that is not a number) with its code, the target's position and the address, and the public forms accepted (ports, a trailing dot, names outside ASCII, underscores); the editor, the tenant API, imports (each row with its number) and forwarding destinations; the hosts listed per organisation: empty by default, set by an organisation's administrator (cleaned: case, `*.`, a leading dot, Punycode, repeats; stored with who and when; a list or a text), refused names, types and lengths, another organisation's and the operator's 404, editors 403; a host or a name under it saved, look-alikes refused, Punycode equal to its Unicode form, the record's own page exempt and a page-like address elsewhere checked; other organisations' and the operator's keys unaffected; a server administrator for any organisation and the operator's scope; support access read only; each change journalled once. 27 mutations: 25 caught, 2 removed with the redundant code they mutated, and one check made stronger (the page's own 2 in `admin_nav_e2e`); characters IDNA drops refused in a target and a forwarding destination (finding F-041) | Also [ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §2: the list's scope (every link or only the safety-critical ones) and the operator's requirement of a list before safety-critical links are saved, in the editor, imports, the report, support access, never telling another organisation's list.
| `portal/test_malformed.py` | 605 | malformed request bodies ([ADR 0040](adr/0040-request-bodies.md)): every write route of the application's table of routes, as a server administrator, an organisation's administrator, nobody and an API key — bodies that are not one JSON object answered 400 `request.jsonInvalid`, each field of `bodies.FIELDS` of every other kind 422 `request.fieldInvalid` naming its path (rows and the key's record too), a valid body per route with every place replaced by every kind of value and the fields left to the routes never answered 500, query operators where values go refused (F-029), an XLSX export with control characters in its labels, valid, `null` and empty bodies still passing |
| `portal/test_authz_matrix.py` | 384 | the authorisation matrix ([ADR 0071](adr/0071-adversarial-verification.md), threat model §10.2): every rule of `app.url_map` has a row in `ROUTES` and every row a rule; each row names the gates of its route in order (`session`, `editor`, `admin`, `server`, `no-support`; `key` and a scope; `public`; `page`), and every actor's answer is derived from them — two organisations and the operator with readers, editors and administrators, a user limited to one prefix, a temporary password, a disabled account, a server administrator outside and inside support access, API keys of each scope with and without prefixes, nobody: the refused get the gate's code, the admitted never one; every route that takes an organisation's object (record, user, API key, domain, brand, single sign-on scope, link check, import, session, organisation's id, receipt) called with another scope's object, refused or answered without it; nothing of another scope (ids, names, prefixes, records, user names, e-mail addresses, key ids, domains, tokens) in any answer to a confined actor; the portal's database and the stand-in's records unchanged by the whole sweep. 19 mutations (an owner check, a gate, a list's filter, a scope query removed, a route without a row), all caught |
| `portal/test_second_factor.py` | 59 | the second factor at sign-in ([ADR 0072](adr/0072-second-factor.md)): RFC 6238's test vectors, the window of one step each side, each step used once, typed codes, secrets of 160 bits, the otpauth address, the recovery codes and their keyed digests; the secret sealed and a sealed secret copied to another account refused, the pending set-up forgotten after 15 minutes, other writes of the account keeping it, the users list never showing the secret; the sign-in's second step (no session before it, wrong, replayed and expired codes, a password changed meanwhile, five wrong codes, a disabled organisation, a recovery code once, the journal and the messages); the requirement for server administrators and an organisation's or the operator's editors and administrators (only the set-up allowed, single sign-on exempt, readers never), its setting and who has not set it up; new recovery codes, turning it off, an administrator's reset across organisations and in support access, the command line's. 16 mutations of the second factor (14 here, 2 in the browser program), all caught |
| `portal/test_safety_links.py` | 40 | safety-critical links as a class ([ADR 0073](adr/0073-safety-critical-links.md) §2–3): the five types in any case; a change (an address, a link added or removed; not a title, the order, another type); its line; the organisation's administrators told by the editor (created, changed, added, removed, a batch record, a record deleted), not its editors nor other organisations, the server administrators for the operator's codes, a failure to tell never failing the save, the tenant API by its key, an import summarised once per organisation (the first 50 lines); the setting (default daily, another organisation's, invalid, editors, weekly journalled, the operator's, support access); the checks (not at once nor within the first hour, only safety-critical addresses, each once, an organisation that switched them off, a first failure without an alert, the period, the alert after two failures with the records, the tab's data, the scoped alert and its history, the daily reminder, the message when they answer again, weekly, the daily budget, a disabled organisation, one replica at a time). 13 mutations (the type's case, a changed address, the save's and the delete's hooks, the import's summary, the first wait, two failures, the budget, a disabled organisation, the setting's organisation and support checks, the recipients, the tab), all caught |
| `portal/test_recall_walkups.py` | 23 | the daily check of recall walk-ups ([ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §3): a walk-up (a batch answered by the key's record, a batch and variant by the variant's, a serial number by its batch's) and not one (the batch's own record, a serial number's record, no qualifiers); found per scope (the link type in any case and with `gs1:`, a redirect or a choice, the last 24 hours; another link type, an exact answer, the strict mode's 404, older requests, an event without a level, a disabled organisation left out), most requested first; the alert to each scope's administrators and the server administrators for the operator's codes, with the counts and the record that answered; once a day; the Resolution tab's data; the scoped alert, its history and the Alerts screen's kind; the reminder and the message when a day passes without any; no request log or an unreadable one (unknown, no message); the first 20 codes and `(+N)`; one replica at a time, monitoring off, the monitoring task, the category. 18 mutations (the serial number's rule, the link type's case, the choice, the window, the day, a disabled organisation, no log, the more line, the scope, the tab's `noLog`, the reminder, the task, the scoped kind, the Alerts screen's kinds, the page's field, the tab's section, its level text, the filter's options), all caught |
| `portal/test_link_dates_portal.py` | 47 | validity dates on links in the portal ([ADR 0077](adr/0077-link-validity-dates.md), second delivery): the dates read in every form (an offset, a date and time or a date alone in `PORTAL_TIME_ZONE`, the whole day for an end, summer time in Lisbon), six unreadable forms, given back in the same terms and read back to the same instant; `state()`, `coverage_gap()`; the editor's save (dates kept in UTC; 422 `link.validUntilInvalid`, `link.validityOrder`, `link.validityOverlap`, `link.defaultGap` with the first instant uncovered; a batch's default link may end), an end removed cleared, a version whose start changed replaced, `gs1.link_key()`; the warnings `warning.linkEnded` and `warning.safetyEnds` while editing and with the saved record; `GET /config`; the tenant API (offsets in, UTC out, 422 for an unreadable date or one that is not a text); the spreadsheet's columns, Excel date cells, an import, a refused row and the export's round trip; a new end of a safety-critical link counted, told and asked for a reason, not for another link; ended links left out of the scheduled checks and the check of every record. 26 of its 33 mutations, all caught |
| `portal/test_link_dates_e2e.py` | 23 | validity dates in the editor in Chromium (ADR 0077): the dates shown in the time zone (an end at midnight as the day before), the box open when a link has them, the summary, the chips *Scheduled*, *Ends …* and *Ended*, an ended target dimmed and left out of the link check, an end typed and cleared, the warning of a target already ended, an overlapping version refused and the right one saved and read back, the key's own record without a default ahead refused with the instant in the time zone, Portuguese; the warnings (ADR 0077 §7): the records list's filters and the mark *Ends …*, the overview's three tiles, the Requests screen's filter and mark, the Alerts screen's kind (7 of the 26 mutations of the third delivery). 7 of the 33 mutations of the second delivery (and 6 of the server's), all caught |
| `portal/test_link_warnings.py` | 22 | warnings before a link ends ([ADR 0077](adr/0077-link-validity-dates.md) §7, third delivery): `linkdates.summary()` (links ending within 14 days and the first end, ended, ended in the last 14 days, not started; an end exactly 14 days ahead not within them), the records list's `dates`, the overview's `linksEnding`, `linksEnded`, `datesRequests` (people's only, in the scope; the whole installation for a server administrator) and its export; the daily alert per scope (`linkalert.find()`, the soonest first and safety-critical ones marked; each organisation's administrators with their own links, the ends in the time zone, the operator's scope without links, a disabled organisation skipped, once a day, a reminder, resolved when the ends move away, *unknown* when the records cannot be read, off without monitoring), the kind `linkdates`, the two messages. 18 of its 26 mutations (and 1 in `test_mock_parity.py`), all caught after two checks were added |
| `portal/test_switch_off.py` | 30 | records switched off in the portal ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §7, second delivery): `POST /portal/api/record/switch` off and on (the instant in UTC through the data entry API, the key's other records with its own record only when asked, a record already so left alone, its links kept), the journal's version with the detail and the reason, a reader, another organisation, a record that does not exist, `off` missing or not a flag; `GET /record`, the records list, `safetyTypes`; the overview's `recordsOff`, `offRequests` (people's only) and `datesRequests` without them; the Requests filters `off` and `dates`; the tenant API reading and setting `switchedOff`; an editor's save keeping it; the check of every link. 19 of its 27 mutations, all caught |
| `portal/test_switch_off_e2e.py` | 20 | records switched off in the editor and the records list, in Chromium (ADR 0078 §7): no switch for a new record; the dialog (the code, the safety-critical targets kept, what a scan shows, the code's other record checked, Cancel), the record and its batch switched off, the status, the notice in the time zone, the targets set aside dimmed and marked, switching on after a confirmation, a batch's dialog, the records list's filter and mark; Portuguese. 8 of the 27 mutations, all caught |
| `portal/test_recalls_portal.py` | 65 | recalls started from the portal ([ADR 0078](adr/0078-records-switched-off-and-recalls.md) §6, third delivery): `POST /portal/api/record/recall` for the product (the notice from `since`, the earlier recall status link ending then, the other links untouched, the revision) and for a batch without a record (created with the notice only, the key's default type unchanged), ending it (the notice kept), the journal's versions (`recall-started`, `recall-ended`), `recall-started` / `recall-ended` to the administrators instead of `safety-link-changed`; the refusals (already, not in effect, a reader, another organisation, a serial number, the notice's address, language, the installation's requirement and the organisation's list of hosts, a code without records, the product or a batch of a key without its own record, `start` not a flag); a save that would end or remove the notice and a delete refused while it lasts; a batch's record without a default-type link read and saved; the reason, the signature and the approval by a second person (held, `approval.pendingExists`, approved and written then, its author and approver named; the end held too); `GET /record`, the records list, the overview's `recallsProduct`, `recallsBatch`, `recallRequests` (people's only, in the scope), the Requests filter `recall`; the tenant API's `recall`, `POST` and `DELETE /v1/recalls`, an API key that cannot sign. 32 of the 40 mutations (the server's), all caught, three after checks were added |
| `portal/test_recalls_e2e.py` | 25 | recalls in the editor, the records list, the overview and the Requests screen, in Chromium (ADR 0078 §6): no Start a recall… for a new record or a serial number; the dialog (titled, the product and its code, the whole product with its records or one batch, the notice prefilled, what a scan opens, a batch required, a batch with or without a record), a batch's record created, the reason dialog over the recall's, the notice in the time zone with the notice's address, the notice among the targets, a batch under its product's recall, ending after a confirmation, the list's filter and mark, the overview's tiles, the Requests filter and mark; Portuguese. 8 of the 40 mutations (`app.js`), all caught |
| `portal/test_org_details.py` | 48 | an organisation's details ([ADR 0079](adr/0079-organisation-details.md)): `GET /portal/api/organisation`'s `details` (empty, editable, the prefixes, the 249 countries); `PUT /portal/api/organisation/details` saving every field on the tenant and the operator's in the setting `organisation.details`, cleaned; the limits of the texts (length, lines, kind); the GLN (`gs1.normalise_key`, the engine's `check_ai`, within the prefixes, `glnOutside`, `glnOther` for the operator, declared); the country among ISO 3166-1; e-mail, telephone, https website; `published` only when true; a save replacing the whole, `unchanged`; the journal and audit (`organisation-details`, the names of the fields); the editor, another organisation's administrator (404), the server administrator, support access (403 `details.readOnly`), an API key; a prefix taken away |
| `portal/test_org_time_zone.py` | 30 | a time zone per organisation ([ADR 0087](adr/0087-organisation-time-zone.md)): the zones offered (IANA names with their offset, no `Etc/` aliases); the organisation's page (none of its own, the installation's named, editable, the choices) and the operator's (not editable); the route's refusals (an unknown zone, another organisation's, an editor, the operator's codes, support access); a save kept with who and when, journalled in the organisation's trail, the same zone again unchanged; the configuration's zone and the organisation named for its people, the installation's for another organisation's; *Organisations*; an end without a time read at midnight in the organisation's zone by the editor, another organisation's and the operator's in the installation's, a date and time without an offset through the tenant API in the key's organisation's; the spreadsheets' dates written back in the zone; the request log's days kept the installation's; the daily check of links about to end and a deletion's day in the organisation's zone; the archive carrying it, an import setting it and refusing an unknown name; a stored unknown name counting as the installation's; back to the installation's, no stored instant changed. 16 mutations, all caught (one after the stored unknown name was checked) |
| `portal/test_org_details_e2e.py` | 19 | the Details tab in Chromium (ADR 0079; the time zone of ADR 0087): first on the organisation's page, its groups, the GLN's hint, the countries in Portuguese; a GLN outside the prefixes refused, then declared and saved; the journal; a website not over https and a legal name too long refused with the field named; the editor without the page; the operator's page (English, a GLN within an organisation's prefixes refused); support access read only, no Save |
| `portal/test_answer_map.py` | 29 | the answer map in the portal ([ADR 0082](adr/0082-answer-map.md)): `GET /record/answers` for an editor and a reader, another organisation's code and an invalid key refused as `GET /record`, signing in needed; the lines in order (the code, its other language, the record, another batch, a serial number, each type of the record's chain, the leaflet for another batch, the linkset last), the placeholder value, the columns and the records; the code's own record (another batch and a serial number without a record); the answers and the stations (exact, walk-up, a promotion not started: passes with why); the links no line reaches (ended with its date, not started); the strict mode withholding and the product's leaflet then unreached; a batch switched off; a recall in effect; at most twenty lines |
| `portal/test_answer_map_e2e.py` | 14 | the answer map in Chromium (ADR 0082): the button only on a record that exists, the panel (title, lead, chips, a line per kind of request in the SVG, a hollow station and the answering one, English named, the legend, the instant, the links no line reaches), closed and opened again, drawn again after a save, a recall's chip and its answer, English, a phone's list of stations; the browser's rules. 7 mutations of the screen and the route, all caught (one after the hollow station's check was added) |
| `portal/test_data_export.py` | 77 | an organisation's and an account's data exported ([ADR 0085](adr/0085-data-export-and-import.md), delivery 1): who may ask (the organisation's administrators; another organisation's, an editor, nobody signed in refused; a server administrator for any one, as support access: journalled in its trail, told to its administrators), one at a time (409), the journal (`data-export`, `data-export-download`) and the e-mail messages; the worker's archive in `export_files`, 24 hours for the file and 30 days for the row, downloaded by who asked only, 410 after its day (also while MongoDB has not yet removed its chunks); the manifest (format, version, every file's lines, bytes and SHA-256) and every file against its JSON Schema; what each file holds — the organisation's records with their revisions, authorship, users, domain, brand and logo, forwarding rule, single sign-on, key, daily counts, chains and heads — and nothing of another organisation; the seals checked from the archive alone (a changed event, a missing one, a broken link found); no password, hash, second factor, session, token, key, single sign-on secret or proof token in any byte; the reader's refusals (not an archive, no manifest, a later version, a changed file, a missing file); the operator's archive; an account's archive (profile, sessions without ids, own keys, own events without contents). 37 mutations of `datatransfer.py` and the routes, all caught (two after a check was added) |
| `portal/test_data_export_e2e.py` | 17 | the export in Chromium (ADR 0085): the tab *Exportar tudo* last, what goes in and what never leaves, the export prepared by the embedded worker and its row ready with the link and the hours left, the archive downloaded under the organisation's name, *Options → Your data* in Portuguese and English, a server administrator's support access note and mark, the operator's codes, Arabic from right to left; the browser's rules. 6 mutations of the screen, all caught |
| `portal/test_data_import.py` | 82 | an organisation's archive imported ([ADR 0085](adr/0085-data-export-and-import.md) §5, delivery 2): the portal's JSON Schema checker equal to the `jsonschema` library on more than 500 lines of an export, sound and broken; server administrators only (an organisation's administrator refused at every step, nobody signed in, support access 403 `access.serverAdmin`); the file in parts (kept for who sent it, out of order, not base64, a part above 512 kB, past `PORTAL_IMPORT_MAX_MB` with its parts discarded); step 1 (what the archive holds, a new organisation refused while its prefixes are held, the existing one offered, an upload gone); refusals before anything (not a ZIP, a later version, a changed file, an account's archive, a file missing, an unknown file, an entry outside the root or absolute, a ZIP bomb, too many entries, a line with a password hash failing the preview with its file and line); the targets refused (prefixes held, not held by the organisation chosen, an organisation's archive into the operator's codes); into itself: everything identical, nothing written by the preview, the import journalled in the organisation's trail with its reason and origin, the journal kept apart, the file discarded, a preview applied once; a record changed here: differs and named, kept unless replaced, not replaced when changed again after the preview, replaced with the archive's version when asked; another installation (databases emptied): a new organisation possible, its name taken refused, the preview's numbers and what comes after, the organisation made with its prefixes, the import's numbers the preview's, every record as it was (targets, the item's page on this installation, switched off), who made each record kept, users invited or with a password nobody knows, invitations sent, the domain a claim with a new token, the brand and logo byte for byte, the forwarding rule, single sign-on off without a secret, details and strict mode, request counts, no API key; the journal apart: the audit trail's imports, the live import event, the imported events under their origin and filtered, each chain verified, a changed imported event found, another organisation's trail not seeing it; again into the organisation it made: identical; a record refused by the organisation's list of hosts and users refused (a name taken, an invalid name), the import doing what the preview said; records that would write a safety-critical link counted for the notice of healthcare; request counts of a day this installation still counts refused, an imported event older than its category's retention not kept (the number written, which found the import's result counting the archive's events instead); an import's state only for who started it; an administrator disabled before the import runs: stopped, nothing written. 24 mutations of the code, 22 caught; the two left are held by another defence (a disabled administrator's sessions ended, a prefix of another organisation refused by the editor's checks) |
| `portal/test_data_import_e2e.py` | 24 | the import in Chromium (ADR 0085 §5; mock-ups 64 and 65): no Organisations screen for an organisation's administrator; *Importar uma organização…*, step 1 with nothing to preview before a file, the archive checked (origin, organisation, content), a new organisation named and chosen, no existing one; step 2: nothing written, the table of parts, what comes after, no choice to replace, no notice of healthcare without a safety-critical link; step 3: the organisation made, users invited, records here, in the list; the same archive again: the new organisation no longer possible, the existing one previewed identical; the audit trail's origin, the import event, the imported events marked, their chains verified; English; Arabic from right to left; the browser's rules; the import journalled once. 5 mutations of the screen, 4 caught (the empty list of existing organisations shown: cosmetic) |
| `portal/test_account_deletion.py` | 68 | a person deletes their own account ([ADR 0086](adr/0086-account-and-organisation-deletion.md), delivery 1): `PORTAL_DELETION_GRACE_DAYS` read and bounded; what the dialog is told (grace days, the e-mailed link, password or single sign-on, the API keys counted, the last administrators, support access); refusals (the user name typed, a wrong password, an organisation's last administrator, support access, the last server administrator when the other's own deletion is scheduled, a single sign-on sign-in older than 15 minutes) with nothing scheduled or sent; the e-mailed link (purpose `delete`, 24 hours; never usable on the password pages, nor a password link to delete; checked without being used, confirmed once), the stored deletion and its day in the installation's time zone, the sessions ended, the journal's events (`deletion-request` signed, `deletion-scheduled`, `deletion-cancel`, `account-delete` with its counts) and the four messages; a closed account (signs in, every other call 403 `account.closing`, its archive downloadable, asked again: its day), cancelled by the person, by its organisation's administrator (not by another's); without an address closed at once; at the end the housekeeping deleting the accounts due but never the last server administrator, with their sessions, links, throttle entries (another name's kept), archives, jobs not finished, pending changes withdrawn and API keys revoked, the journal keeping their events, the last message sent after the account is gone and an earlier one skipped; an administrator's removal sharing the clean-up but keeping the keys. 20 mutations, 19 caught; the one left is held by another defence (the person's links are removed when the deletion is scheduled) |
| `portal/test_organisation_deletion.py` | 55 | an organisation deleted with its last administrator ([ADR 0086](adr/0086-account-and-organisation-deletion.md), delivery 2): the dialog's counts (people, records, the records kept because their key has a recall in force, domains, API keys) and the records' choices; the refusals (the organisation not chosen, naming it; an unknown records' choice) with nothing asked; the e-mailed link keeping the choice, its check naming the organisation; the closed organisation (not marked disabled; its other people's session records removed and their sign-in refused; the requester on the closed page naming the organisation; its API keys working and records answering; *Organisations* showing the day, the requester and the choice); `organisation-closing` to its other people with an address and the server administrators with the records deleted and kept; the housekeeping queueing one job and leaving the requester to it; a key whose recall started after the list was read left whole; the job deleting the records of keys without a recall, each journalled with the reason *Organisation deleted* by the requester (not the operator), their metadata gone, keys under a recall (a product's, a batch's) whole, another organisation untouched; the tenant, its people, domains, brand, forwarding rule, single sign-on, API keys, request counts, alerts and pending changes removed, others' kept; `tenant-remove` and `account-delete` journalled; the last messages and `organisation-deleted`; cancelled by the person, by a server administrator (not an organisation's administrator), after the job was queued, and a job run before the day deleting nothing; records left to the installation passing to the operator. 17 mutations, all caught (two after checks were added: the recall read again per key, the day checked by the job; one after a direct check of the session records, otherwise held by the per-request block) |
| `portal/test_account_deletion_e2e.py` | 29 | deleting one's own account in Chromium (ADR 0086; mock-ups 66 to 70): *Excluir minha conta* below *Seus dados*; the dialog (what goes and stays, the keys' line hidden without keys, the e-mailed link's button and note, no code without two-step verification); a wrong user name refused in place; the link sent and its e-mail; the sign-in page's link (the account and the days, the token gone from the address) confirmed; the closed account's page alone after signing in (its day, Escape ignored) and *Cancelar a exclusão*; without an address closed at once and the sign-in page saying so; *Usuários* with the day and *Cancelar a exclusão*; the last administrator's dialog with the organisation (its title and counts, what goes, the records' choice, the way to *Usuários* alone when someone else is to be administrator first), the link naming the organisation and the records left to the installation, the closed page naming it, its other people kept out, *Organizações* with the day, the requester and the choice and its *Cancelar a exclusão*; English, and Arabic from right to left |
| `portal/test_reasons.py` | 38 | a reason for change on safety-critical links ([ADR 0075](adr/0075-reason-for-change-and-signature.md) §2): the reason cleaned (spaces, line breaks, control and invisible characters), at most 500 characters and only text; the setting (default off, another organisation's 404, editors 403, invalid, support access, journalled once, the operator's by a server administrator); required for a change of a safety-critical link (added, changed address, removed by a delete) and only then, a reason of spaces none, too long refused, a reason given otherwise kept; the editor with the key's own record; another organisation unaffected; the tenant API's body and `?reason=`; an import (the record that needs one failing, then written with the import's reason, its own event too); the audit trail, its text search and CSV column, the record's history; with approval, asked first, kept by the held change, shown to approvers and written with it; switched off again. 25 mutations (the setting's check, the save's, the delete's, the routes' reasons, the event's field, the approval's, the held change's, the import's three, the cleaning, the length, the output, the search, the CSV, support access, the journal on change, the editor's retry, the History line, the audit line, the tab, the dialog's button), all caught |
| `portal/test_signatures.py` | 50 | an electronic signature on safety-critical links ([ADR 0075](adr/0075-reason-for-change-and-signature.md) §3): the setting (off by default, another organisation's, editors, on or off only, read only in support access, journalled once, the operator's); a signature asked for a change of a safety-critical link and only then (the record, the changes, who signs and whether a code is asked), implying the reason; a wrong, missing or malformed password refused and asked again (never saying which part); the throttle (`auth.locked` after too many wrong ones); two-step verification: the code as well, a wrong code, a recovery code refused and kept, each step once; an account without a password cannot sign; the key's own record signed with its batch; a delete signed in its body, never in the address; the audit trail, its four CSV columns and the History panel; the tenant API refused (403) unless approval is on, when the change is held unsigned and the approver signs (unsigned, a wrong password, an approver without a password, signed); a person's held change keeping its author's signature, written with the approver's after it; an import signed once at its last step (the job never keeping the password), every record and the import's event with the signature; off again. 29 mutations with `test_approvals_e2e.py`, all caught but one equivalent (a recovery code refused before the code's kind is read) |
| `portal/test_approvals.py` | 67 | approval by a second person ([ADR 0073](adr/0073-safety-critical-links.md) §4): the setting (off by default, two people at least, a disabled editor or a reader not counted, read only in support access, the operator's), a change held from the editor, the key's own record with it, a delete, an import and the tenant API (202, `GET /pending/<id>`), one at a time per record, the approval (not by its author, nor in support access, within the approver's prefixes, once even when two approvers race), the conflict when the record changed, a refusal giving it back, the rejection with its reason, the withdrawal, the expiry, the messages, the journal |
| `portal/test_safety_warnings.py` | 67 | the warnings on safety-critical link types ([ADR 0022](adr/0022-answering-level.md) §2.5): `fold()` (case, spaces, `-` `.` `/`, O/0 and I/1), the five types equal to the strict mode's; a batch lacking types the product holds (`warning.walkUp`, the key's own record answering), the product holding them while a batch exists (`warning.productLevel`), none without safety types; before saving (`POST /record/warnings`, nothing written), a batch with its own links without warning, a near duplicate (`lota`, `L0TA`, `LOT-A`, `LOT.A`, `lot-a` beside `LOTA`), not for the record itself, another value or another key; an invalid key and a key outside the organisation without warnings, a reader refused; a serial within a batch warned per level; the strict mode (the product's level withheld, the batch's not, a variant's not); the tenant API's `warnings` and their description in `openapi.json`; the *Resolution* tab's count with the types, not counted in the operator's scope; the import's preview (per record, counted, still created); the texts and the editor's boxes. 9 mutations, all caught; the languages of safety-critical links ([ADR 0028](adr/0028-language-fallback.md)): `warning.languageGap` by the resolver's rule (`serves()`: `pt` serves `pt-BR`, `pt-PT` does not), `warning.noLanguage` for links in `und`, not both for one type, other link types silent, the stored form, the tenant API, `openapi.json`, the import's preview, the editor and the import's lines, six texts. 7 mutations, all caught; a key's records read once ([ADR 0064](adr/0064-import-preview-in-turn.md)): `check()` with `KeyRecords` equal to the earlier reading, in order, for 2 300 random records (every kind of warning among them) and `lacking()` the same; the preview warns on the key's records as the file leaves them; a preview of 1 500 batch records of one key, and the *Resolution* tab's count of as many, read each record a few times. 6 mutations, all caught (and one equivalent mutant: its redundant condition removed) |
| `portal/test_appearance.py` | 104 | the installation's appearance in the portal ([ADR 0019](adr/0019-appearance.md)): the original for anyone (its answer, an empty style sheet, the project's logo, the resolver's pages), the contrast rule (WCAG's: black 21:1, white 1:1, the original colours passing); saved (spaces folded, colours in upper case, the logo described) and read by anyone, the style sheet's tokens and darker shades, the logo served (cached, never sniffed), the resolver's own reader; the former default titles (*GS1 Resolver Community Edition*, *GS1 Digital Link Resolver Suite*) read as the name of today; the title alone keeping colours and logo, another logo (WebP), the project's logo back, an empty title; eleven refusals (title length and control characters, three colours that are not `#RRGGBB`, a light main and a light action colour with the ratio, four logos); who may (not without signing in, not an organisation's administrator, read only during support access); restore (the setting removed, the original for anyone and the resolver, twice harmless); the journal; the resolver's reader ignoring what is not a colour, its 30-second cache and a database that fails; the pages linking the style sheet and the script; the tab icon (the project's at first, saved, served, in the journal, as the resolver reads it, back to the project's, an SVG refused) and the portal's pages served with the title (escaped), the logo and the icon in them, as in the files for the original; a former default title stored (*GS1 Resolver Community Edition*, ADR 0024) read as the new name by the portal, its pages and the resolver, the colours kept, and not stored again. 21 of the 44 mutations, all caught; the browser's rules (ADR 0038): the policy, `Cross-Origin-Opener-Policy`, `nosniff` and `DENY` on every kind of answer, nothing in the pages or their scripts the policy would refuse; 4 of the 23 mutations of ADR 0038, all caught |
| `portal/test_exports.py` | 69 | limits on exports (ADR 0012 §2.7 and §8): `PORTAL_EXPORT_LIMITS` read once into the operator's and the existing organisations' limits (an organisation's own kept), then no longer; a role without exports refused for records, requests and the overview; a role's limit with the numbers, its exact value allowed; the installation's maximum (server administrators only, its bounds, not in support access) capping an organisation's administrators and roles without limits, not the operator's users; an organisation's limits (its administrators or a server administrator; never above the maximum, never another's; empty follows the maximum) and the operator's; a lowered maximum applying over a higher limit; the tenant API's listing truncated at the keys' limit across pages, refused at 0, one record still read; the page told; the journal (refusals, limits, maximum); every journal action labelled in both languages. 18 mutations of item 9.8: 17 caught, one equivalent (removed) |
| `portal/test_sso.py` | 145 | single sign-on with a stand-in OpenID provider (`fake_oidc.py`): configurations (who, rules, the write-only secret, an empty secret field, https and public addresses, support access, the provider's test); e-mail domains proved ([ADR 0025](adr/0025-sso-domain-proof-and-subject.md): the TXT record shown, nobody signed in before the proof, verify by DNS, approval by server administrators only and refused while another organisation's accounts use the domain, one proved configuration per domain, a removed domain losing its proof, the journal, the upgrade of earlier configurations); the round trip (authorization request with PKCE, state, nonce, hint; token request with the secret and the verifier; the session and the journal) and 22 refusals (an unproved domain, `email_verified` absent or false, another subject, a subject bound to another account among them); the subject bound at the first sign-in, shown, forgotten by an administrator, dropped with a new e-mail; a new provider key; password sign-in off (not for server administrators, nor for an address of an unproved domain, no recovery e-mail); no temporary-password change after single sign-on; both languages. 26 mutations of item 7.1: 24 caught after two checks were added, 2 equivalent; 15 of ADR 0025, all caught after one check was added; 1 of finding F-017 (the operator's provider test), caught; a callback without a sign-in in progress counted, not journalled (ADR 0031): 2 of its 27 mutations, all caught; DNS proofs looked at again once a day, lapsed after 7 days missing (journalled, administrators told, still signing people in, approvals never lapsing), taken over by another configuration's proof and proved again (ADR 0035: 10 of its 32 mutations, all caught); the account searched only in the configuration's organisation when another has the same address (ADR 0036); the client secret sealed with the data key, earlier and lost keys (ADR 0044); approvals and proofs of the upgrade made DNS proofs when their record is found or lapsed a year after they were given, the scope's administrators told (`alert-approval-lapsed`), approved again, and the domains' periods from the environment (ADR 0035 §2.6–2.7; 9 mutations, all caught) |
| `portal/test_scan_search.py` | 16 | reading a scanned code for the search: scan data (`]d2` with GS, `]Q1` with a Digital Link, `]C1`), element strings with `^` or GS, digits; the engine's refusals; RFID EPCs (hexadecimal, `eh…`, `ex…`) through a stand-in resolver, an EPC without a record or that does not decode, a resolver that does not answer; sign-in required; both languages |
| `portal/test_fix_serials.py` | 16 | serial numbers registered with their batch or variant: flagged; fixed a key at a time (informative qualifiers in path order, targets, description and other records kept, the journal); a true duplicate removed, a conflict leaving its key whole; every one in reach, another organisation's untouched; editors only; a deletion going through when the key holds a record the API would refuse (ADR 0023). 8 mutations, all caught |
| `portal/test_record_delete.py` | 39 | deleting one record without rewriting the key ([ADR 0023](adr/0023-record-level-delete.md)): the editor's delete, the tenant API's and fixing serial numbers make the record-level delete (one call, never a whole-document delete; the new serial-number record written before the old one is removed; refused records checked first); the data entry API failing at each step leaves every record in place, journals each attempt first and `change-failed` after a failure, and a second run of the fix finishes the key; a key holding a record the API would refuse no longer blocks a deletion; the stand-in's refusals; the data entry API's 409 for a key changing under other writers (ADR 0027) answered 409 `upstream.conflict` by the editor's save and delete, the tenant API's and fixing serial numbers, the records unchanged. 12 mutations, all caught, and one of ADR 0027
| `portal/test_record_revision.py` | 38 | a record's revision from the read to the save ([ADR 0058](adr/0058-record-revision.md); the first residual of F-009): the portal's, the data entry API's and the stand-in's functions equal; the editor's read (`revision`, `ETag`; none for a record that does not exist; one per record); a save with `If-Match` of the record as read written, the header passed on, the new revision answered; a save from a record opened before someone else's save refused with 412 `record.changed`, nothing written, no call, nothing journalled; a save that removes links (the `DELETE` holds to the revision the `PUT` answered); someone saving or creating between the portal's check and its write (the data entry API's 412, journalled as failed); `If-None-Match: *`; the key's own record not written by a save out of date; the delete (out of date, as read, already deleted: 412); no header, `*`, a list with `W/`: as before; the tenant API's `ETag`, conditional save and delete, `If-None-Match: *`, its description. 16 mutations, all caught (with `data_entry_api`, `mock_parity` and `record_revision_e2e`) |
| `portal/test_journal.py` | 29 | the journal's integrity in the portal ([ADR 0026](adr/0026-journal-integrity.md)): a record change journalled before the data entry API is called (the editor, the tenant API) and refused with 503 `journal.unavailable`, nothing changed, when its event cannot be written; `change-failed` after a create, a partial update or a delete the API refuses, left out of the record's history; records turned to explicit default links journalled; events of an earlier version sealed at start-up; the verification route (administrators, each its own trail, every chain for a server administrator, receipts, a changed event found); the daily checkpoint in the housekeeping. 8 of the 25 mutations of ADR 0026, all caught (one more in `record_delete`); start-up leaving retention and sealing to `portal-db-init` when refused |
| `portal/test_epc.py` | 67 | the EPC encoder (ADR 0010 §8): the SGTIN's Tag Data Standard example, every partition and kind of serial number decoded back by the resolver's own decoder from `eh…` (the link's and the tag's hexadecimal) and `ex…`; the tag's hexadecimal padded to a 16-bit word and the link's to a digit, for every scheme (ADR 0010 §9); 200 random SGTINs the same as `epc-tds` encodes them; the definitions file against the TDT artefacts; SSCC, SGLN (the extension 0 without one), GRAI, GIAI, GSRN, GSRNP, GDTI, SGCN, CPI and ITIP at every partition, numeric and alphanumeric, decoded back; the 96-bit scheme only without leading zeros; a CPI's escapes; an SGCN's leading zeros; refusals and what a record needs first; about 480 random EPCs of eight scheme families the same as `epc-tds` writes from our tag URIs; `GET /portal/api/epc` (the organisation's length or a chosen one, filter by key, domain, refusals, access) and the record search by each new EPC through a resolver; both languages. Run in the `resolver` group, whose CI job has `epc-tds`. 18 mutations of item 9.10 and 3 of the word-aligned hexadecimal, all caught |
| `portal/test_monitor.py` | 154 | the example passwords check ([ADR 0062](adr/0062-example-secrets-watched.md)); monitoring ([ADR 0008](adr/0008-monitoring-and-alerts.md)): the settings; the resolver's settings by its heartbeat (finding F-033: ok, an alert at once while stale, reminded, unknown without an answer, resolved); the resolver through a stand-in proxy (two failed rounds, no repeat, a reminder after 24 hours, resolved; the probe; no answer); the backup's record (unknown, late, failed, good again, the error in the message); the certificate (valid, once an hour, expiring, invalid, unreachable without a message, valid again); the request log's space against its limit (unknown without a limit or sizes, an alert at 80 %, a message per step of 5 up to 100, none within a step or after the trim, free space not counted, resolved below 80 %, the history; ADR 0006 §9, 7 of its 16 mutations); the age of GS1's GCP length table (unknown without a list or at 0, 89 days ok and 90 an alert, its message, no reminder the next day and one a week later, resolved by a higher limit or a newer list, the history, `GET /gcp`'s `age`; 12 mutations, all caught); the journal's hash chains (ADR 0026 §2.5: unknown before the first verification, ok after it, a changed event alerts only after the next verification, its message naming the chain, the problem and the event, the history, a reminder a day later, an administrator's verification keeping a broken chain and taking a whole one out at once, resolved with a message, a wrong receipt never alerting, monitoring off; 7 mutations, all caught); spikes per scope (the last hour only, the codes, robots' 404 without a GS1 key left out, the usual hour of the codes with a key, both settings, the end without a message); recipients (server administrators, an organisation's administrators, not readers, not a user who switched alerts off, not disabled accounts); the overview's alerts per scope and support access; the lock; the worker's schedule; the category and a user's choice; messages in the recipient's language and both languages' placeholders; the screen's texts. 21 mutations, all caught (3 of ADR 0006 §14); a backup written unencrypted alerted with its reason, resolved by an encrypted one, a record without the field not judged (ADR 0044 §2.3: 2 of its 14 mutations) |
| `portal/test_requestlog.py` | 194 | the request log in the portal ([ADR 0006](adr/0006-resolver-request-log.md); `outcome=notServed`, the row's `notServed` and its CSV column, ADR 0028 §6; `outcome=dates`, the row's `dates` and its CSV column, ADR 0077 §8, 3 of its 29 mutations): who sees which events (an organisation, a user's prefixes, the operator, server administrators with each event's organisation, a limited server administrator, support access, a prefix moving between organisations), filters (outcome, device, automated, code as GTIN-13, GTIN-14, prefix, anchor; days of `PORTAL_TIME_ZONE`), pages with ties, the CSV (formulas protected, the organisation column, the journal), the daily aggregates (per key and for the installation, percentiles, expiry, finished days, replacement, the lock, the switch, an unknown time zone), requests per day per scope, the tenant API's calls (never the record or the secret; who sees them), the configuration, an unreadable log, the messages of both languages; browser, region and city in rows, filters, CSV, aggregates and the overview, the retention set in the portal (who sets which days, refusals, the journal, support access), the housekeeping applying it (ADR 0006 §8); the most space (who sees and sets it, refusals, megabytes of 1,048,576 bytes, the journal) and the housekeeping that trims the oldest events down to 95 % (ADR 0006 §9); the map's counts per country and place with positions, its filters and scope, the position in rows and the CSV (ADR 0006 §10). 10 of the 27 mutations of item 9.5, 7 of the 16 of finding F1 and 4 of the 12 of the map, all caught The counts in a day's aggregates (times' percentiles the events' only), today's figures per day and of the overview, the monitoring's 404s; the events of before deleted once their day is counted, from where the last run stopped, under a lock, with a journal event; the first run from the oldest count (ADR 0006 §11): 11 of its 20 mutations, all caught. Events whose key is no primary key left out of the list and the map and deleted with the others (§12); the map for an organisation or the operator a server administrator chose on the overview (§13): 3 of their 7 mutations, all caught; tenant API calls without a valid key counted per minute, method, operation and status (one document, the list's count and average time, the overview's sum, a replica's race, not counted with the log off; ADR 0031): 5 of its 27 mutations, all caught |
| `portal/test_jobs.py` | 146 | background jobs (the daily budget of link checks through the API and two starts at once of one organisation, ADR 0060, included): states, expiry, atomic claim, ownership of writes, silent workers given back and failed after three attempts, the worker's announcement, `stalled`, the health check, the worker loop (errors, heartbeat, stop and hand-back, `JobLost`), the embedded worker and `PORTAL_WORKER`; imports through the API (queue, worker, journal, another user, a worker dying before and after writing a record, a failure); link checks through the API (every record, a list, a stop that cancels pending addresses); stopping a job (ADR 0001 §3.3.1: a queued one at once, a running one after its next write, the heartbeat and `finish()` never, a silent or stopping worker's marked job cancelled, the worker carrying on; an import through the API stopped while queued, while running with the records written kept and the journal's count, during its last record finished; a link check stopped while running and queued; another user refused); one link check per organisation (`linkcheck.busy`, `jobs.active()`, ADR 0029); the preview of an XLSX that unpacks too far refused without a job (ADR 0032); a queued import and its account (ADR 0041: the account's organisation and date kept in the job; a reader since Apply or since the second record, disabled, removed, re-created under the same name, an organisation disabled or its user removed — stopped, the records written kept, `import-refused` in the right trail with its counts; prefixes taken during the import failing the next records; a job without the new fields); the import's preview in turn (ADR 0064: `PORTAL_IMPORT_PREVIEWS`, the organisation's turn and the installation's slots taken — `import.busy`, no job, turns given back —, no limit, a third slot, a slot free, turns of a dead process broken, a failed preview, two previews of one organisation at once and the turn held while the file is read; a default conflict naming ten records and *and N more*, in the preview and the editor's save). 17 mutations, all caught; 2 of ADR 0029, both caught; 13 of ADR 0041, all caught; 6 of ADR 0064, all caught |
| `portal/test_worker_processes.py` | 13 | `worker.py` as real processes on a real MongoDB (run by `test_store_mongodb.py`): two workers share the queue without taking a job twice; SIGTERM hands the job back and the other worker finishes it; after SIGKILL a new worker continues the job once its heartbeat is old |
| `resolver/test_postgres_backend.py` | 19 | the records in PostgreSQL ([ADR 0083](adr/0083-official-postgresql-backend.md); `DEV_TESTS_POSTGRES_URL`, CI only): the real data entry API with `DB_BACKEND=postgres` creates the table, writes and reads records (ids with `_` and `/` as U-004 wants, the order kept), the guarded write answers 409 to a stale record, the fixed error text (U-006); the real resolver on the same records (a redirect, a batch, the linkset, 404), its statement time limit, read only (503 without the table, which it does not create), 503 within the time budget when the server cannot be reached, no server named in the answer; `.env.example`'s password in `DATABASE_URL` refused. 8 mutations, all caught |
| `portal/test_store_mongodb.py` | 288 | on a real MongoDB (`PORTAL_TEST_MONGO_URI`, CI only): the user made by `db_init.py` and its privileges (reading the request log and deleting its events — the role `requestLogPrune`, ADR 0006 §8 —, never inserting or changing one; in the journal's database the role `journalAppend`: events read and inserted, heads moved forward, never an event changed, replaced or deleted, an index made, the collection changed or dropped, ADR 0026 §2.5.2); the journal of an earlier version moved there once, sealed events kept and unsealed ones sealed, a collection that reappears reported and left; `test_store.py` (with `DEV_TESTS_DB_ADMIN_URI`, the root user, for its tampering and upkeep steps), `test_jobs.py` and `test_worker_processes.py` again as that user (their lines relayed); the TTL monitor, also for jobs, old worker announcements, session records and domain claims (a verified domain kept, ADR 0035); session records opened, renewed and ended as the portal's user (ADR 0034); the users of the resolver and of the data entry API ([ADR 0030](adr/0030-least-privilege-services.md)): made in `admin` with their role only, the resolver reading the records and five collections of the portal's database and writing its request log as the resolver does, refused the portal's users, sessions and journal, writing records, changing settings, deleting events and creating users; the data entry API reading and writing records, refused the portal's database, the request log and creating users; a new password applied at the next run; the root user refused as a service's user. The request counts' upsert adding up and the portal user grouping them and deleting the automated events of counted days (ADR 0006 §11) |
| `portal/test_registration.py` | 27 | §2.5.9 through the portal API: informative qualifiers (save, open, history, list, export, import), records against rule 2, the key's own record when saving and importing |
| `portal/test_mail_e2e.py` | 37 | the e-mail screens in Chromium with the relay of `fake_smtp.py`: recovery on the sign-in page (the same answer for every entry), an invitation from the users screen, the page a link opens (user name, the token gone from the address bar, short and different passwords refused, a phone's width), a link used twice, a link opened while someone else is signed in, a recovery ending the user's open session, Options → E-mail kept, a reset by link, every text of the sign-in page translated, and the same screens with e-mail off |
| `portal/test_requests_e2e.py` | 56 | the Requests screen in Chromium ([ADR 0006](adr/0006-resolver-request-log.md); the filter and mark *Language or market not served*, ADR 0028 §6): the menu item for every user (and the menu closing), 30 bars from the aggregates and today's events, the latest requests (organisation column for a server administrator, EPC scheme, level, serial as `/21/*`), the next page, filters (not found, a GTIN-13, automated requests), the CSV export, support access, English, an organisation's reader (no organisation column, no API tab), an administrator's API calls without the key's secret, a phone's width, the log switched off; the browser and location in a row with the city's Google Maps link and DB-IP credited, the browser and country filters, the Retention tab for a server administrator and an organisation's administrator (ADR 0006 §8), the most space on disk (refused, saved, shown in GB, emptied; ADR 0006 §9); the map (loaded when opened, countries shaded, cities, a country's regions and cities on a click, the whole world again, following the filters) and the region in the location (ADR 0006 §10); the nine columns within 1,280 pixels. 3 of the 27 mutations of item 9.5, 2 of the 16 of finding F1 and 5 of the 12 of the map, all caught No box for automated requests, no such device, a line saying they are counted (ADR 0006 §11): 2 of its 20 mutations, caught |
| `portal/test_api_e2e.py` | 27 | the API keys screen in Chromium: an organisation's administrator creates a key (shown once with an example), a system uses it through `/portal/api/v1`, the record shows `api:<id>`, leaving the screen removes the key from the page, revoking on screen stops it at once, the audit trail, both languages, a phone's width, the operator's keys for a server administrator, no screen for an editor; the addresses a key may be used from (ADR 0076 §3): the form's field and a key created with addresses, the list's column, the *Addresses* dialog (a value refused and named, saved), a call refused and answered again |
| `portal/test_datamatrix_e2e.py` | 23 | the label panel in Chromium: the symbol and environment offered (QR at retail by default), each environment's symbols and sizes (others disabled), the QR options only for a QR code, no linear symbol in direct part marking, the preview naming the Data Matrix with its modules and X, the downloads carrying the choices, the HRI as text, the choices remembered, Portuguese. 6 of the 22 mutations, all caught. Only the key's environments offered (a GTIN's, an SSCC's with table 5 chosen), table 3's sizes (§7.6). 3 of the 11 mutations of §7.6, all caught. The EAN/UPC's own size (§7.7): shown only with a linear barcode, the 2D symbol's sizes its own range, *As the 2D symbol* by default and clamped to the EAN/UPC's range, `linearsize` in the downloads only when it differs, remembered, a size the new environment refuses falling back. 7 of the 16 mutations of §7.7, all caught |
| `portal/test_link_types_e2e.py` | 18 | the link type menu in Chromium in groups ordered by key type (GTIN, GLN), refilled on a change of key type keeping the row's type; the languages' list named by the browser (opened by the row's button, scrolled, alphabetical, filtered by what is typed with prefix matches first, a click or the keyboard writing the code after the last comma, Escape, nothing found), a name read as its code, several languages, a malformed one blocking the save, a regional tag saved; Portuguese. 6 of the 15 mutations, and 5 of the 12 of session 17's languages, all caught |
| `portal/test_languages_e2e.py` | 38 | the interface languages in Chromium ([ADR 0014](adr/0014-interface-languages.md)): the sign-in page in the browser's language before signing in, its catalogue fetched once; Japanese, the menu naming each language in itself, the Latin alphabet's first, German chosen and kept; Arabic right to left (the sidebar on the right, the content beside it, codes left to right, no page wider than a computer's or a phone's screen); every screen in every language without a message key showing, none wider than the screen, no script error. 5 of the 13 mutations of item 9.7, all caught (one after the content's check was added) |
| `portal/test_gcp_e2e.py` | 22 | GS1's GCP length table in Chromium: the panel without a list, no file, a refused file with the entry named, a list uploaded compressed by the page (its type and size seen by the server), the status and the list in use, the warning beside a prefix that disagrees (and only that one), an older list asked in the portal's dialog (cancel keeps, confirm replaces), the organisation's page, the editor's line (a prefix, a range that is not one, nothing while incomplete), the EPC's partition said to come from the list, the list's age said under it when the monitoring would report it (the limit computed from today), Portuguese, no script errors or browser dialogs |
| `portal/test_legacy_e2e.py` | 11 | Records outside the rules in Chromium ([ADR 0056](adr/0056-records-outside-the-rules.md)): the section on the organisations' list with nothing read, the counts as a warning, the rows with the problem and the organisation in the user's language, no line about further rows under 20, both downloads (CSV with every row and the labels, Excel) in the journal, a clean resolver said so without table or downloads, Portuguese, no script errors |
| `portal/test_record_revision_e2e.py` | 11 | a record's revision in Chromium ([ADR 0058](adr/0058-record-revision.md)): two users on one record, the second save refused with the message and a button that opens the record again (asking before unsaved changes are discarded), the other version shown, then saved, twice from the same page; a new record created meanwhile refused in Portuguese; a delete of a record changed meanwhile refused; no script errors |
| `portal/test_privacy_e2e.py` | 24 | the privacy notice in Chromium: the sign-in page's footer link, the public page without signing in (the default notice in Portuguese with the operator and the days, headings, said to be the default, then in English), the portal's footer link, the server administrator's screen (the text from the default, the hint, the preview with markup shown as text and an address as a link, publishing after the portal's confirmation, cancelled and confirmed, version 2 on top), the public page with the version in force and the list, an earlier version marked with a link to the one in force, markup never run, an unknown version, no screen for an organisation's administrator (menu or address), a phone's width. 6 of the 21 mutations, all caught (one after a paragraph of markup alone was added) |
| `portal/test_about_e2e.py` | 14 | the About page in Chromium: the sign-in page's link, the page without signing in in Portuguese (the name, the operator, the version with its commit linked, five documents and the licence at that commit, the components in four groups with their licences, trademarks and responsibility), in Arabic right to left, the sidebar and the user menu's item for an editor (just before Options) opening it, a phone's width without sideways scrolling, no script error |
| `portal/test_forwarding_e2e.py` | 26 | forwarding in Chromium: the menu item and screen of a server administrator, the resolver of last resort switched on with GS1's address and an http address refused, prefix rules added (the form emptied), one over an organisation's prefix with the warning naming it, edited (the prefix fixed), switched off from the list, removed after the portal's confirmation (cancelled, then confirmed); the overview's Forwarding group (tiles, the codes sent to the last resort, the requests by rule, the link to the screen) and quality tiles; the Requests filter and rows of the new outcome; an organisation's administrator without the screen or the group; Portuguese; a phone's width. 7 of the 32 mutations, all caught |
| `portal/test_appearance_e2e.py` | 28 | the installation's appearance in Chromium: the menu item after the item's page, the screen with the original (the hint naming it, the form's colours, the title's placeholder, the preview), the preview following the form (title, logo, band, button, tab mark) without saving, a light action colour refused with its contrast, the preview's browser tab with the icon chosen, saved: the header's title and logo, the colours, the tab title and icon at once, the page then served with them and kept on reload without the appearance's answer, who changed it, the hint still naming the original; the sign-in page and the privacy notice in another browser; restore after the portal's confirmation (cancelled, then confirmed); Portuguese; an organisation's administrator without the screen; a phone's width. 12 of the 42 mutations, all caught |
| `portal/test_admin_nav_e2e.py` | 60 | administration and navigation in Chromium: the sidebar (the user menu's 17 screens, current one marked, folded to icons and remembered, absent on a phone), all 13 screens at 390 pixels without sideways scrolling, prefixes as rows (checked as typed, Add GCP, ×, a refused row marked), the portal's own confirmation (cancel, Escape, confirm), an organisation's page (tabs, arrow keys, prefixes saved, support access for another's brands, the operator's page), the prefix picker (a longer prefix added), the alert history and its filter, the overview's organisation filter and Operation, an organisation's administrator in Portuguese; the export limits of item 9.8 (the maximum saved and shown again on the organisations' list, a negative one refused, the *Exports* tab for a server administrator and in Portuguese for an organisation's administrator, a limit above the maximum refused); the *Resolution* tab of ADR 0022 §2.4 (the five types, the example, the strict mode switched on after a confirmation and off without one, who changed it). 12 of the 24 mutations of item 9.2, all caught; 4 of item 9.8; the layout of 20 October (the sign-in page without the sidebar's room and its form under the title, the project's logo, the sidebar's room in the portal, *Organisation management*, the content up to 96rem, *New organisation* aligned): 9 of its 13 mutations, all caught but one equivalent; every name of the side menu within it (a long one wraps), 1 mutation, caught; *Create organisation* next to *Add GCP* on a 1,920-pixel page (finding of 21 October), 2 mutations, caught; the *Targets* tab of ADR 0037 (an empty list, a name with `https://` refused, a list cleaned and shown again with who changed it, emptied again), 2 mutations, caught |
| `portal/test_safety_warnings_e2e.py` | 24 | the warnings of [ADR 0022](adr/0022-answering-level.md) §2.5 in Chromium: the editor's box under the targets for a batch lacking the product's safety links (the types, what the strict mode would do), updated before saving as a link is added, the box under the qualifiers for a near-duplicate batch before the record is opened, the product's box listing its batches, no box once the batch has its own links, the import's preview (the row marked, the count above the table), the *Resolution* tab's count and the editor's box in Portuguese. 4 mutations, all caught; the Resolution tab's scheduled checks of the safety-critical links, daily and not run yet, set to weekly (ADR 0073) | Also the Targets tab's scope, a safety-critical link off the list refused, the operator's requirement (ADR 0074 §2); the Resolution tab's daily check of recall walk-ups before and after a check that found some, the overview's alert and the Alerts screen's kind (ADR 0074 §3).
| `portal/test_approvals_e2e.py` | 40 | approval by a second person in Chromium (ADR 0073 §4): the Security tab's setting, the *Approvals* item for editors and administrators only, the editor's notices, another change refused, the *Approvals* screen (one's own, another's, approve, reject with a reason, withdraw), an import's row, English and Portuguese; the reason for change (ADR 0075 §2): the Security tab's setting, the editor's dialog cancelled then given, the History panel, the audit trail's Detail column, the import's field; the electronic signature (§3): the Security tab's setting, the editor's dialog with the password (a wrong one asked again, the reason kept), the History panel, the approver's dialog (no reason, the meaning approval), both signatures in the audit trail |
| `portal/test_overview_e2e.py` | 36 | the overview in Chromium: sign-in lands on it, its groups for an organisation's administrator, the period selector, *Register* opening the editor on the code, the Excel and CSV exports, the menu items, Portuguese, the map of requests under the most scanned codes (the period, an organisation chosen), a reader without governance, a server administrator's whole installation (its tile of requests without a GS1 code, none for an organisation) and server facts, an old GCP length table's check and alert, a phone's width |
| `portal/test_domains_e2e.py` | 44 | the Domains screen, the label's domain and the label studio's options (sizes with their X-dimensions, the linear barcode, PDF and ZIP downloads) in Chromium: adding, the TXT record, the day a claim is deleted, verifying before and after it exists, a lapsed domain's badge and *Verify* again (ADR 0035), defaults, a check, the label offering the domain (default of the prefix, installation, chosen; the address under the code and the downloads), Portuguese, removal, an editor without the screen, a phone's width; the card's certificate state (pending, failed, served until a date) and a server administrator's line on the server's task (ADR 0009 §7; 2 of the 16 mutations of item 9.6); the RFID and NFC block for a GLN (the extension 0, an alphanumeric extension), an SSCC and a GRAI (not before its serial component), none for a party GLN, filter 0 by default (item 9.10) |
| `portal/test_item_page_e2e.py` | 29 | the item's page in Chromium: the editor's option (no row marked as the default when ticked, saved, read back; a new batch starting with the product's choice, the other records' choices above the targets, unticked and saved to its own target), the Item page screen (a brand with an uploaded logo, its preview in the brand's colours, edited, its logo removed, another organisation's prefix refused, removed), Portuguese, the Requests filter, an editor without the screen, a phone's width |
| `portal/test_sso_e2e.py` | 26 | single sign-on in Chromium with the stand-in provider: the screen (return address, secret write-only, test, a domain waiting for its TXT record, then proved by *Verify*; a lapsed proof shown and proved again, ADR 0035; an approval with until when it lasts, lapsed with its own message, then verified, ADR 0035 §2.7), the sign-in page's form, the round trip to the overview, refusals back on the sign-in page, password sign-in off, Portuguese, an editor without the screen, a reader without export buttons, the *Users* screen's bound identity and *Forget*, a phone's width |
| `portal/test_portal_e2e.py` | 232 | the portal in Chromium against `mock_data_entry.py`, desktop and phone, the record list's filters in the address and its filtered export, with an embedded worker (also stopped: the queue and "not running" messages, a job that fails); *Stop* on a link check, on the import preview's address check and *Stop import* on an import; organisations, a tenant administrator and support access in both languages; also run without the engine (181) |
| `home/test_home.py` | 464 | home page through a real nginx (1.27.3 or later, with `real_ip`: `NGINX_BIN` or the PATH), the resolver alone (`SUITE_PROFILE=core`, [ADR 0084](adr/0084-installation-profiles.md): `/portal` and every path under it 404 from nginx on every name, `PORTAL_ORIGIN` unused, the home page in Chromium without the portal's entry, card and footer links and asking the portal nothing; another value the whole Suite), the client's address each service receives through trusted proxies, no syntax box, community notice; proxy routes, including that the Host header sent to each upstream is one Werkzeug accepts; the official data entry API closed by default (ADR 0021): 403 without reaching the service, open to an allowed address or network, the client named by a trusted proxy's `X-Forwarded-For` (the last address) or by the host's nginx at the container's gateway behind a loopback `PROXY_BIND_ADDRESS`, not otherwise, wrong entries left out without stopping nginx, `all` (4 mutations, all caught); replicas through a stub DNS server answering the service names with `127.0.0.x` addresses: nginx starts while a service has no address and finds it later, shares the requests between two replicas, follows a third added and two removed without a restart, and no request fails while replicas stop; the project's logo on the home page and served as SVG (item 7.3); the footer's link to the privacy notice, in Portuguese in the browser (ADR 0017; 1 of its 21 mutations); the installation's appearance from the portal (ADR 0019): none for the original, then the operator's title in the header, footer and tab, its logo, icon and colours, kept across a change of language, within the page's Content Security Policy (4 of its 42 mutations); the request limits of ADR 0031 (the zones and rules api-access.sh writes, defaults, refusals of bad values; 429 with Retry-After from the proxy for resolution, the portal (JSON `proxy.tooMany`) and sign-in, each path of the sign-in group, the portal's own 429 passed through, per client address, an IPv6 /64 in long and short form, exempt addresses, the data entry API without a rate, connections, 0 off): 13 of its 27 mutations, all caught; Strict-Transport-Security on every location over HTTPS, the 429s too, none over HTTP (ADR 0038); 4 of the 23 mutations of ADR 0038, all caught; the proxy's own redirects (`/home`, `/portal`) carrying the path alone with a forged `Host` (ADR 0039; 1 of its 9 mutations); with one origin whose host is a name, the portal's pages on the resolver's name and this machine's addresses only, redirected from any other name with the tenant API, public files and health check kept, and on every name when the resolver's host is `localhost` or an address (ADR 0045 §2.6; 9 mutations, all caught) |
| `load/test_load.py` | 16 | the load test script (item 7.4) against a stand-in server: rate, mix, keep-alive, statuses, errors, percentiles, thresholds, a codes file, refusals, its User-Agent automated for the request log |
| `install/test_install.sh` | 170 | the resolver alone (`INSTALL_PROFILE=core`, ADR 0084: `COMPOSE_FILE` in `.env` and no `SUITE_PROFILE`, no portal in `docker compose config`, no question about the portal's user or e-mail, the resolver's description file waited for, no schedule for domains or scan locations, `/portal/` checked to 404, kept on a re-run, back to `full` keeping another override, another value refused); the host nginx's limits file ([ADR 0063](adr/0063-host-nginx-limits.md)); installer through shims (Compose v2), including a portal whose job worker does not start; replica counts written, kept, taken from the environment and refused when invalid; the time zone of the request counts (the server's, from the environment, refused when not a name); the e-mail relay (off by default, written with STARTTLS or TLS, its password kept and never shown, switched off, a test relay set by hand kept, refusals); no setting written twice in `.env`; the final checks through the proxy (a scan, the portal over HTTPS) and a scan answered 502; the passwords of the resolver's and the data entry API's database users generated, kept, the example replaced, and MongoDB's root connection given to the database and `portal-db-init` only ([ADR 0030](adr/0030-least-privilege-services.md)); the host's nginx installed or updated when already there, its version reported (fixed, or a warning with the command that updates it), the HTTPS site without HTTP/2, a kept site serving HTTP/2 turned to HTTP/1.1 (both `listen` forms and `http2 on;`, a comment kept, reloaded) or put back byte for byte when nginx refuses it, twelve package versions against the table (ADR 0042: 9 mutations, all caught; §2.5: 8 more); age installed, the backup key made and kept, `PORTAL_DATA_KEY` (ADR 0044); `access_log off;` given to the server Certbot adds and to a kept site's servers, one written on one line included, a site nginx refuses put back byte for byte, a site never replaced when the awk program cannot run (ADR 0043 §2.5: 4 of its 13 mutations, all caught); the daily cron file of the containers' output by age installed from the repository, mode 644, its limit said (ADR 0043 §2.6; 1 mutation, caught) |
| `install/test_deploy.py` | 245 | the resolver alone (ADR 0084): the backup records nothing in a portal's database, the rehearsal looks for no portal users, the rotation leaves the portal's secrets out and refuses one by name; the host nginx's limits through a real nginx ([ADR 0063](adr/0063-host-nginx-limits.md)); the organisations' domains on the host with the report to the portal, growing waits, `--quiet`, the lock and the 5-minute cron file (ADR 0009 §7; 7 of the 16 mutations of item 9.6); the GeoIP database's monthly update with a stand-in `curl` (DB-IP's month or the previous one, `GEOIP_URL` from `.env` never printed with its query string, a file that is not an MMDB refused, the old file kept; its cron file, the resolver's read-only mount); the daily backup with a stand-in `docker` (only options `mongodump` has; a failed dump: `ERROR`, status 1, no partial file; a good one: the archive, `OK`; each run recorded for the portal's monitoring, a record that cannot be written only a warning, the record's mongosh script valid JavaScript; the off-server copy and its failure); `restore-rehearsal.sh` and `rotate-secrets.sh` with a stand-in `docker` (item 7.2); `upgrade-from-official.sh` with a stand-in `docker`, an official clone and a local branch of the GS1 Digital Link Resolver Suite CE (the backup before anything changes and owner-only, the containers stopped with the volume kept before the installer, the branch switched with the official one kept, the credentials and token kept in `.env`, an `.env` of its own left alone, the records compared, `--check`, five refusals that change nothing, fewer records afterwards; 11 mutations, all caught); `custom-domains.sh` with stand-in `docker`, `nginx`, `systemctl` and `certbot` (CERTBOT_EMAIL needed, sites from the template, Certbot per domain, a name that is not a host name refused, domains already served left alone, orphan sites listed); `docker compose config` of the replicas and process counts (defaults, values from `.env`, a refused value, names kept by the database and the proxy); the proxy image's nginx version and `resolve` in every upstream; each image's gunicorn `CMD` started locally (three processes, an answer, the request logged, a clean stop on SIGTERM within 10 s); the portal's fallback session key with six processes starting together and eight threads while writing it is slow; the portal started from the files the `COPY` lines of its Dockerfile put in the image, every module and data file of `portal/` among them; one engine release, in `docker-compose.yml` only, given to every image (ADR 0003), the resolver's image building the engine's library with the portal's script (build context `engine-tools`); the example secrets of `.env.example` (ADR 0021): the data entry API and the portal refuse to start with the example token or the portal's example database password while `FQDN` names a real host, the data entry API and the resolver only warn about MongoDB's example password, every service starts with the examples on `localhost` or without `FQDN`, the three copies of `example_secrets.py` identical (8 mutations, all caught); the resolver and the data entry API connecting as their own database users, refusing the example passwords of those users on a real domain, never logging a password, and the rotation of both passwords ([ADR 0030](adr/0030-least-privilege-services.md)); the About page's version (ADR 0024): the portal's three builds receive `.git` as the context `git-dir`, a separate stage writes `version.json`, the final image takes that file alone, and the portal started without it answers an unknown version and the official repository (1 mutation, caught); archives encrypted with age, the rehearsal decrypting, `rotate-secrets.sh data` (ADR 0044); only the resolver on an organisation's domain (ADR 0045): `custom-domains.sh`'s rule file with the portal's address (its precedence and check), its include in new sites and in sites written before (once, before each location, a second run idle), a site nginx refuses put back, a site without `location /` reported, `list`, and through a real nginx the portal redirected, the data entry API refused, codes passed on (14 of its 18 mutations, all caught); the home page redirected to the installation's address, never to `PORTAL_ORIGIN`, passed on when there is no valid address, through a real nginx with `/homes/…` codes untouched (§2.8; 6 mutations, all caught); no access log on the organisations' sites (ADR 0043 §2.5): `access_log off;` given to servers without it and to Certbot's redirect server after the run's certificates, the other lines left in place, the installer's templates unchanged by the awk program, `list`, a refused site put back, a site never replaced when the program is missing (9 of its 13 mutations, all caught); the backup key and the pre-upgrade archive (ADR 0044 §2.3): the record's field `encrypted` (the mongosh script run with node), a run with `BACKUP_ENCRYPTION=off` recorded as unencrypted, `rotate-secrets.sh backup-key` (a new key, the former in `<file>.previous` mode 600, no service recreated, only the public key printed, skipped without a key file), the rehearsal with a rotated key, the pre-upgrade archive encrypted to a key made or kept, age missing refused before the backup (12 of its 14 mutations, all caught); the containers' output by age (ADR 0043 §2.6): files whose first line is older than `LOG_MAX_DAYS` removed (rotated) or emptied (current), younger ones, another driver's container and other files left, a second run silent, the setting from `.env` or the environment, 0 off, a wrong value 14 with a warning, the daily cron file (7 mutations, all caught) |
| `install/test_least_privilege.py` | 61 | portal-db-init recording the example secrets it found by name ([ADR 0062](adr/0062-example-secrets-watched.md)); the five Python services read only with `/tmp` in memory ([ADR 0061](adr/0061-read-only-file-systems.md)); the least privilege of the services ([ADR 0030](adr/0030-least-privilege-services.md), F-012), without Docker or MongoDB: `docker compose config` without `.env` (MongoDB's root credentials reach the database and `portal-db-init` only; the resolver and the data entry API receive their own user and start after `portal-db-init`; MongoDB and the proxy on the loopback address unless `.env` names another); the three Python images run as a system user of their own and install no package from Debian's repository in their final stage (no editor; ADR 0050, 2 of its 16 mutations); `service_db.py` (the URI built and percent-encoded with `authSource=admin`, a complete URI preferred, `MONGO_URI` only as a fallback with a warning, an error with nothing; the two copies identical); `db_init.py` with a stand-in client (the roles `resolverService` and `dataEntryService` in `admin` with exactly their privileges, the users made then brought up to date, a service without a password left alone, the root user refused, no password printed, the example root password warned about); every collection the resolver's code names granted by its role; `.env.example`, the installer and the rotation script. 28 mutations, all caught |
| `install/test_profiles.py` | 27 | the two installations ([ADR 0084](adr/0084-installation-profiles.md)), without Docker: `docker compose config` of the whole Suite and of the resolver alone (the override named with `-f` and through `COMPOSE_FILE`, as `.env` names it; with the records in PostgreSQL too): the services each starts, the proxy's dependencies, `SUITE_PROFILE` given to portal-db-init, the resolver and the proxy in `core` only, the request log off in `core` unless `RESOLVER_LOG_DAYS` is set; `db_init.py` in `core` with a stand-in client (the two services' users only, nothing outside `admin`, the journal untouched, no portal password needed; another value read as `full`); the resolver's pages reading `SUITE_PROFILE`. With `test_home.py` and `test_resolver.py`, 13 mutations, all caught |
| `install/test_supply_chain.py` | 266 | the supply chain ([ADR 0033](adr/0033-supply-chain.md), F-015), from the repository's files: every image of the Dockerfiles, the composition and the workflows named by digest (a stage of the same file excepted, `COPY --from` a stage, a named context or a digest); every final image taking its distribution's security updates (`apt-get upgrade` in the three Python images before their own files, the lists removed in the same layer; the database's `dist-upgrade`, the proxy's `apk upgrade`; section 2.10); every action by commit with its release in a comment, every workflow's permissions, checkout without credentials; no download piped into a shell, no `npm init` initializer, npm only as `npm ci --ignore-scripts` and pip only with `--require-hashes --no-deps` in the images, the CI and the cloud hook; the four Python locks written by `lock-dependencies.sh`, each line a pin with SHA-256 hashes, every direct dependency locked and within its specifier, each service's lock at the tests' versions and hashes; both toolkits' `package.json` and `package-lock.json` (`gs1encoder` at `x-gs1-syntax-engine`, npm registry, SHA-512 integrity), the image's refusal of another release, `node` and the package copied where `web_logic.py` starts it; Dependabot for every directory, against `gs1br/develop`, `gs1encoder` left alone; `SECURITY.md`; the supply-chain workflow (its triggers, `contents: read` but for the release job, pip-audit on the four locks from its own hashed lock, npm audit on both toolkits, every image the composition builds scanned by Trivy with the HIGH/CRITICAL gate against `accepted.yaml`, CycloneDX SBOMs kept and attached to the release, `install-trivy.sh` by version and SHA-256), `accepted.yaml`'s entries (statement, review date, expiry within 90 days), `audit.py` on made-up pip-audit and npm audit reports (a correction fails, none does not, an accepted identifier or alias until its expiry day, an entry limited to an image's paths never accepting a lock's finding, a missing or unreadable report fails); the tests' own tools by hash (§2.11: the three locks of `dev-tests/node/` installed with `npm ci --ignore-scripts`, `gs1encoder` at the engine's release with the toolkits' integrity, Docker Compose's SHA-256 checked before it runs and the same in the CI and the hook, nginx's commit, a digest for the engine's release checked after the download and before the build, `--check` refusing an unknown release and a changed byte, `.git` ignored). 34 + 31 + 8 + 11 mutations, all caught |
| `install/test_static_analysis.py` | 16 | static analysis ([ADR 0065](adr/0065-static-analysis.md), G-18): Bandit over every tracked Python file but the test programs and ShellCheck (down to `info`) over every tracked shell script, both from the tests' lock (versions checked), no finding of any severity, every file read; every `# nosec` and `# shellcheck disable=` naming its checks with a reason, at most 30 accepted Bandit lines; the tools able to fail (B602, SC2086, a bare `# nosec`). 7 mutations, all caught; no answer built from an exception's text in the resolver, the data entry API or the portal's routes (`dev-tests/exception_answers.py`, ADR 0050 §2.5), and on a made-up file the six kinds it finds and the five it leaves, routes only for the portal (8 mutations, all caught) |

**pytest and continuous integration.** `dev-tests/test_programs.py` runs each program above as one pytest
test (a subprocess from the repository root): exit status 0 without a `FAIL` line passes; otherwise the
report shows the `FAIL` lines and the end of the output; a program that only printed `SKIP` is skipped.
Markers group them: `resolver` (resolver, EPC binary, data entry, GS1 suite, the load test script), `portal` (the portal programs
without a browser), `e2e` (`test_portal_e2e.py` with and without the engine, `test_session.py`, `test_mail_e2e.py`, `test_api_e2e.py`, `test_requests_e2e.py`, `test_overview_e2e.py`, `test_domains_e2e.py`, `test_item_page_e2e.py`, `test_sso_e2e.py`, `test_about_e2e.py`, `test_privacy_e2e.py`, `test_legacy_e2e.py`, `test_record_revision_e2e.py`…), `home`,
`install` (the installer through password-less `sudo` when not root, `test_deploy.py`, `test_least_privilege.py`, `test_profiles.py`, `test_supply_chain.py` and `test_static_analysis.py`), `database` (`test_store_mongodb.py`, `test_postgres_backend.py`). The official project's unit tests
(`data_entry_server/tests`, `web_server/tests`, unittest) run in their own workflow, `.github/workflows/unit-tests.yml`,
with a PostgreSQL service ([ADR 0083](adr/0083-official-postgresql-backend.md)). `dev-tests/conftest.py` keeps the programs from
being imported by pytest, registers the markers and prints the check counts of each program at the end (and
in the GitHub Actions run summary; on GitHub each failed program's `FAIL` lines also become an annotation of
the job, which the API gives where the logs cannot be downloaded). With `DEV_TESTS_STRICT=1` a program fails when an environment variable
it needs is not set or names a missing path (`needs_env`), when a variable that is not a path is not set
(`needs_var`), when a command it needs is not on the PATH, or when it prints `SKIP`. To add a program: write
it with `PASS`/`FAIL` lines and an exit status, add a `Program(...)` line to `PROGRAMS` (group, path, the
variables and commands it needs), and a row to the table above.

A second workflow, `.github/workflows/engine-update.yml` (weekly, Mondays 09:37 UTC, and on demand), opens an
issue when the GS1 Barcode Syntax Engine has a release newer than `x-gs1-syntax-engine`: it uses the new release in
its own copy, regenerates the dictionary, compares it (`tools/dictionary_diff.py`), runs the `portal` group and
writes both in the issue; one issue per release; it never pushes (`contents: read`, `issues: write`). A fork on GitHub has Issues switched off by default, and the
job then fails with "repository has disabled issues": switch them on in Settings → Features → Issues.

A third workflow, `.github/workflows/supply-chain.yml` ([ADR 0033](adr/0033-supply-chain.md) §2.2), runs on a push or
pull request that changes a lock, a `.in` file, a `package.json`, a Dockerfile, `docker-compose.yml`, the engine's
build script, a workflow or `.github/supply-chain/`, weekly (Mondays 04:41 UTC, from `master`), by hand and on a
published release. Job `locks`: pip-audit (installed from `.github/supply-chain/requirements.txt` with
`--require-hashes`) on the four Python locks with `--require-hashes --disable-pip`, `npm audit --package-lock-only` on
both toolkits, then `.github/supply-chain/audit.py --accepted .github/supply-chain/accepted.yaml reports/*.json`:
exit 1 on a vulnerability with a correction not accepted, 2 on a missing or unreadable report; the table goes to the
run's summary. Job `images`: Trivy from `install-trivy.sh` (version and SHA-256 written there; update it by hand),
`docker compose build` of the five images (`IMAGES`: database, data entry, web, portal, proxy; the worker and the
database initialiser run the portal's image), for each a CycloneDX SBOM and a full JSON report, then a gate failing
on HIGH or CRITICAL with a correction (`--ignore-unfixed --ignorefile accepted.yaml --exit-code 1`); artefact
`image-sboms-and-reports`. Job `release-sbom` (release only, the one job with `contents: write`): the same build from
the tag and `gh release upload` of `resolver-<tag>-<service>.cdx.json`. An entry of `accepted.yaml` (Trivy's
ignore-file format; the statements shared through YAML anchors under `x-statements`) has `id`, optionally `paths`
(files of an image: Trivy accepts it only there, `audit.py` ignores it), `statement`, `reviewed` and `expired_at` at
most 90 days later; the first run's entries are the official `mongo:7-jammy` image's `gosu`, database tools and
`js-yaml` (ADR 0033 §2.2.8); Trivy and `audit.py`
both stop honouring it after that date. To read a red run: the summary of `locks`, the group of the image in
`images`; correct with `dev-tests/lock-dependencies.sh --upgrade-package X` or a new digest.

`.github/workflows/dev-tests.yml` runs one job per group in parallel on every push and pull request to
`master` and `gs1br/develop` (not for changes to `Documentation/` or Markdown files only), in strict mode. The `database`
job starts a `mongo:7` service container and runs the `portal` and `database` groups on it. `database` is
informative (`continue-on-error`) until it proves stable; `e2e` and `install` started that way and are
required since step 4 of item 2.3. The composite action
`.github/actions/dev-tests-setup` installs only what a job asks for and exports the variables: Python 3.12
and Node.js 24 as in the images; the Python packages of `dev-tests/requirements.txt` with `--require-hashes` (ADR 0033); `gs1encoder`, `epc-tds` and `ajv-dist` from the lock files of `dev-tests/node/` with `npm ci --ignore-scripts` (cache keyed by
the locks; `gs1encoder` at `docker-compose.yml`'s release); the portal's engine built by
`portal/tools/build-syntax-engine.sh` at that release, its source checked against the release's digest (cache keyed by the release and the script); Chromium (cache keyed by the Playwright version); GS1's suite at commit
`32597c1`; Ubuntu's nginx for the installer, nginx 1.30.7 from nginx.org for the proxy test; Docker
Compose v2.29.7, checked against its SHA-256 (ADR 0033 §2.11). Change a version there, in one place; the engine's release is not there but in
`docker-compose.yml`. Every action is named by commit with its release in a comment, the `mongo:7` service by digest
(ADR 0033); `.github/dependabot.yml` proposes their updates weekly.

`docs/screenshots.py` regenerates the images of the README and of the user guide, in English, from the real portal with example data (GS1 logo hidden). The e-mail images (`mail_images()`) are made with e-mail
switched on for them only, against the relay of `fake_smtp.py`. Commit only images that really changed.

## 14. How to extend

**A text of the interface.** Add the key to both locales of `i18n.js` (`pt-BR` and `en-GB`) and to every
`locales/<tag>.json` ([translation guide](translation-glossary.md); `test_i18n.py` fails on a language missing), use it
with `data-i18n` or `I18N.set()`. Server messages are codes: raise `ValidationError("my.code", param=…)` and add
`my.code` to every language.

**A feature, or a check.** Give the feature its row in `features.md` with the checks that prove it (*Checks*:
`` `program`: words of a check ``), then regenerate the inventory from a complete strict run and update the check
counts of section 13 ([ADR 0016](adr/0016-documentation-and-feature-inventory.md)):
`DEV_TESTS_STRICT=1 DEV_TESTS_INVENTORY=/tmp/inventory python3 -m pytest dev-tests -m "not database"` (twice for the
`docs` program, whose checks read the inventory), then `python3 dev-tests/docs/inventory.py build /tmp/inventory`.
`dev-tests/docs/test_docs.py` says what is out of step.

**A language.** Copy a locale block of `i18n.js`, translate it, add it to `SUPPORTED` and
`LOCALE_MATCHERS`; do the same in `web_pages.py` (`TEXT`, `LINK_TYPE_LABELS`) and `home/home.js`.

**A link type.** Add a row to `LINK_TYPES` in `gs1.py` and its name and description to `linkTypes` in both
locales; consider `activeLinkTypes` in `web_server/src/public/gs1resolver.json`.

**A primary key or qualifier** (a later dictionary). They come with the dictionary: update the engine (below)
and regenerate `gs1_dictionary.json`. Code is needed only when the new format has a shape or a linter
`key_validator()` / `qualifier_pattern()` do not know (the build stops and names it; the weekly issue says so):
add the check in `gs1.py` and its `.spec` kind in `readKey()` of `app.js`. Add `key.<AI>.*` / `qual.<AI>.*`
texts and a name in `PORTAL_EXCEPTIONS["key_names"]`; extend `dev-tests/portal/test_keys.py`.

**An API endpoint.** Add the route to the right section of `app.py` with `@require_login` and, for writes,
`@role_required("editor")`; call `check_access()` for every identifier; answer with `message()` codes;
log with `audit.info()` and `log_event()`; add tests; list it in this guide and in the README. Give it its row in
`ROUTES` of `dev-tests/portal/test_authz_matrix.py` — its gates, the request, and the kind of object it takes from an
organisation ([ADR 0071](adr/0071-adversarial-verification.md)): the program fails on a route without one.

**An EPC scheme or a new TDT release.** Copy the new definition files and tables into
`web_server/src/tdt/` (keeping `+` in the names) and update `manifest.json`; schemes before TDS 2.0 then
need no code. A `+` scheme needs code only for a Table F format or TDS 14.5 method that `_component()`
does not know; a `++` scheme only an entry in `PLUS_PLUS` while TDT has no artefact for it. Add its TDS
annex E vector to `test_epc_binary.py`.

**A Python dependency.** Add it to the service's `requirements.in` (and nothing to `requirements.txt` by hand), run
`dev-tests/lock-dependencies.sh` (needs uv and PyPI; `--upgrade-package X` moves one package, `--upgrade` all) and
commit the `.in` and `.txt` files of every service and of `dev-tests/` together; a test tool goes into
`dev-tests/requirements.in`. `test_supply_chain.py` fails on a lock out of step. A Dependabot proposal that changes a
service's lock alone fails there too: run the script on its branch ([ADR 0033](adr/0033-supply-chain.md)).

**A known vulnerability the supply-chain workflow reports.** Update first: `dev-tests/lock-dependencies.sh
--upgrade-package X` for a Python package (raise the `.in` specifier or pin when it excludes the correction), a new
digest of the same tag for an image, `npm install --package-lock-only` in both toolkits for an npm package; run every
development test. Only when no update is possible, add an entry to `.github/supply-chain/accepted.yaml` with the
reason, the review date and an expiry within 90 days.

**An image, an action or an npm package.** Name an image `name:tag@sha256:<digest>` (the digest of the multi-platform
index: `docker buildx imagetools inspect name:tag`), an action `owner/action@<commit>  # vX.Y.Z`, and install npm
packages from a committed `package-lock.json` with `npm ci --ignore-scripts`; never pipe a download into a shell.
Add the new directory to `.github/dependabot.yml`.

**The syntax engine.** The weekly job *GS1 Barcode Syntax Engine update check*
(`.github/workflows/engine-update.yml`) opens an issue when a newer release exists, with what changes in the
dictionary, the engine messages that need a translation and the portal's test results. To update, change the
release in one place, `x-gs1-syntax-engine` in `docker-compose.yml`; build the engine
(`portal/tools/build-syntax-engine.sh <dir>`), regenerate the dictionary (`python portal/tools/gen_dictionary.py
<dir>`) and the messages (`python portal/tools/gen_engine_messages.py <dir>`), add the new or changed messages to
both languages of `i18n.js` (`engine.*`; the English one is the engine's text, parameters as `{p1}`, `{p2}`…), lock the
new `gs1encoder` in both toolkits (`npm install --package-lock-only --save-exact gs1encoder@<release>` in
`web_server/src/gs1-digitallink-toolkit` and `data_entry_server/src/gs1-digitallink-toolkit`; the image build refuses a
lock of another release), run every test, commit; on the server `docker compose up -d --build`. Every image, the build script, CI and the tests
follow the one release (`test_deploy.py` fails when something holds a release of its own; `test_dictionary.py` and
`test_engine_messages.py` when a file was made from another or a message has no translation).

## 15. Conventions

- Code, comments, identifiers, commit messages and documents in British English; user-facing text in
  pt-BR and en-GB.
- Official variable names and behaviour kept; deliberate changes documented in the changelog.
- No organisation names or instance values in the code: `FQDN`, `RESOLVER_ORG_*`, `RESOLVER_CONTACT_*`.
- Secrets never printed or committed; `.env.example` holds development defaults only.
- One topic per commit, with a message explaining why; every test passes before delivery.
- Docstrings on every function written for the fork; the official functions keep their original form.
- Documentation in British English only; the interface's texts (`i18n.js`, `mailtexts.py`, `web_pages.py`) stay in
  pt-BR and en-GB.
