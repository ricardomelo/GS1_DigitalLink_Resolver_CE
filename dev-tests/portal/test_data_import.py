#!/usr/bin/env python3
"""
Import of an organisation's archive (Documentation/adr/0085-data-export-and-import.md §5, delivery 2;
Documentation/export-format.md): server administrators only, never during support access; the archive sent in parts
and checked before anything (its size, entries, paths and expansion, its manifest and every file's SHA-256, every
line against its JSON Schema: the portal's own checker agrees with the jsonschema library); where it may go (a new
organisation whose prefixes nobody holds, an existing one whose prefixes hold the archive's, the operator's archive
into the operator's codes); the preview, nothing written, with what each part would add, what is identical, what
differs and what is refused and why; the import as a job, its numbers those of the preview: the organisation made
with its settings, users without a password (invited), domains as claims to prove again, brands and logos,
forwarding rules, single sign-on switched off without its secret, request counts of the days absent, records through
the editor's checks with who made them; nothing overwritten unless the records that differ are replaced, and then
not one changed since the preview (If-Match); the archive's journal kept apart, read only, verifiable from its own
hashes and shown under its origin in the audit trail; the live trail records the import with its reason.

The "other installation" is this one with its databases and the data entry stand-in emptied after the export.
Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; the worker is run
here, one job at a time, with a stand-in for the mail relay.

  pip install -r portal/requirements.txt mongomock jsonschema
  python dev-tests/portal/test_data_import.py
"""
import base64
import copy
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
DATA_ENTRY_PORT = 3495
ORIGIN = "https://id.example.org"
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_data_import_{os.getpid()}",
                  PORTAL_ORIGIN=ORIGIN, PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL=ORIGIN,
                  RESOLVER_ORG_NAME="Example Operator",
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
import dataimport  # noqa: E402
import datatransfer  # noqa: E402
import forwarding  # noqa: E402
import journal  # noqa: E402
import requestlog  # noqa: E402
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


def record(value, word, qualifiers=None, **more):
    return {"key": "01", "value": value, "description": f"{word} item", **({"qualifiers": qualifiers} if qualifiers else {}),
            "links": [{"linkType": "gs1:pip", "url": f"https://{word.lower()}.example/{value}", "hreflang": ["en"],
                       "title": f"{word} page"}], **more}


def png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 120, 200)).save(out, format="PNG")
    return out.getvalue()


SENT = []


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


def rezip(files: dict, compression=zipfile.ZIP_DEFLATED) -> bytes:
    """An archive of these files, its manifest made again so that every SHA-256 and count holds."""
    files = dict(files)
    manifest = json.loads(files.pop("manifest.json"))
    import hashlib
    entries = []
    for name, data in files.items():
        entry = {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if name.endswith(".jsonl"):
            entry["lines"] = data.count(b"\n")
        entries.append(entry)
    manifest["files"] = entries
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=compression) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        zf.writestr("manifest.json", json.dumps(manifest).encode())
    return out.getvalue()


def jsonl(objects) -> bytes:
    return b"".join((json.dumps(o, ensure_ascii=False) + "\n").encode() for o in objects)


def upload(client, data: bytes, part: int = datatransfer.PART_BYTES):
    """Sends an archive in parts; returns the upload's id (or the refusal's answer)."""
    upload_id = None
    for index, start in enumerate(range(0, len(data), part)):
        body = {"index": index, "data": base64.b64encode(data[start:start + part]).decode()}
        if upload_id:
            body["upload"] = upload_id
        r = client.post("/portal/api/organisation/import/parts", json=body)
        if r.status_code != 200:
            return r
        upload_id = r.get_json()["upload"]
    return upload_id


def checked(client, data: bytes):
    up = upload(client, data)
    if not isinstance(up, str):
        return up, None
    return client.post("/portal/api/organisation/import/check", json={"upload": up}), up


def preview(client, up, target, name=None):
    r = client.post("/portal/api/organisation/import/preview", json={"upload": up, "target": target,
                                                                    **({"name": name} if name else {})})
    if r.status_code != 202:
        return r, None
    token = r.get_json()["token"]
    run_jobs()
    return client.get(f"/portal/api/organisation/import/{token}"), token


def apply(client, token, replace=False, reason="Moved from the old installation.", **more):
    r = client.post("/portal/api/organisation/import/apply", json={"token": token, "replace": replace,
                                                                  "reason": reason, **more})
    if r.status_code != 202:
        return r, None
    applied = r.get_json()["token"]
    run_jobs()
    return client.get(f"/portal/api/organisation/import/{applied}"), applied


