"""
The records in PostgreSQL (Documentation/adr/0083-official-postgresql-backend.md), against a real server: the real data
entry API (DB_BACKEND=postgres) creates its table and writes records through its routes, its writes guarded by the
document read (a stale write refused, finding F-009); the real resolver reads them (307, the linkset), reads only (it
creates no table), limits each statement to the request's time budget, answers 503 with Retry-After when the server
cannot be reached (ADR 0051, 0052) and never names the server in an answer (U-006); document ids keep a value's own
'_' (U-004); DATABASE_URL with .env.example's password is refused outside development.

  DEV_TESTS_POSTGRES_URL=postgresql://user:password@localhost:5432/db python dev-tests/resolver/test_postgres_backend.py

The database named must be a throw-away one: the program drops and creates the table gs1resolver in it.
"""
import copy
import os
import sys
import time
import types
from unittest import mock
from urllib.parse import urlsplit, urlunsplit

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))
URL = os.environ.get("DEV_TESTS_POSTGRES_URL", "")
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


if not URL:
    print("SKIP DEV_TESTS_POSTGRES_URL is not set: no PostgreSQL server to test against")
    sys.exit(0)

import psycopg  # noqa: E402

with psycopg.connect(URL, autocommit=True) as conn:
    conn.execute("DROP TABLE IF EXISTS gs1resolver")

SHARED = ("db_init", "postgres_db_init", "example_secrets", "service_db", "mongo_db_init", "bodies", "revision")
os.environ.update(DB_BACKEND="postgres", DATABASE_URL=URL, SESSION_TOKEN="tok", FQDN="localhost",
                  MONGO_URI="mongodb://unused")
GTIN, LOT = "09506000134352", "L1"

# ---------------------------------------------------------------- the data entry API on PostgreSQL
sys.path.insert(0, os.path.join(REPO, "data_entry_server", "src"))
from __init__ import create_app as data_entry_app  # noqa: E402
import data_entry_db  # noqa: E402
import data_entry_db_postgres  # noqa: E402
import data_entry_db_ids  # noqa: E402

entry = data_entry_app().test_client()
AUTH = {"Authorization": "Bearer tok"}
with psycopg.connect(URL) as conn:
    found = conn.execute("SELECT to_regclass('gs1resolver')").fetchone()[0]
check("the data entry API on DB_BACKEND=postgres: its back end selected, its table created at start",
      data_entry_db.read_document.__module__ == "data_entry_db_postgres" and found == "gs1resolver", found)
doc = {"anchor": f"/01/{GTIN}", "itemDescription": "Product", "defaultLinktype": "gs1:pip",
       "links": [{"linktype": "gs1:pip", "href": "https://example.com/pip", "title": "Page", "type": "text/html",
                  "hreflang": ["en"]}]}
r = entry.post("/api/new", json=doc, headers=AUTH)
check("POST /new: a record written to PostgreSQL", r.status_code in (200, 201), (r.status_code, r.get_data(as_text=True)[:200]))
batch = {**doc, "qualifiers": [{"10": LOT}], "itemDescription": "Batch",
         "links": [{**doc["links"][0], "href": "https://example.com/lot1"}]}
r = entry.post("/api/new", json=batch, headers=AUTH)
check("…a batch's record added to the same document", r.status_code in (200, 201), r.status_code)
r = entry.get(f"/api/01/{GTIN}", headers=AUTH)
records = r.get_json() if r.status_code == 200 else []
check("GET: both records read back", r.status_code == 200 and len(records) == 2, (r.status_code, records))
stored = data_entry_db.read_document(f"/01/{GTIN}")["data"]
changed = copy.deepcopy(stored)
changed["defaultLinktype"] = "gs1:pip"
changed["data"][0]["linkset"][0]["itemDescription"] = "Product, renamed"
check("a write from the document read: 200", data_entry_db.write_document_if_unchanged(changed, stored)["response_status"]
      == 200)
check("…a second write from the same, now stale, document: 409, the first write kept (F-009)",
      data_entry_db.write_document_if_unchanged(stored, stored)["response_status"] == 409
      and data_entry_db.read_document(f"/01/{GTIN}")["data"]["data"][0]["linkset"][0]["itemDescription"]
      == "Product, renamed")
check("…the document's members kept in their order", list(data_entry_db.read_document(f"/01/{GTIN}")["data"])
      == list(stored))
check("document ids: only the slash after the AI becomes '_' (U-004)", data_entry_db_ids.reformat_id_for_db("/8004/A_B")
      == "8004_A_B" and data_entry_db_ids.reformat_id_for_db("/8004/A/B") == "8004_A/B")
with mock.patch.object(data_entry_db_postgres, "get_pool", side_effect=psycopg.OperationalError("host db.internal:5432")):
    failed = data_entry_db_postgres.read_document(f"/01/{GTIN}")
