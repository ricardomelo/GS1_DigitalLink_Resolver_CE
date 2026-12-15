#!/usr/bin/env python3
"""
Export of an organisation's and an account's data (Documentation/adr/0085-data-export-and-import.md, delivery 1;
Documentation/export-format.md): who may ask for an organisation's archive (its administrators, a server administrator
for any one as support access, never an editor or another organisation's administrator), one export at a time, the
journal's events and the e-mail messages; the archive made by the worker, kept a day for the person who asked and listed
for a month; its manifest (format, version, every file's lines, bytes and SHA-256) and every file against its JSON
Schema; what each file holds (only the organisation's records, users, domains, brands and logos, forwarding rules,
single sign-on, API keys, daily counts and journal chains, the operator's for the operator); the journal's seals
checkable from the archive alone (a changed or a missing event found); no secret in any byte (password hashes, second
factors, sessions, single-use tokens, API keys and their hashes, the single sign-on secret, domain proof tokens); the
reader's refusals (not an archive, a later version, a wrong SHA-256); an account's archive.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; the worker is run
here, one job at a time, with a stand-in for the mail relay.

  pip install -r portal/requirements.txt mongomock jsonschema
  python dev-tests/portal/test_data_export.py
"""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta, timezone

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3493
ORIGIN = "https://id.example.org"
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_data_export_{os.getpid()}",
                  PORTAL_ORIGIN=ORIGIN, PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL=ORIGIN,
                  RESOLVER_ORG_NAME="Example Operator",
                  # mail on (messages are queued as jobs; the worker here hands them to a stand-in relay)
                  PORTAL_MAIL_HOST="127.0.0.1", PORTAL_MAIL_PORT="2599", PORTAL_MAIL_SECURITY="starttls",
                  PORTAL_MAIL_FROM="Link portal <noreply@example.org>")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import jsonschema  # noqa: E402
import mock_data_entry  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False, email="root@operator.example")
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401
import datatransfer  # noqa: E402
import forwarding  # noqa: E402
import jobs  # noqa: E402
import journal  # noqa: E402
import requestlog  # noqa: E402
import revision  # noqa: E402
import store  # noqa: E402
import tenants  # noqa: E402
import worker  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def gtin(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


def signed_in(name, password=None):
    client = portal.app.test_client()
    r = client.post("/portal/api/login", json={"username": name, "password": password or f"{name}-password-long"})
    assert r.status_code == 200, (name, r.get_json())
    return client


def record(value, word, qualifiers=None):
    return {"key": "01", "value": value, "description": f"{word} item", **({"qualifiers": qualifiers} if qualifiers else {}),
            "links": [{"linkType": "gs1:pip", "url": f"https://{word.lower()}.example/{value}", "hreflang": ["en"],
                       "title": f"{word} page"}]}


def png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 120, 200)).save(out, format="PNG")
    return out.getvalue()


SENT = []                         # the messages the worker handed to the stand-in relay


def fake_mail(job, reporter):
    SENT.append({"user": job["user"], "template": job.get("template"), "text": job.get("text") or ""})
    reporter.finish(remove=("text", "html"))


WORKER = worker.Worker({**portal.JOB_RUNNERS, "mail": fake_mail}, "external")


def run_jobs():
    while WORKER.run_once():
        pass