def refusal(client, data: bytes):
    """The code an archive is refused with at step 1 (None when it is taken)."""
    r, _ = checked(client, data)
    return None if r.status_code == 200 else r.get_json().get("code")


def entries_of(value):
    return mock_data_entry.v3(f"01_{value}") if f"01_{value}" in mock_data_entry.DB else []


# ===================================================================================================== the source
A1, A2, B1 = "7891234", "7895678", "7898357"
ACME_1, ACME_2, ACME_3, BETA_1 = (gtin("0789123450001"), gtin("0789567850002"), gtin("0789123450003"),
                                  gtin("0789835741001"))
acme = tenants.create("Açme Foods", [A1, A2], "root")
beta = tenants.create("Betanova Pharma", [B1], "root")
A_ID, B_ID = acme["id"], beta["id"]
users.create("ana", "ana-password-long", "admin", tenant=A_ID, must_change=False, email="ana@acme.example")
users.create("edu", "edu-password-long", "editor", tenant=A_ID, must_change=False, email="edu@acme.example",
             prefixes=[A1])
users.create("ivo", "ivo-password-long", "reader", tenant=A_ID, must_change=False)          # no address
users.create("bia", "bia-password-long", "admin", tenant=B_ID, must_change=False, email="bia@betanova.example")
ana, edu, bia, root = (signed_in(n) for n in ("ana", "edu", "bia", "root"))
for args, more in (((ACME_1, "Acme"), {}), ((ACME_1, "Acme", "/10/L1"), {}), ((ACME_2, "Acme"), {}),
                   ((ACME_3, "Acme"), {"landingPage": True})):
    r = (edu if args[0] != ACME_2 else ana).post("/portal/api/record", json=record(*args, **more))
    assert r.status_code in (200, 201), (args, r.get_json())
r = bia.post("/portal/api/record", json=record(BETA_1, "Betanova"))
assert r.status_code in (200, 201), r.get_json()
r = edu.post("/portal/api/record/switch", json={"key": "01", "value": ACME_1, "qualifiers": {"10": "L1"}, "off": True})
assert r.status_code == 200, r.get_json()
r = ana.post("/portal/api/keys", json={"name": "Acme ERP", "scopes": ["records:read"], "days": 30})
assert r.status_code == 201, r.get_json()
r = ana.post("/portal/api/domains", json={"domain": "scan.acme.example", "mode": "direct"})
assert r.status_code == 201, r.get_json()
r = ana.put(f"/portal/api/branding/{A1}", json={"name": "Acme brand", "logo": base64.b64encode(png()).decode()})
assert r.status_code == 200, r.get_json()
forwarding.save_rule(A2, {"target": "https://resolver.other.example", "mode": "path", "enabled": True}, "root", set(), True)
store.col("sso").insert_one({"_id": A_ID, "issuer": "https://login.acme.example", "clientId": "acme-portal",
                             "clientSecret": "SSOCLIENTSECRET", "domains": ["acme.example"], "enabled": True,
                             "token": "t" * 32, "proofs": [{"domain": "acme.example", "how": "dns"}]})
r = ana.put("/portal/api/organisation/details", json={"tenant": A_ID, "details": {
    "legalName": "Açme Foods Ltda", "country": "BR", "locality": "São Paulo", "published": True}})
assert r.status_code == 200, r.get_json()
r = ana.put("/portal/api/resolution/strict", json={"tenant": A_ID, "enabled": True})
assert r.status_code == 200, r.get_json()
DAY = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
requestlog.daily().insert_one({"_id": f"{DAY}|01|{ACME_1}", "day": DAY, "ai": "01", "v": ACME_1, "cp": A1, "total": 7,
                               "automated": 0, "ms": 70, "msMax": 20, "outcome": {"redirect": 7}, "device": {},
                               "form": {}, "language": [["en", 7]], "linkType": [], "browser": {}, "country": {},
                               "place": [], "run": "r", "expiresAt": datetime(2099, 1, 1)})
SOURCE_RECORDS = {v: copy.deepcopy(entries_of(v)) for v in (ACME_1, ACME_2, ACME_3)}

r = ana.post("/portal/api/organisation/export", json={"tenant": A_ID})
EXPORT = r.get_json()["export"]["id"]
run_jobs()
ARCHIVE = ana.get(f"/portal/api/organisation/exports/{EXPORT}").data
FILES = unzip(ARCHIVE)
SOURCE_EVENTS = lines(FILES, "journal.jsonl")
assert SOURCE_EVENTS and datatransfer.check_chain(SOURCE_EVENTS) is None

# ===================================================================================================== the checker of schemas
SCHEMAS = {}