check("a database error: 500 with a fixed text, the server not named (U-006)", failed["response_status"] == 500
      and "db.internal" not in failed["error"], failed)

# ---------------------------------------------------------------- the resolver on PostgreSQL
for name in [n for n in list(sys.modules) if n in SHARED or n.startswith(("data_entry", "__init__"))]:
    del sys.modules[name]
sys.path.pop(0)
sys.path.insert(0, os.path.join(REPO, "web_server", "src"))
import mongomock  # noqa: E402
import web_logic  # noqa: E402
import web_db  # noqa: E402
import postgres_db_init  # noqa: E402
import db_budget  # noqa: E402
import domains  # noqa: E402
import landing  # noqa: E402
import request_log  # noqa: E402
import web_pages  # noqa: E402

web_logic._call_gs1_toolkit = lambda s: True
PORTAL = mongomock.MongoClient()["resolver_portal"]
domains.MAP.database = lambda: PORTAL
landing.BRANDS.database = lambda: PORTAL
web_pages.APPEARANCE.database = lambda: PORTAL
request_log.WRITER.collection = lambda: mongomock.MongoClient()["resolver_log"]["requests"]
with mock.patch.dict(os.environ, {"RESOLVER_DB_TIMEOUT_MS": "1500"}):
    from __init__ import create_app as resolver_app  # noqa: E402
    resolver = resolver_app().test_client()
check("the resolver on DB_BACKEND=postgres: its back end selected", web_db.read_document.__module__ == "web_db_postgres")
r = resolver.get(f"/api/01/{GTIN}", headers={"Accept": "*/*"})
check("a scan: 307 to the link written by the data entry API", r.status_code == 307
      and r.headers.get("Location") == "https://example.com/pip", (r.status_code, r.headers.get("Location")))
r = resolver.get(f"/api/01/{GTIN}/10/{LOT}", headers={"Accept": "*/*"})
check("…the batch: its own link", r.headers.get("Location") == "https://example.com/lot1", r.headers.get("Location"))
r = resolver.get(f"/api/01/{GTIN}?linkType=linkset", headers={"Accept": "application/linkset+json"})
check("…the linkset", r.status_code == 200 and len((r.get_json() or {}).get("linkset", [])) == 1, r.status_code)
r = resolver.get("/api/01/09506000134376", headers={"Accept": "*/*"})
check("…a code nobody registered: 404", r.status_code == 404, r.status_code)
with postgres_db_init.get_pool().connection() as conn:
    timeout = conn.execute("SHOW statement_timeout").fetchone()[0]
check(f"each statement limited to the request's time budget, RESOLVER_DB_TIMEOUT_MS ({timeout})",
      timeout in ("1500ms", "1500"), timeout)

# the resolver creates no table: on a database without one, its reads fail (503), nothing is created
parts = urlsplit(URL)
with psycopg.connect(URL, autocommit=True) as conn:
    conn.execute("DROP TABLE gs1resolver")
r = resolver.get(f"/api/01/{GTIN}", headers={"Accept": "*/*"})
with psycopg.connect(URL) as conn:
    still = conn.execute("SELECT to_regclass('gs1resolver')").fetchone()[0]
check("the resolver only reads: without the table, 503 with Retry-After, and no table created", r.status_code == 503
      and r.headers.get("Retry-After") and still is None, (r.status_code, still))

# the server unreachable: 503 within the budget, nothing of the server in the answer
bad = urlunsplit(parts._replace(netloc=f"{parts.username}:{parts.password}@127.0.0.1:1"))
with mock.patch.dict(os.environ, {"DATABASE_URL": bad, "RESOLVER_DB_TIMEOUT_MS": "1000"}):
    postgres_db_init.init_postgres()
    started = time.monotonic()
    r = resolver.get(f"/api/01/{GTIN}", headers={"Accept": "*/*"})
    took = time.monotonic() - started
check(f"the server unreachable: 503 with Retry-After within the time budget ({took:.1f} s)", r.status_code == 503
      and r.headers.get("Retry-After") and took < 2.5, (r.status_code, took))
check("…the answer names no server", "127.0.0.1" not in r.get_data(as_text=True))
postgres_db_init.get_pool().close()

# the example password refused outside development
import example_secrets  # noqa: E402
with mock.patch.dict(os.environ, {"FQDN": "id.example.org",
                                  "DATABASE_URL": "postgresql://gs1resolver:gs1resolver@postgres-service:5432/resolver_ce"}):
    try:
        example_secrets.refuse(["DATABASE_URL"])
        refused = False
    except RuntimeError as exc:
        refused = "DATABASE_URL" in str(exc)
check("DATABASE_URL with the example password of .env.example: refused outside development", refused)

print(f"\n{'FAILED' if failures else 'ALL PASSED'}: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