def unzip(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {name: z.read(name) for name in z.namelist()}


def lines(files: dict, name: str) -> list[dict]:
    return [json.loads(line) for line in files[name].decode().splitlines() if line.strip()]


SCHEMAS = {}


def schema_problems(kind: str, files: dict) -> list[str]:
    """Every file of an archive against its JSON Schema (a JSON Lines file line by line)."""
    found = []
    for name, data in files.items():
        schema_file = datatransfer.schema_name(kind, name)
        if schema_file is None:
            continue
        path = os.path.join(datatransfer.SCHEMA_DIR, schema_file)
        if not os.path.exists(path):
            found.append(f"{name}: no schema {schema_file}")
            continue
        schema = SCHEMAS.setdefault(path, json.load(open(path, encoding="utf-8")))
        validator = jsonschema.Draft202012Validator(schema)
        values = [json.loads(data)] if not name.endswith(".jsonl") else \
            [json.loads(line) for line in data.decode().splitlines() if line.strip()]
        for i, value in enumerate(values):
            for error in validator.iter_errors(value):
                found.append(f"{name}[{i}] {list(error.path)}: {error.message[:120]}")
    return found


# ===================================================================================================== the scopes
A1, A2, B1 = "7891234", "7895678", "7898357"
ACME_1, ACME_2, BETA_1, OPER_1 = gtin("0789123450001"), gtin("0789567850002"), gtin("0789835741001"), gtin("0950600013435")
acme = tenants.create("Açme Foods", [A1, A2], "root")
beta = tenants.create("Betanova Pharma", [B1], "root")
A_ID, B_ID = acme["id"], beta["id"]
users.create("ana", "ana-password-long", "admin", tenant=A_ID, must_change=False, email="ana@acme.example")
users.create("ari", "ari-password-long", "admin", tenant=A_ID, must_change=False, email="ari@acme.example")
users.create("edu", "edu-password-long", "editor", tenant=A_ID, must_change=False, email="edu@acme.example")
users.create("carla", None, "reader", tenant=A_ID, email="carla@acme.example")          # invited, a token kept
users.create("bia", "bia-password-long", "admin", tenant=B_ID, must_change=False, email="bia@betanova.example")
ana, ari, edu, bia, root = (signed_in(n) for n in ("ana", "ari", "edu", "bia", "root"))
TOTP_MARKER = "TOTPSECRETMARKER7Q"        # a second factor set up after the sign-in (its secret must never leave)
store.col("users").update_one({"_id": "ana"}, {"$set": {"totp": {"secret": {"sealed": TOTP_MARKER}, "codes": ["c0de"],
                                                                 "since": store.now()}}})
for client, args in ((edu, (ACME_1, "Acme")), (edu, (ACME_1, "Acme", "/10/L1")), (edu, (ACME_2, "Acme")),
                     (bia, (BETA_1, "Betanova")), (root, (OPER_1, "Operator"))):
    r = client.post("/portal/api/record", json=record(*args))
    assert r.status_code in (200, 201), (args, r.get_json())
r = ana.post("/portal/api/keys", json={"name": "Acme ERP", "scopes": ["records:read"], "days": 30})
assert r.status_code == 201, r.get_json()
ANA_KEY, ANA_KEY_ID = r.get_json()["key"], r.get_json()["item"]["id"]
r = bia.post("/portal/api/keys", json={"name": "Beta sync", "scopes": ["records:read"], "days": 30})
assert r.status_code == 201, r.get_json()
BIA_KEY_ID = r.get_json()["item"]["id"]
r = ana.post("/portal/api/domains", json={"domain": "scan.acme.example", "mode": "direct"})
assert r.status_code == 201, r.get_json()
r = ana.put(f"/portal/api/branding/{A1}", json={"name": "Acme brand", "logo": base64.b64encode(png()).decode()})
assert r.status_code == 200, r.get_json()
r = bia.put(f"/portal/api/branding/{B1}", json={"name": "Beta brand"})
assert r.status_code == 200, r.get_json()
forwarding.save_rule(A2, {"target": "https://resolver.other.example", "mode": "path", "enabled": True}, "root", set(), True)
forwarding.save_rule(B1, {"target": "https://resolver.beta.example", "mode": "path", "enabled": True}, "root", set(), True)
SSO_SECRET = "SSOCLIENTSECRETMARKER9"
store.col("sso").insert_one({"_id": A_ID, "issuer": "https://login.acme.example", "clientId": "acme-portal",
                             "clientSecret": SSO_SECRET, "domains": ["acme.example"], "enabled": False,
                             "token": "ssoprooftoken" + "0" * 19, "proofs": [{"domain": "acme.example", "how": "dns"}]})
r = ana.put("/portal/api/organisation/details", json={"tenant": A_ID, "details": {
    "legalName": "Açme Foods Ltda", "country": "BR", "locality": "São Paulo", "published": True}})
assert r.status_code == 200, r.get_json()
r = ana.put("/portal/api/resolution/strict", json={"tenant": A_ID, "enabled": True})
assert r.status_code == 200, r.get_json()
DAY = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()
for cp, value in ((A1, ACME_1), (B1, BETA_1)):
    requestlog.daily().insert_one({"_id": f"{DAY}|01|{value}", "day": DAY, "ai": "01", "v": value, "cp": cp, "total": 7,
                                   "automated": 0, "ms": 70, "msMax": 20, "outcome": {"redirect": 7}, "device": {},
                                   "form": {}, "language": [["en", 7]], "linkType": [], "browser": {}, "country": {},
                                   "place": [], "run": "r", "expiresAt": datetime(2099, 1, 1)})

# ===================================================================================================== who may ask
r = edu.post("/portal/api/organisation/export", json={"tenant": A_ID})
check("an editor may not export the organisation (403 access.role)",
      r.status_code == 403 and r.get_json()["code"] == "access.role", r.get_json())
r = ana.post("/portal/api/organisation/export", json={"tenant": B_ID})
check("an organisation's administrator may not export another organisation (422 tenants.unknown)",
      r.status_code == 422 and r.get_json()["code"] == "tenants.unknown", r.get_json())
r = ana.post("/portal/api/organisation/export", json={"tenant": "operator"})
check("nor the operator's codes", r.status_code == 422, r.get_json())
r = ana.get(f"/portal/api/organisation/exports?tenant={B_ID}")
check("nor list another organisation's exports", r.status_code == 422, r.get_json())
check("nobody signed in: 401", portal.app.test_client().post("/portal/api/organisation/export", json={
    "tenant": A_ID}, headers={"Origin": ORIGIN}).status_code == 401)

r = ana.post("/portal/api/organisation/export", json={"tenant": A_ID})
body = r.get_json()
check("the organisation's administrator asks for its archive: 202 dataExport.started, queued",
      r.status_code == 202 and body["code"] == "dataExport.started" and body["export"]["state"] == "queued", body)
TOKEN = body["export"]["id"]
r = ari.post("/portal/api/organisation/export", json={"tenant": A_ID})
check("one export at a time per organisation: 409 dataExport.running",
      r.status_code == 409 and r.get_json()["code"] == "dataExport.running", r.get_json())
event = store.col("journal").find_one({"action": "data-export", "user": "ana"})
check("the request is in the organisation's trail (data-export, organisation)",
      event and event.get("tenant") == A_ID and event.get("detail") == "organisation" and not event.get("byOperator"),
      event)
r = ana.get(f"/portal/api/organisation/exports/{TOKEN}")
check("not downloadable before it is ready (410 dataExport.gone)", r.status_code == 410, r.get_json())

run_jobs()
job = store.col("jobs").find_one({"_id": TOKEN})
now = store.now()
check("the worker made the archive: finished, its size and SHA-256 kept",
      job["state"] == "finished" and job.get("size", 0) > 0 and len(job.get("sha256", "")) == 64, job.get("state"))
check("the file lasts 24 hours, the export's row 30 days",
      timedelta(hours=23) < job["fileUntil"] - now <= timedelta(hours=24)
      and timedelta(days=29) < job["expiresAt"] - now <= timedelta(days=30), (job.get("fileUntil"), job.get("expiresAt")))
chunks = list(store.col("export_files").find({"export": TOKEN}))
check("the archive is kept in export_files with the file's expiry (TTL)",
      chunks and all(c["expiresAt"] == job["fileUntil"] for c in chunks), len(chunks))
ready = [m for m in SENT if m["template"] == "data-export-ready"]
check("the person who asked is told it is ready, with the link to the organisation's page",
      len(ready) == 1 and ready[0]["user"] == "ana" and f"{ORIGIN}/portal/#organisation" in ready[0]["text"]
      and "?id=" not in ready[0]["text"], ready)

rows = ana.get(f"/portal/api/organisation/exports?tenant={A_ID}").get_json()["exports"]
check("the list shows it ready, with the link, for who asked",
      rows and rows[0]["state"] == "finished" and rows[0]["download"] and rows[0]["id"] == TOKEN
      and rows[0]["by"] == "ana" and rows[0]["size"] == job["size"] and not rows[0]["support"], rows)
rows = ari.get(f"/portal/api/organisation/exports?tenant={A_ID}").get_json()["exports"]
check("another administrator of the organisation sees it, without its link",
      rows and rows[0]["id"] is None and not rows[0]["download"] and rows[0]["state"] == "finished", rows)
r = ari.get(f"/portal/api/organisation/exports/{TOKEN}")
check("…and may not download it (404)", r.status_code == 404, r.status_code)
r = root.get(f"/portal/api/organisation/exports/{TOKEN}")
check("nor may a server administrator (404)", r.status_code == 404, r.status_code)

r = ana.get(f"/portal/api/organisation/exports/{TOKEN}")
check("who asked downloads it: a ZIP named after the organisation and the day",
      r.status_code == 200 and r.mimetype == "application/zip"
      and f'filename="acme-foods-{now.date().isoformat()}.gs1suite.zip"' in r.headers.get("Content-Disposition", ""),
      (r.status_code, r.headers.get("Content-Disposition")))
ARCHIVE = r.data
check("the download is in the organisation's trail (data-export-download)",
      store.col("journal").find_one({"action": "data-export-download", "user": "ana", "tenant": A_ID}) is not None)
FILES = unzip(ARCHIVE)

# ===================================================================================================== the manifest
manifest = json.loads(FILES["manifest.json"])
check("manifest: the format, version 1, an organisation's archive, who made it and where",
      manifest["format"] == "gs1-resolver-suite-export" and manifest["version"] == 1
      and manifest["kind"] == "organisation" and manifest["madeBy"] == "ana" and manifest["installation"] == "id.example.org"
      and manifest["organisation"] == {"id": A_ID, "name": "Açme Foods"}, {k: manifest[k] for k in manifest if k != "files"})
listed = {f["name"]: f for f in manifest["files"]}
check("manifest: every file of the ZIP is listed, and every listed file is in the ZIP",
      set(listed) == set(FILES) - {"manifest.json"}, sorted(set(listed) ^ (set(FILES) - {"manifest.json"})))
check("manifest: the twelve files of an organisation's archive, and the logo",
      set(datatransfer.ORGANISATION_FILES) | {f"brands/{A1}.png"} == set(listed), sorted(listed))
import hashlib  # noqa: E402
wrong = [n for n, f in listed.items() if hashlib.sha256(FILES[n]).hexdigest() != f["sha256"] or len(FILES[n]) != f["bytes"]
         or ("lines" in f and FILES[n].count(b"\n") != f["lines"])]
check("manifest: each file's SHA-256, bytes and lines are the file's", not wrong, wrong)
problems = schema_problems("organisation", FILES)
check("every file holds to its JSON Schema (export_schema/v1)", not problems, problems[:8])
check("a schema for every file of both kinds", all(
    os.path.exists(os.path.join(datatransfer.SCHEMA_DIR, datatransfer.schema_name(kind, name)))
    for kind, names in (("organisation", datatransfer.ORGANISATION_FILES), ("account", datatransfer.ACCOUNT_FILES))
    for name in names + ("manifest.json",)))

# ===================================================================================================== what it holds
organisation = json.loads(FILES["organisation.json"])
check("organisation.json: name, prefixes, details and the strict mode",
      organisation["name"] == "Açme Foods" and organisation["prefixes"] == [A1, A2]
      and organisation["details"]["values"].get("legalName") == "Açme Foods Ltda"
      and organisation["strictMode"]["enabled"] is True and organisation["strictMode"]["updatedBy"] == "ana",
      organisation)
records = lines(FILES, "records.jsonl")
stored = {(e["anchor"], json.dumps(e.get("qualifiers") or [])): e for v in (ACME_1, ACME_2)
          for e in mock_data_entry.v3(f"01_{v}")}
check("records.jsonl: the organisation's three records, of both its prefixes, nobody else's",
      sorted((x["anchor"], json.dumps(x.get("qualifiers") or [])) for x in records) == sorted(stored), records)
check("records.jsonl: each record as the data entry API returns it, with its revision",
      all(x["revision"] == revision.of(stored[(x["anchor"], json.dumps(x.get("qualifiers") or []))]) and
          {k: v for k, v in x.items() if k != "revision"} == stored[(x["anchor"], json.dumps(x.get("qualifiers") or []))]
          for x in records), records[:1])
meta_lines = lines(FILES, "record-meta.jsonl")
check("record-meta.jsonl: who made each record (edu), for the three",
      len(meta_lines) == 3 and all(m["createdBy"] == "edu" for m in meta_lines)
      and {m["qpath"] for m in meta_lines} == {"", "/10/L1"}, meta_lines)
people = lines(FILES, "users.jsonl")
check("users.jsonl: the organisation's four users, nobody else's",
      sorted(p["username"] for p in people) == ["ana", "ari", "carla", "edu"], [p["username"] for p in people])
check("users.jsonl: only the listed fields",
      all(set(p) <= {"username", *datatransfer.USER_FIELDS} for p in people), [sorted(p) for p in people])
check("domains.jsonl: its domain, without its proof token",
      [d["name"] for d in lines(FILES, "domains.jsonl")] == ["scan.acme.example"]
      and all("token" not in d for d in lines(FILES, "domains.jsonl")), lines(FILES, "domains.jsonl"))
brands = lines(FILES, "brands.jsonl")
check("brands.jsonl and the logo: its brand, the logo byte for byte",
      [b["prefix"] for b in brands] == [A1] and brands[0]["logo"]["file"] == f"brands/{A1}.png"
      and FILES[f"brands/{A1}.png"] == bytes(store.col("branding").find_one({"_id": A1})["logo"]["data"]), brands)
check("forwarding.jsonl: the rule of its prefix only",
      [x["prefix"] for x in lines(FILES, "forwarding.jsonl")] == [A2], lines(FILES, "forwarding.jsonl"))
sso_json = json.loads(FILES["sso.json"])
check("sso.json: issuer, client and domains, no secret, token or proofs",
      sso_json["issuer"] == "https://login.acme.example" and sso_json["clientId"] == "acme-portal"
      and not {"clientSecret", "token", "proofs"} & set(sso_json), sso_json)
keys = lines(FILES, "api-keys.jsonl")
check("api-keys.jsonl: its key, without its hash",
      [k["id"] for k in keys] == [ANA_KEY_ID] and "hash" not in keys[0], keys)
counts = lines(FILES, "request-counts.jsonl")
check("request-counts.jsonl: the daily counts of its keys only, without internal markers",
      [(c["cp"], c["total"]) for c in counts] == [(A1, 7)] and not {"_id", "run", "expiresAt"} & set(counts[0]), counts)
events = lines(FILES, "journal.jsonl")
check("journal.jsonl: the organisation's chains only",
      events and all(e["chain"].startswith(A_ID + "/") and e.get("tenant") == A_ID for e in events)
      and {e["chain"] for e in events} == set(journal.chains(A_ID)), sorted({e["chain"] for e in events}))
check("journal.jsonl: every event of those chains written before the export",
      len(events) == store.col("journal").count_documents({"chain": {"$in": journal.chains(A_ID)},
                                                           "at": {"$lte": job["finishedAt"]}}) >= 10, len(events))
check("journal.jsonl: the seals check out from the archive alone", datatransfer.check_chain(events) is None,
      datatransfer.check_chain(events))
heads = {h["chain"]: h for h in lines(FILES, "journal-heads.jsonl")}
last = {}
for e in events:
    last[e["chain"]] = e
check("journal-heads.jsonl: each chain's head is its last exported event",
      set(heads) == set(last) and all(heads[c]["seq"] == last[c]["seq"] and heads[c]["hash"] == last[c]["hash"]
                                      for c in heads), heads)
changed = json.loads(json.dumps(events))
target = next(i for i, e in enumerate(changed) if e["action"] == "create")
changed[target]["detail"] = "rewritten"
check("a changed event is found (hash)", (datatransfer.check_chain(changed) or {}).get("kind") == "hash",
      datatransfer.check_chain(changed))
record_chain = [e for e in events if e["chain"] == f"{A_ID}/record"]
check("a missing event is found (gap)", len(record_chain) >= 3 and (datatransfer.check_chain(
    [e for e in events if e is not record_chain[1]]) or {}).get("kind") == "gap")
relinked = json.loads(json.dumps(events))
second = next(i for i, e in enumerate(relinked) if e["chain"] == f"{A_ID}/record" and e["seq"] == record_chain[1]["seq"])
relinked[second]["prev"] = "0" * 64
relinked[second]["hash"] = journal.content_hash(relinked[second])
check("a broken link is found (prev)", (datatransfer.check_chain(relinked) or {}).get("kind") == "prev",
      datatransfer.check_chain(relinked))

# ===================================================================================================== no secret leaves
secrets = {"TOTP secret": TOTP_MARKER, "API key": ANA_KEY, "API key's secret": ANA_KEY.split(".", 1)[1],
           "single sign-on secret": SSO_SECRET, "single sign-on proof token": "ssoprooftoken"}
for name in ("ana", "ari", "edu", "carla"):
    account = store.col("users").find_one({"_id": name})
    if account.get("hash"):
        secrets[f"{name}'s password hash"] = account["hash"]
        secrets[f"{name}'s password"] = f"{name}-password-long"
for doc in store.col("api_keys").find({"tenant": A_ID}):
    secrets[f"key {doc['_id']}'s hash"] = doc["hash"]
for doc in store.col("domains").find():
    if doc.get("token"):
        secrets[f"domain {doc['name']}'s token"] = doc["token"]
for doc in store.col("sessions").find():
    secrets[f"session of {doc['user']}"] = doc["_id"]
for doc in store.col("tokens").find():
    secrets[f"{doc.get('purpose')} token"] = doc["_id"]
    for field in ("hash", "token", "digest"):
        if isinstance(doc.get(field), str):
            secrets[f"{doc.get('purpose')} token's {field}"] = doc[field]
check("the secrets looked for are there to be found (sessions, an invitation, hashes)",
      any(k.startswith("session of") for k in secrets) and any("token" in k for k in secrets)
      and "carla's password hash" not in secrets, sorted(secrets))
everything = b"\n".join(FILES.values()) + ARCHIVE
found = [name for name, value in secrets.items() if value.encode() in everything]
check("no secret in any byte of the archive, nor of any file in it", not found, found)

# ===================================================================================================== the reader's refusals
fh = io.BytesIO(ARCHIVE)
z, read = datatransfer.read_manifest(fh)
check("the reader opens the archive and checks every file", read["kind"] == "organisation" and z.namelist())


def refused(data: bytes):
    try:
        datatransfer.read_manifest(io.BytesIO(data))
    except datatransfer.ArchiveError as exc:
        return exc.code
    return None


def rezip(files: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return out.getvalue()


check("not a ZIP: dataImport.notArchive", refused(b"PK not a zip") == "dataImport.notArchive")
check("a ZIP without a manifest: dataImport.notArchive",
      refused(rezip({k: v for k, v in FILES.items() if k != "manifest.json"})) == "dataImport.notArchive")
later = json.loads(FILES["manifest.json"])
later["version"] = 2
check("a later version: dataImport.laterVersion",
      refused(rezip({**FILES, "manifest.json": json.dumps(later).encode()})) == "dataImport.laterVersion")
check("a file changed after the export: dataImport.checksum",
      refused(rezip({**FILES, "users.jsonl": FILES["users.jsonl"].replace(b"edu", b"eve")})) == "dataImport.checksum")
check("a file missing: dataImport.fileMissing",
      refused(rezip({k: v for k, v in FILES.items() if k != "sso.json"})) == "dataImport.fileMissing")

# ===================================================================================================== a server administrator
SENT.clear()
r = root.post("/portal/api/organisation/export", json={"tenant": B_ID})
check("a server administrator exports any organisation: 202, marked support access",
      r.status_code == 202 and r.get_json()["export"]["support"] is True, r.get_json())
B_TOKEN = r.get_json()["export"]["id"]
event = store.col("journal").find_one({"action": "data-export", "user": "root", "tenant": B_ID})
check("…in that organisation's trail, as the operator's, support access",
      event and event.get("byOperator") and event.get("detail") == "organisation support-access", event)
run_jobs()
told = [m for m in SENT if m["template"] == "data-export-support"]
check("…and its administrators are told by e-mail (data-export-support)",
      [m["user"] for m in told] == ["bia"] and "root" in told[0]["text"] and "Betanova Pharma" in told[0]["text"], told)
ready = [m for m in SENT if m["template"] == "data-export-ready"]
check("the server administrator's link names the organisation",
      ready and ready[0]["user"] == "root" and f"#organisation?id={B_ID}" in ready[0]["text"], ready)
rows = bia.get(f"/portal/api/organisation/exports?tenant={B_ID}").get_json()["exports"]
check("the organisation's administrators see it in the list, marked support access, without the link",
      rows and rows[0]["support"] and rows[0]["by"] == "root" and not rows[0]["download"], rows)
b_files = unzip(root.get(f"/portal/api/organisation/exports/{B_TOKEN}").data)
check("Betanova's archive: its record, user, key, brand and rule, none of Açme's",
      [x["anchor"] for x in lines(b_files, "records.jsonl")] == [f"/01/{BETA_1}"]
      and [p["username"] for p in lines(b_files, "users.jsonl")] == ["bia"]
      and [k["id"] for k in lines(b_files, "api-keys.jsonl")] == [BIA_KEY_ID]
      and [b["prefix"] for b in lines(b_files, "brands.jsonl")] == [B1]
      and [x["prefix"] for x in lines(b_files, "forwarding.jsonl")] == [B1]
      and json.loads(b_files["sso.json"]) is None and b"Acme" not in b"".join(b_files.values()),
      {n: b_files[n][:120] for n in ("records.jsonl", "users.jsonl")})
r = root.post("/portal/api/organisation/export", json={"tenant": "operator"})
check("a server administrator exports the operator's codes (not support access)",
      r.status_code == 202 and r.get_json()["export"]["support"] is False, r.get_json())
O_TOKEN = r.get_json()["export"]["id"]
run_jobs()
o_files = unzip(root.get(f"/portal/api/organisation/exports/{O_TOKEN}").data)
o_org = json.loads(o_files["organisation.json"])
check("the operator's archive: its record and its users only, marked operator",
      [x["anchor"] for x in lines(o_files, "records.jsonl")] == [f"/01/{OPER_1}"]
      and [p["username"] for p in lines(o_files, "users.jsonl")] == ["root"]
      and o_org["operator"] is True and o_org["id"] == "operator"
      and all(e["chain"].startswith("operator/") for e in lines(o_files, "journal.jsonl")), o_org)
check("the operator's archive holds to the schemas", not schema_problems("organisation", o_files),
      schema_problems("organisation", o_files)[:5])

# ===================================================================================================== after a day
# MongoDB's TTL monitor runs about once a minute: the date is checked on reading too (the portal's clock a day on, the
# chunks still stored)
real_now = store.now
store.now = lambda: real_now() + timedelta(hours=25)
try:
    check("an archive past its day is not handed out, even while its chunks are still stored",
          datatransfer.load(TOKEN) is None and store.col("export_files").count_documents({"export": TOKEN}) > 0)
finally:
    store.now = real_now
check("…and is handed out within its day", datatransfer.load(TOKEN) == ARCHIVE)
store.col("export_files").update_many({"export": TOKEN}, {"$set": {"expiresAt": store.now() - timedelta(seconds=1)}})
store.col("jobs").update_one({"_id": TOKEN}, {"$set": {"fileUntil": store.now() - timedelta(seconds=1)}})
r = ana.get(f"/portal/api/organisation/exports/{TOKEN}")
check("after its day the archive is gone: 410 dataExport.gone",
      r.status_code == 410 and r.get_json()["code"] == "dataExport.gone" and r.get_json()["params"]["hours"] == 24,
      r.get_json())
rows = ana.get(f"/portal/api/organisation/exports?tenant={A_ID}").get_json()["exports"]
check("…and the list shows it expired, without the link",
      rows and rows[0]["expired"] and not rows[0]["download"] and rows[0]["until"] is None, rows)
r = ana.post("/portal/api/organisation/export", json={"tenant": A_ID})
check("another export may be asked for once the first is done", r.status_code == 202, r.get_json())

# ===================================================================================================== an account's archive
r = ana.post("/portal/api/record", json=record(gtin("0789123450099"), "Acme"))     # a record change of ana's own
assert r.status_code in (200, 201), r.get_json()
r = ana.post("/portal/api/account/export", json={})
check("Options → Your data: a ZIP of the person's data, at once",
      r.status_code == 200 and r.mimetype == "application/zip"
      and f'filename="ana-{now.date().isoformat()}.gs1suite.zip"' in r.headers.get("Content-Disposition", ""),
      (r.status_code, r.headers.get("Content-Disposition")))
mine = unzip(r.data)
m = json.loads(mine["manifest.json"])
check("account archive: its manifest and files",
      m["kind"] == "account" and m["account"] == {"username": "ana"}
      and {f["name"] for f in m["files"]} == set(datatransfer.ACCOUNT_FILES), m)
check("account archive: every file holds to its JSON Schema", not schema_problems("account", mine),
      schema_problems("account", mine)[:5])
profile = json.loads(mine["profile.json"])
check("profile.json: the profile, the organisation, the second factor on",
      profile["username"] == "ana" and profile["email"] == "ana@acme.example" and profile["role"] == "admin"
      and profile["organisation"] == {"id": A_ID, "name": "Açme Foods"} and profile["secondFactor"] is True, profile)
sessions_lines = lines(mine, "sessions.jsonl")
check("sessions.jsonl: the open sessions, without their ids",
      sessions_lines and all("id" not in s and s["via"] == "password" for s in sessions_lines), sessions_lines)
check("api-keys.jsonl: the keys the person created", [k["id"] for k in lines(mine, "api-keys.jsonl")] == [ANA_KEY_ID])
own = lines(mine, "journal.jsonl")
check("journal.jsonl: the person's own events, a record change too, without records' contents",
      own and all(e["user"] == "ana" and "doc" not in e for e in own) and any(e["action"] == "create" for e in own)
      and len(own) == store.col("journal").count_documents({"user": "ana"}) - 1, len(own))
mine_bytes = b"\n".join(mine.values()) + r.data
found = [name for name, value in secrets.items() if value.encode() in mine_bytes]
check("account archive: no secret in any byte", not found, found)
check("the account's export is in the person's own trail",
      store.col("journal").find_one({"action": "data-export", "user": "ana", "detail": "account", "tenant": A_ID}))
r = edu.post("/portal/api/account/export", json={})
check("an editor has an archive of their own too, without anyone else's keys",
      r.status_code == 200 and lines(unzip(r.data), "api-keys.jsonl") == []
      and json.loads(unzip(r.data)["profile.json"])["username"] == "edu")
check("nobody signed in: no account archive (401)", portal.app.test_client().post(
    "/portal/api/account/export", json={}, headers={"Origin": ORIGIN}).status_code == 401)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