def library_ok(kind, name, value) -> bool:
    path = os.path.join(datatransfer.SCHEMA_DIR, datatransfer.schema_name(kind, name))
    schema = SCHEMAS.setdefault(path, json.load(open(path, encoding="utf-8")))
    return jsonschema.Draft202012Validator(schema).is_valid(value)


samples = []
for name, data in FILES.items():
    if datatransfer.schema_name("organisation", name) is None:
        continue
    values = [json.loads(data)] if not name.endswith(".jsonl") else lines(FILES, name)
    for value in values:
        samples.append((name, value))
        if isinstance(value, dict):                  # broken copies: a field of another kind, one taken out, a secret
            for field in list(value)[:6]:
                samples.append((name, {k: v for k, v in value.items() if k != field}))
                samples.append((name, {**value, field: [1] if not isinstance(value[field], list) else 7}))
            samples.append((name, {**value, "hash": "x"}))
            samples.append((name, {**value, "token": "x", "seq": 0}))
            if "seq" in value:                       # a sealed event without its link (dependentRequired)
                samples.append((name, {k: v for k, v in value.items() if k != "prev"}))
disagree = [(n, v) for n, v in samples
            if (not datatransfer.schema_errors(v, datatransfer.schema_of("organisation", n))) != library_ok("organisation", n, v)]
check(f"the portal's schema checker agrees with the jsonschema library on {len(samples)} lines, sound and broken",
      len(samples) > 200 and not disagree, disagree[:3])
check("…and finds the broken ones", sum(1 for n, v in samples
                                       if datatransfer.schema_errors(v, datatransfer.schema_of("organisation", n))) > 50)

# ===================================================================================================== who may import
r = ana.post("/portal/api/organisation/import/parts", json={"index": 0, "data": base64.b64encode(b"PK").decode()})
check("an organisation's administrator may not import (403 access.serverAdmin)",
      r.status_code == 403 and r.get_json()["code"] == "access.serverAdmin", r.get_json())
for path, body in (("check", {"upload": "x"}), ("preview", {"upload": "x", "target": "new"}), ("apply", {"token": "x"})):
    r = ana.post(f"/portal/api/organisation/import/{path}", json=body)
    check(f"…nor reach step {path} (403)", r.status_code == 403, r.status_code)
check("nobody signed in: 401", portal.app.test_client().post("/portal/api/organisation/import/check", json={
    "upload": "x"}, headers={"Origin": ORIGIN}).status_code == 401)
r = root.post("/portal/api/support", json={"tenant": A_ID, "reason": "a look"})
assert r.status_code == 200, r.get_json()
r = root.post("/portal/api/organisation/import/parts", json={"index": 0, "data": base64.b64encode(b"PK").decode()})
check("not during support access (403 access.serverAdmin: an import is the whole installation's)",
      r.status_code == 403 and r.get_json()["code"] == "access.serverAdmin", r.get_json())
root.delete("/portal/api/support")

# ===================================================================================================== sending the file
up = upload(root, ARCHIVE, part=4000)
check("the archive arrives in parts, kept for who sent it", isinstance(up, str) and
      datatransfer.upload_parts(up, "root") == -(-len(ARCHIVE) // 4000) and datatransfer.upload_data(up, "root") == ARCHIVE,
      up)
check("…and for nobody else", datatransfer.upload_data(up, "ana") is None)
r = root.post("/portal/api/organisation/import/parts", json={"upload": up, "index": 1,
                                                            "data": base64.b64encode(b"x").decode()})
check("a part out of order: 422 dataImport.partInvalid", r.status_code == 422
      and r.get_json()["code"] == "dataImport.partInvalid", r.get_json())
r = root.post("/portal/api/organisation/import/parts", json={"index": 0, "data": "not base64!"})
check("a part that is not base64: 422 dataImport.partInvalid", r.status_code == 422)
r = root.post("/portal/api/organisation/import/parts", json={"index": 0, "data": base64.b64encode(
    b"x" * (datatransfer.PART_BYTES + 1)).decode()})
check("a part above 512 KB: 422 dataImport.partInvalid", r.status_code == 422, r.status_code)
os.environ["PORTAL_IMPORT_MAX_MB"] = "1"
big = upload(root, b"y" * (1024 * 1024 + 10))
check("an archive above PORTAL_IMPORT_MAX_MB: 422 dataImport.tooLarge {mb}, and its parts discarded",
      not isinstance(big, str) and big.get_json()["code"] == "dataImport.tooLarge" and big.get_json()["params"]["mb"] == 1
      and store.col("export_files").count_documents({"upload": True, "n": {"$gte": 1}}) <= 1, big.get_json())
del os.environ["PORTAL_IMPORT_MAX_MB"]

# ===================================================================================================== step 1: the checks
r = root.post("/portal/api/organisation/import/check", json={"upload": up})
body = r.get_json()
check("step 1: the archive checked, what it holds and where it comes from",
      r.status_code == 200 and body["archive"]["organisation"]["name"] == "Açme Foods"
      and body["archive"]["organisation"]["prefixes"] == [A1, A2] and body["archive"]["installation"] == "id.example.org"
      and body["archive"]["madeBy"] == "ana" and body["archive"]["counts"]["records.jsonl"] == 4
      and body["archive"]["counts"]["users.jsonl"] == 3 and body["archive"]["files"] == len(FILES), body)
check("…a new organisation is not possible while another holds its prefixes (dataImport.prefixHeld)",
      body["targets"]["new"]["possible"] is False and body["targets"]["new"]["code"] == "dataImport.prefixHeld"
      and body["targets"]["existing"] == [{"id": A_ID, "name": "Açme Foods"}], body["targets"])
check("an unknown upload: 422 dataImport.uploadGone", root.post("/portal/api/organisation/import/check", json={
    "upload": "import-nothing"}).get_json()["code"] == "dataImport.uploadGone")

manifest = json.loads(FILES["manifest.json"])
check("not a ZIP: dataImport.notArchive", refusal(root, b"PK this is not a zip") == "dataImport.notArchive")
later = {**FILES, "manifest.json": json.dumps({**manifest, "version": 2}).encode()}
check("a later version: dataImport.laterVersion", refusal(root, rezip(later)) == "dataImport.laterVersion")
changed = io.BytesIO()
with zipfile.ZipFile(changed, "w") as zf:
    for name, data in FILES.items():
        zf.writestr(name, data.replace(b"Acme brand", b"Acne brand") if name == "brands.jsonl" else data)
check("a file changed after the export: dataImport.checksum", refusal(root, changed.getvalue()) == "dataImport.checksum")
account_files = {"profile.json": b"{}", "manifest.json": json.dumps({**manifest, "kind": "account"}).encode()}
check("an account's archive: dataImport.notOrganisation", refusal(root, rezip(account_files)) == "dataImport.notOrganisation")
check("a file of the kind missing: dataImport.fileMissing",
      refusal(root, rezip({k: v for k, v in FILES.items() if k != "forwarding.jsonl"})) == "dataImport.fileMissing")
check("a file the format does not know: dataImport.fileUnknown",
      refusal(root, rezip({**FILES, "notes.txt": b"hello"})) == "dataImport.fileUnknown")
outside = io.BytesIO()
with zipfile.ZipFile(outside, "w") as zf:
    for name, data in FILES.items():
        zf.writestr(name, data)
    zf.writestr("../../etc/cron.d/x", b"* * * * * root true")
check("an entry outside the archive's root: dataImport.badPath", refusal(root, outside.getvalue()) == "dataImport.badPath")
absolute = io.BytesIO()
with zipfile.ZipFile(absolute, "w") as zf:
    zf.writestr("/tmp/x", b"x")
check("an absolute entry: dataImport.badPath", refusal(root, absolute.getvalue()) == "dataImport.badPath")
bomb = io.BytesIO()
with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for name, data in FILES.items():
        zf.writestr(name, data)
    zf.writestr("brands/zero.png", b"\0" * (20 * 1024 * 1024))
check("an entry expanding more than 100 times (a ZIP bomb): dataImport.expands",
      refusal(root, bomb.getvalue()) == "dataImport.expands")
saved_max = datatransfer.MAX_ENTRIES
datatransfer.MAX_ENTRIES = 5
check("more entries than allowed: dataImport.tooManyEntries", refusal(root, ARCHIVE) == "dataImport.tooManyEntries")
datatransfer.MAX_ENTRIES = saved_max
with_hash = [{**u, "hash": "pbkdf2:sha256:x"} if u["username"] == "edu" else u for u in lines(FILES, "users.jsonl")]
up_bad = upload(root, rezip({**FILES, "users.jsonl": jsonl(with_hash)}))
r, _ = preview(root, up_bad, A_ID)
check("a line against its schema (a user with a password hash): the preview fails with dataImport.schema, the file "
      "and the line", r.get_json()["state"] == "failed" and r.get_json()["error"] == "dataImport.schema"
      and r.get_json()["params"]["file"] == "users.jsonl" and r.get_json()["params"]["line"] >= 1, r.get_json())

# ===================================================================================================== into itself
r = root.post("/portal/api/organisation/import/preview", json={"upload": up, "target": "new"})
check("a new organisation while its prefixes are held: 422 dataImport.prefixHeld",
      r.status_code == 422 and r.get_json()["code"] == "dataImport.prefixHeld", r.get_json())
r = root.post("/portal/api/organisation/import/preview", json={"upload": up, "target": B_ID})
check("an organisation whose prefixes do not hold the archive's: 422 dataImport.prefixesOutside",
      r.status_code == 422 and r.get_json()["code"] == "dataImport.prefixesOutside", r.get_json())
r = root.post("/portal/api/organisation/import/preview", json={"upload": up, "target": "operator"})
check("an organisation's archive into the operator's codes: 422 dataImport.notOperator",
      r.status_code == 422 and r.get_json()["code"] == "dataImport.notOperator", r.get_json())
records_before = {v: copy.deepcopy(entries_of(v)) for v in (ACME_1, ACME_2, ACME_3)}
r, same_token = preview(root, up, A_ID)
body = r.get_json()
p = body.get("preview") or {}
check("the preview into the organisation itself: every part identical, nothing to add",
      body["state"] == "finished" and p["records"]["identical"] == 4 and p["records"]["added"] == 0
      and p["users"]["identical"] == 3 and p["domains"]["identical"] == 1 and p["brands"]["identical"] == 1
      and p["forwarding"]["identical"] == 1 and p["requestCounts"]["identical"] == 1
      and not any(p[k]["refused"] or p[k]["differs"] for k in ("records", "users", "domains", "brands", "forwarding")),
      p)
check("…the journal's chains verified from the archive alone", p["journal"]["ok"] and
      p["journal"]["events"] == len(SOURCE_EVENTS), p.get("journal"))
check("…and nothing written by the preview", {v: entries_of(v) for v in records_before} == records_before)
events_before = store.col("journal").count_documents({})
r, applied = apply(root, same_token)
body = r.get_json()
check("the import into itself: finished, no record changed",
      body["state"] == "finished" and {v: entries_of(v) for v in records_before} == records_before
      and body["results"]["parts"]["records"]["identical"] == 4, body)
event = store.col("journal").find_one({"action": "data-import"})
check("the live trail records the import, with its reason, in the organisation's trail, by the operator",
      event and event["tenant"] == A_ID and event.get("byOperator") and event["user"] == "root"
      and event.get("reason") == "Moved from the old installation." and "origin=id.example.org" in event["detail"]
      and "records=0/0/0" in event["detail"], event)
check("the archive's journal is kept apart, read only, not in the live journal",
      store.col("journal_imported").count_documents({"import": applied, "into": A_ID}) == len(SOURCE_EVENTS)
      and store.col("journal").count_documents({}) == events_before + 1, store.col("journal").count_documents({}))
check("the archive's file is discarded once imported", datatransfer.upload_data(up, "root") is None)
r = apply(root, same_token)[0]
check("a preview applied twice: the second one refused (the file is gone)", r.status_code == 422, r.status_code)

# ===================================================================================================== differs, replace
up = upload(root, ARCHIVE)
r = ana.post("/portal/api/record", json={**record(ACME_2, "Changed"), "links": [{
    "linkType": "gs1:pip", "url": "https://changed.example/x", "hreflang": ["en"], "title": "Changed"}]})
assert r.status_code == 200, r.get_json()
changed_here = copy.deepcopy(entries_of(ACME_2))
r, token = preview(root, up, A_ID)
p = r.get_json()["preview"]
check("a record changed here: the preview says it differs, and names it",
      p["records"]["differs"] == 1 and p["records"]["identical"] == 3
      and p["records"]["items"] == [{"item": f"/01/{ACME_2}", "outcome": "differs"}], p["records"])
r, _ = apply(root, token, replace=False)
check("not replaced unless asked: the record stays as it is here",
      r.get_json()["state"] == "finished" and entries_of(ACME_2) == changed_here, entries_of(ACME_2))
up = upload(root, ARCHIVE)
r, token = preview(root, up, A_ID)
r = ana.post("/portal/api/record", json={**record(ACME_2, "Again")})
assert r.status_code == 200
again = copy.deepcopy(entries_of(ACME_2))
r, _ = apply(root, token, replace=True)
res = r.get_json()["results"]["parts"]["records"]
check("replace, but the record changed again after the preview: not replaced (dataImport.changedMeanwhile)",
      entries_of(ACME_2) == again and res["reasons"].get("dataImport.changedMeanwhile") == 1, res)
up = upload(root, ARCHIVE)
r, token = preview(root, up, A_ID)
r, _ = apply(root, token, replace=True)
res = r.get_json()["results"]["parts"]["records"]
check("replace the records that differ: the archive's version is back",
      entries_of(ACME_2)[0]["links"] == SOURCE_RECORDS[ACME_2][0]["links"]
      and entries_of(ACME_2)[0]["itemDescription"] == "Acme item" and res["reasons"].get("replaced") == 1, res)
r = root.post("/portal/api/organisation/import/apply", json={"token": token})
check("a preview is applied once: 422 dataImport.alreadyApplied",
      r.status_code == 422 and r.get_json()["code"] == "dataImport.alreadyApplied", r.get_json())
r = root.post("/portal/api/organisation/import/apply", json={"token": _})
check("an import is no preview to apply: 422 dataImport.previewExpired",
      r.status_code == 422 and r.get_json()["code"] == "dataImport.previewExpired", r.get_json())

# ===================================================================================================== another installation
for name in (store.DB_NAME, store.journal_db_name()):
    store.db().client.drop_database(name)
store.reset()
mock_data_entry.DB.clear()
users.create("root", "root-password-long", "admin", must_change=False, email="root@operator.example")
users.create("bia", "bia-password-long", "admin", must_change=False, email="bia@operator.example")   # a name taken
beta = tenants.create("Betanova Pharma", [B1], "root")
root = signed_in("root")
SENT.clear()
r, up = checked(root, ARCHIVE)
body = r.get_json()
check("on another installation: a new organisation is possible, no existing one holds the archive",
      body["targets"]["new"] == {"possible": True} and body["targets"]["existing"] == [], body["targets"])
r = root.post("/portal/api/organisation/import/preview", json={"upload": up, "target": "new",
                                                              "name": "Betanova Pharma"})
check("a new organisation's name taken: 422 tenants.nameExists", r.status_code == 422
      and r.get_json()["code"] == "tenants.nameExists", r.get_json())
r, token = preview(root, up, "new", "Acme Restored")
p = r.get_json()["preview"]
check("the preview into a new organisation: every part added",
      p["records"]["added"] == 4 and p["users"]["added"] == 3 and p["domains"]["added"] == 1
      and p["brands"]["added"] == 1 and p["forwarding"]["added"] == 1 and p["requestCounts"]["added"] == 1, p)
check("…what comes after: two invited (an address, mail on), one without (no address), the domain to prove again, "
      "the API key to make again, single sign-on switched off, the settings as typed",
      p["after"]["invited"] == 2 and p["after"]["withoutLink"] == 1 and p["after"]["domains"] == 1
      and p["after"]["apiKeys"] == 1 and p["after"]["sso"] is True and p["after"]["settings"] == "applied", p["after"])
check("…nothing made by the preview", tenants.find("Acme Restored") is None and not mock_data_entry.DB)
check("…no record with a safety-critical link, so no notice of healthcare", p["safetyCritical"] == 0, p["safetyCritical"])
r, applied = apply(root, token)
body = r.get_json()
res = body["results"]
new = tenants.find("Acme Restored")
check("the import made the organisation with the archive's prefixes",
      body["state"] == "finished" and new and new["prefixes"] == [A1, A2] and res["created"]["id"] == new["id"], body)
N_ID = new["id"]
added = {k: res["parts"][k]["added"] for k in res["parts"]}
check("the import's numbers are the preview's", added == {k: p[k]["added"] for k in added}, (added, p))


def shape(entry):
    return portal.record_shape(entry)


check("every record is here as it was there (targets, item's page option, state switched off, description)",
      all(sorted(map(shape, entries_of(v))) == sorted(map(shape, SOURCE_RECORDS[v])) for v in SOURCE_RECORDS),
      {v: entries_of(v) for v in SOURCE_RECORDS})
landing = [l for l in entries_of(ACME_3)[0]["links"] if l["linktype"] == "gs1:defaultLink"]
check("the item's page points at this installation's own page of the record",
      landing and landing[0]["href"] == f"{ORIGIN}/01/{ACME_3}" + portal.gs1.LANDING_QUERY, landing)
meta = store.col("record_meta").find_one({"_id": ACME_1})
check("who made each record stays (record-meta: edu); its last change is the import's (root)",
      meta and meta["createdBy"] == "edu" and meta["updatedBy"] == "root" and meta.get("tenant") == N_ID, meta)
accounts = {n: users.get(n) for n in ("ana", "edu", "ivo")}
check("users made without a password: invited when they have an address, else a password nobody knows",
      all(a and a["tenant"] == N_ID for a in accounts.values()) and accounts["ana"].get("invited")
      and not store.col("users").find_one({"_id": "ana"}).get("hash") and accounts["ivo"].get("mustChange")
      and accounts["edu"]["prefixes"] == [A1] and accounts["edu"]["role"] == "editor", accounts)
run_jobs()
check("the invitations are sent", sorted(m["user"] for m in SENT if m["template"] == "invite") == ["ana", "edu"],
      [(m["user"], m["template"]) for m in SENT])
check("the users' list: two invited, one to reset", sorted((u["user"], u["how"]) for u in res["users"]) ==
      [("ana", "invited"), ("edu", "invited"), ("ivo", "withoutLink")], res["users"])
claim = store.col("domains").find_one({"name": "scan.acme.example"})
check("the domain arrives as a claim to prove again, with a new proof token",
      claim and claim.get("tenant") == N_ID and not claim["verified"] and claim["token"] not in ARCHIVE.decode("latin-1"),
      claim)
brand = store.col("branding").find_one({"_id": A1})
check("the brand and its logo, byte for byte", brand and brand["name"] == "Acme brand"
      and bytes(brand["logo"]["data"]) == FILES[f"brands/{A1}.png"], brand and brand.get("name"))
check("the forwarding rule", forwarding.rule(A2)["target"] == "https://resolver.other.example")
config = store.col("sso").find_one({"_id": N_ID})
check("single sign-on switched off, without a secret, until one is entered",
      config and config["enabled"] is False and not config.get("clientSecret") and config["issuer"] ==
      "https://login.acme.example", config)
check("the settings as typed: its details and the strict mode",
      (tenants.get(N_ID) or {}) and store.col("tenants").find_one({"_id": N_ID}).get("details", {}).get("legalName")
      == "Açme Foods Ltda" and portal.resolution.strict(N_ID)["strict"] is True,
      store.col("tenants").find_one({"_id": N_ID}))
count = requestlog.daily().find_one({"_id": f"{DAY}|01|{ACME_1}"})
check("the request counts of the days absent here", count and count["total"] == 7 and count["cp"] == A1
      and count["run"] == f"import:{applied}", count)
check("no API key made", store.col("api_keys").count_documents({}) == 0 and res["apiKeys"] == 1)

# ===================================================================================================== the journal apart
r = root.post("/portal/api/support", json={"tenant": N_ID, "reason": "look at the import"})
assert r.status_code == 200, r.get_json()
body = root.get("/portal/api/audit").get_json()
check("the audit trail offers the imported journal under its origin",
      body["imports"] and body["imports"][0]["id"] == applied and body["imports"][0]["origin"] == "id.example.org"
      and body["imports"][0]["events"] == len(SOURCE_EVENTS), body["imports"])
check("the live trail holds the import itself (data-import, with its reason)",
      any(e["action"] == "data-import" and e.get("reason") for e in body["events"]), [e["action"] for e in body["events"]])
old = root.get(f"/portal/api/audit?origin={applied}").get_json()["events"]
check("the imported events read under their origin, as the source wrote them",
      len(old) == len(SOURCE_EVENTS) and all(e["imported"] and e["origin"] == "id.example.org" for e in old)
      and {e["action"] for e in old} >= {"create", "update"}, len(old))
check("…filtered as the live ones (a user)", all(e["user"] == "edu" for e in root.get(
    f"/portal/api/audit?origin={applied}&user=edu").get_json()["events"]))
verified = [c for c in root.get("/portal/api/audit/verify").get_json()["chains"] if c.get("imported")]
check("each imported chain verified from its own hashes",
      verified and all(c["ok"] and c["chain"].startswith(f"imported:id.example.org/{A_ID}/") for c in verified),
      verified)
victim = store.col("journal_imported").find_one({"import": applied, "event.action": "create"})
store.col("journal_imported").update_one({"_id": victim["_id"]}, {"$set": {"event.detail": "rewritten"}})
verified = [c for c in root.get("/portal/api/audit/verify").get_json()["chains"] if c.get("imported")]
check("an imported event changed afterwards is found (hash)",
      any(not c["ok"] and c["problem"]["kind"] == "hash" for c in verified), verified)
store.col("journal_imported").update_one({"_id": victim["_id"]}, {"$set": {"event.detail": victim["event"].get("detail")}}
                                         if "detail" in victim["event"] else {"$unset": {"event.detail": ""}})
root.delete("/portal/api/support")
check("another organisation's trail does not see the import",
      dataimport.imports_of(beta["id"]) == [] and dataimport.imported_events(beta["id"], applied) == [])

# ===================================================================================================== refusals in the preview
up = upload(root, ARCHIVE)
r, token = preview(root, up, N_ID)
p = r.get_json()["preview"]
check("imported again into the organisation it made: everything identical",
      p["records"]["identical"] == 4 and p["users"]["identical"] == 3 and p["records"]["added"] == 0, p["records"])
store.col("tenants").update_one({"_id": N_ID}, {"$set": {"targetHosts": ["acme.example"], "targetHostsScope": "all"}})
mock_data_entry.DB.pop(f"01_{ACME_2}")
people = lines(FILES, "users.jsonl") + [{"username": "bia", "role": "reader"}, {"username": "x!", "role": "reader"}]
elsewhere = [{**e, "links": [{**l, "href": "https://elsewhere.example/x"} for l in e["links"]]}
             if e["anchor"] == f"/01/{ACME_2}" else e for e in lines(FILES, "records.jsonl")]
up = upload(root, rezip({**FILES, "users.jsonl": jsonl(people), "records.jsonl": jsonl(elsewhere)}))
r, token = preview(root, up, N_ID)
p = r.get_json()["preview"]
check("a record whose target the organisation's list refuses: refused, with the editor's reason",
      p["records"]["refused"] == 1 and p["records"]["reasons"] == {"link.urlNotAllowed": 1}
      and p["records"]["identical"] == 3, p["records"])
check("a user name taken here, and one that is not a user name: refused, each with why",
      p["users"]["refused"] == 2 and p["users"]["reasons"] == {"users.exists": 1, "users.nameInvalid": 1}, p["users"])
r, _ = apply(root, token)
res = r.get_json()["results"]
check("the import does what the preview said: the refused left out",
      res["parts"]["records"]["refused"] == 1 and not entries_of(ACME_2) and res["parts"]["users"]["refused"] == 2
      and users.get("bia")["tenant"] is None, res["parts"])

today = datetime.now(timezone.utc).date().isoformat()
counts = lines(FILES, "request-counts.jsonl") + [{**lines(FILES, "request-counts.jsonl")[0], "day": today}]
old_event = {**SOURCE_EVENTS[0], "at": "2020-01-02T10:00:00.000Z", "category": "session", "action": "login"}
leaflet = [{**e, "links": e["links"] + [{**e["links"][0], "linktype": "gs1:epil", "title": "Leaflet"}]}
           if e["anchor"] == f"/01/{ACME_2}" else e for e in lines(FILES, "records.jsonl")]
up = upload(root, rezip({**FILES, "request-counts.jsonl": jsonl(counts), "records.jsonl": jsonl(leaflet),
                         "journal.jsonl": jsonl([old_event] + SOURCE_EVENTS[1:])}))
r, token = preview(root, up, N_ID)
p = r.get_json()["preview"]
check("a record that would write a safety-critical link (gs1:epil) is counted, for the notice of healthcare",
      p["safetyCritical"] == 1 and p["records"]["added"] == 1, (p["safetyCritical"], p["records"]))
check("request counts of a day this installation still counts: refused (dataImport.countOpenDay)",
      p["requestCounts"]["reasons"] == {"dataImport.countOpenDay": 1} and p["requestCounts"]["identical"] == 1,
      p["requestCounts"])
r, applied = apply(root, token)
kept = r.get_json()["results"]["journal"]["events"]          # what was written (mongomock drops expired ones on read)
check("an imported event older than this installation keeps its category (sign-ins, 180 days) is not kept",
      kept == len(SOURCE_EVENTS) - 1 and not requestlog.daily().find_one({"_id": f"{today}|01|{ACME_1}"}), kept)

# ===================================================================================================== the account
users.create("root2", "root2-password-long", "admin", must_change=False, email="root2@operator.example")
root2 = signed_in("root2")
up = upload(root2, ARCHIVE)
r = root2.post("/portal/api/organisation/import/preview", json={"upload": up, "target": N_ID})
token = r.get_json()["token"]
r = root2.get(f"/portal/api/organisation/import/{token}")
check("an import's state is its administrator's only", root.get(f"/portal/api/organisation/import/{token}").status_code
      == 404 and r.status_code == 200)
run_jobs()
r = root2.post("/portal/api/organisation/import/apply", json={"token": token, "replace": True})
applied = r.get_json()["token"]
mock_data_entry.DB.pop(f"01_{ACME_2}", None)
users.update("root2", disabled=True)
run_jobs()
job = store.col("jobs").find_one({"_id": applied})
check("an administrator disabled before the import runs: it stops (dataImport.accountChanged), nothing written",
      job["state"] == "failed" and job["error"] == "dataImport.accountChanged" and not entries_of(ACME_2), job["state"])

print()
if failures:
    print(f"{len(failures)} check(s) failed:")
    for name in failures:
        print("  -", name)
    sys.exit(1)
print("All checks passed.")
