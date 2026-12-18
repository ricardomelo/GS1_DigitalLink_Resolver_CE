"""
Export of an organisation's and an account's data (Documentation/adr/0085-data-export-and-import.md, backlog item 11.1).

Two archives, one format (Documentation/export-format.md, a JSON Schema per file in portal/export_schema/): a ZIP of
UTF-8 JSON files, most of them JSON Lines (one object per line), and a manifest naming the format, its version, the
kind of archive, who made it and when, the Suite's version, the source installation and, for each file, its lines,
bytes and SHA-256.

  organisation  everything an organisation owns (the operator's codes for the scope None): organisation.json (its
                name, prefixes, details and settings), records.jsonl (every record of its prefixes as the data entry API
                returns it, with its revision), record-meta.jsonl, users.jsonl, domains.jsonl, brands.jsonl with
                brands/<prefix>.<ext>, forwarding.jsonl, sso.json, api-keys.jsonl, request-counts.jsonl, journal.jsonl
                and journal-heads.jsonl (its chains, sealed, ADR 0026)
  account       what the installation keeps about one person: profile.json, sessions.jsonl, api-keys.jsonl (the keys
                the person created) and journal.jsonl (the events the person made)

No secret ever leaves (ADR 0085 §3): every file is written from an allow-list of fields (USER_FIELDS, SSO_FIELDS…),
never from a stored document as it is, so a field added later stays out until it is listed here. Password hashes,
second factors, sessions' ids, single-use tokens, API keys' hashes, the single sign-on client secret and domain proof
tokens are never read into an archive.

An organisation's archive is made by the job worker (an organisation may hold many thousands of records: one call to
the data entry API per key) and kept for FILE_SECONDS in the collection "export_files", in chunks of CHUNK_BYTES under
a TTL index (store.py), so that any replica of the portal can hand it out; an account's archive is small and made at
once. Dates are ISO 8601 UTC with a Z; the journal's events keep their dates to the millisecond as their seals hashed
them (journal.content_hash), so that every hash can be checked from the archive alone (check_chain()).
"""
import hashlib
import io
import json
import os
import re
import tempfile
import unicodedata
import zipfile
from datetime import datetime, timedelta

import apikeys
import approvals
import branding
import details
import domains
import exportlimits
import forwarding
import gs1
import journal
import meta
import reasons
import requestlog
import resolution
import revision
import safetylinks
import secondfactor
import sessions
import signatures
import sso
import store
import targets
import tenants
import users

FORMAT = "gs1-resolver-suite-export"
VERSION = 1
KINDS = ("organisation", "account")
FILE_SECONDS = 24 * 60 * 60                  # an archive is kept this long for the person who asked for it
HISTORY_SECONDS = 30 * 24 * 60 * 60           # the list of an organisation's exports remembers one this long
CHUNK_BYTES = 4 * 1024 * 1024                 # well under MongoDB's 16 MB per document
SPOOL_BYTES = 16 * 1024 * 1024                # an archive is built in memory up to this size, then in a temporary file
FILES = "export_files"

# The allow-lists: the only fields of the stored documents that reach an archive
USER_FIELDS = ("email", "role", "prefixes", "language", "notify", "disabled", "created", "lastLogin")
DOMAIN_FIELDS = ("mode", "stem", "defaultFor", "verified", "created", "createdBy")
BRAND_FIELDS = ("name", "colour", "accent", "verified", "updated", "updatedBy")
SSO_FIELDS = ("issuer", "clientId", "domains", "enabled", "passwordOff", "emailVerifiedOptional", "updated", "updatedBy")
API_KEY_FIELDS = ("id", "name", "scopes", "prefixes", "created", "createdBy", "expiresAt", "lastUsed", "revoked",
                  "revokedBy", "addresses")
META_FIELDS = ("createdAt", "createdBy", "updatedAt", "updatedBy")
COUNT_LEFT_OUT = ("_id", "run", "expiresAt")
JOURNAL_LEFT_OUT = ("_id", "expiresAt")       # neither is sealed (journal.UNHASHED); hash and mac travel
HEAD_FIELDS = ("seq", "hash", "at")
SESSION_FIELDS = ("via", "browser", "system", "created", "seen")
LOGO_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

# The files of each kind, in the order they are written (manifest.json comes last in the ZIP, first in the manifest)
ORGANISATION_FILES = ("organisation.json", "records.jsonl", "record-meta.jsonl", "users.jsonl", "domains.jsonl",
                      "brands.jsonl", "forwarding.jsonl", "sso.json", "api-keys.jsonl", "request-counts.jsonl",
                      "journal.jsonl", "journal-heads.jsonl")
ACCOUNT_FILES = ("profile.json", "sessions.jsonl", "api-keys.jsonl", "journal.jsonl")
SCHEMA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "export_schema", f"v{VERSION}")


def schema_name(kind: str, file: str) -> str | None:
    """The JSON Schema (a file of SCHEMA_DIR) of one file of an archive; a brand's logo has none. A JSON Lines file's
    schema describes one line."""
    if file == "manifest.json":
        return "manifest.schema.json"
    if file.startswith("brands/"):
        return None
    if kind == "account" and file == "journal.jsonl":
        return "account-journal.schema.json"
    return file.rsplit(".", 1)[0] + ".schema.json"


# ----------------------------------------------------------------------------------------------- values
def plain(value):
    """A stored value as JSON can write it: dates as ISO 8601 UTC with a Z (to the second), nested values likewise;
    bytes are never written (a logo travels as a file of its own)."""
    if isinstance(value, datetime):
        return store.iso(value)
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items() if not isinstance(v, bytes)}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value if not isinstance(v, bytes)]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def sealed(value):
    """A journal event's value as its seal hashed it (journal._canonical: dates to the millisecond with a Z)."""
    if isinstance(value, datetime):
        return journal._canonical(value)
    if isinstance(value, dict):
        return {str(k): sealed(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sealed(v) for v in value]
    return value


def pick(doc: dict, fields) -> dict:
    """The listed fields of a stored document that it holds, as plain values."""
    return {field: plain(doc[field]) for field in fields if field in doc}


def _line(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=False) + "\n").encode("utf-8")


# ----------------------------------------------------------------------------------------------- the ZIP
class Archive:
    """A ZIP being written, in memory up to SPOOL_BYTES and in a temporary file beyond; each file's lines, bytes and
    SHA-256 are recorded for the manifest."""

    def __init__(self):
        self.fh = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)
        self.zip = zipfile.ZipFile(self.fh, "w", compression=zipfile.ZIP_DEFLATED)
        self.files: list[dict] = []

    def _add(self, name: str, data: bytes, lines: int | None) -> None:
        self.zip.writestr(name, data)
        entry = {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if lines is not None:
            entry["lines"] = lines
        self.files.append(entry)

    def json(self, name: str, obj) -> None:
        """A file holding one JSON value."""
        self._add(name, (json.dumps(obj, ensure_ascii=False, indent=1) + "\n").encode("utf-8"), None)

    def lines(self, name: str, objects) -> int:
        """A JSON Lines file, one object per line; returns how many."""
        buffer, n = io.BytesIO(), 0
        for obj in objects:
            buffer.write(_line(obj))
            n += 1
        self._add(name, buffer.getvalue(), n)
        return n

    def raw(self, name: str, data: bytes) -> None:
        self._add(name, data, None)

    def close(self, manifest: dict):
        """Writes manifest.json (with every other file's lines, bytes and SHA-256) and returns the archive's file,
        rewound."""
        manifest = {**manifest, "files": list(self.files)}
        self.zip.writestr("manifest.json", (json.dumps(manifest, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
        self.zip.close()
        self.fh.seek(0)
        return self.fh


def manifest(kind: str, made_by: str, suite_version: str | None, installation: str | None, **subject) -> dict:
    """The manifest's fields but the files' list (Archive.close adds it)."""
    return {"format": FORMAT, "version": VERSION, "kind": kind, "madeAt": store.iso(store.now()), "madeBy": made_by,
            "suiteVersion": suite_version or None, "installation": installation or None, **subject}


# ----------------------------------------------------------------------------------------------- an organisation
def organisation_settings(scope: str | None, tenant: dict | None) -> dict:
    """organisation.json: the organisation's name, prefixes, details (ADR 0079) and settings, each as the portal's own
    reader of that setting gives it; the operator's (scope None) from the installation's settings."""
    kept, updated, by = details._stored(scope)
    hosts = targets.hosts(scope, tenant)
    strict = resolution.strict(scope)
    out = {
        "id": scope or "operator", "operator": scope is None,
        "name": tenant["name"] if tenant else "",
        "prefixes": list(tenant["prefixes"]) if tenant else [],
        "disabled": bool(tenant and tenant.get("disabled")),
        "created": plain(tenant.get("created")) if tenant else None,
        "createdBy": tenant.get("createdBy") if tenant else None,
        "details": {"values": plain(kept), "updated": plain(updated), "updatedBy": by},
        "requestLogDays": (tenant or {}).get("logDays"),
        "timeZone": (tenant or {}).get("timeZone") or None,          # its own, None: the installation's (ADR 0087)
        "exportLimits": exportlimits.limits_of(tenant),
        "strictMode": {"enabled": strict["strict"], "updated": strict["updated"], "updatedBy": strict["updatedBy"]},
        "safetyChecks": safetylinks.frequency(scope),
        "targetHosts": {"hosts": hosts["hosts"], "scope": hosts["scope"], "updated": hosts["updated"],
                        "updatedBy": hosts["updatedBy"]},
        "secondFactorRequired": secondfactor.required_setting(scope),
        "approvalRequired": approvals.setting(scope),
        "reasonRequired": reasons.setting(scope),
        "signatureRequired": signatures.setting(scope),
    }
    return out


def owned_anchors(summary_lines: list[dict], scope: str | None, tenant_list: list[dict]) -> list[str]:
    """The keys the portal manages that belong to the scope, from the data entry API's summary, sorted."""
    found = set()
    for line in summary_lines:
        anchor = line.get("anchor") or ""
        if gs1.split_anchor(anchor) and tenants.owner(anchor, tenant_list) == scope:
            found.add(anchor)
    return sorted(found)


def entry_qpath(entry: dict) -> str | None:
    """The qualifier path the portal keys a record's metadata by, None for a qualifier set it does not manage."""
    pairs = gs1.pairs_from(entry.get("qualifiers"))
    if not pairs:
        return ""
    key = gs1.split_anchor(entry.get("anchor") or "")
    if key and gs1.is_valid_qualifier_set(key[0], pairs):
        return gs1.qualifier_path(gs1.normalise_qualifiers(key[0], pairs), encode=False)
    return None


def build_organisation(scope: str | None, tenant_list: list[dict], summary_lines: list[dict], read_record,
                       made_by: str, suite_version: str | None = None, installation: str | None = None,
                       progress=None):
    """An organisation's archive (scope: its id, None for the operator's codes). summary_lines: the data entry API's
    summary; read_record(anchor) → the key's v3 entries. progress(done, total) is called after each key. Returns
    (the archive's file, rewound, the manifest's counts {file: lines})."""
    tenant = next((t for t in tenant_list if t["id"] == scope), None) if scope else None
    archive = Archive()
    archive.json("organisation.json", organisation_settings(scope, tenant))

    anchors = owned_anchors(summary_lines, scope, tenant_list)
    known = meta.load()
    records, metadata = [], []
    for done, anchor in enumerate(anchors, 1):
        for entry in read_record(anchor):
            entry = {**entry, "anchor": entry.get("anchor") or anchor}
            records.append({**entry, "revision": revision.of(entry)})
            qpath = entry_qpath(entry)
            info = meta.visible(known.get(meta.key(anchor, qpath)), scope) if qpath is not None else {}
            if info:
                metadata.append({"anchor": anchor, "qpath": qpath, **pick(info, META_FIELDS)})
        if progress:
            progress(done, len(anchors))
    archive.lines("records.jsonl", records)
    archive.lines("record-meta.jsonl", metadata)

    archive.lines("users.jsonl", ({"username": name, **pick(account, USER_FIELDS)}
                                  for name, account in sorted(users.load().items())
                                  if (account.get("tenant") or None) == scope))
    archive.lines("domains.jsonl", ({"name": domains.name_of(doc), **pick(doc, DOMAIN_FIELDS)}
                                    for doc in domains.load(scope)))
    brands = []
    for doc in branding.load(scope):
        brand = {"prefix": doc["_id"], **pick(doc, BRAND_FIELDS)}
        logo = doc.get("logo") or {}
        extension = LOGO_EXTENSIONS.get(logo.get("type"))
        if extension and logo.get("data"):
            name = f'brands/{"default" if doc["_id"] == "*" else doc["_id"]}.{extension}'
            archive.raw(name, bytes(logo["data"]))
            brand["logo"] = {"file": name, "type": logo["type"], "width": logo.get("width"), "height": logo.get("height")}
        brands.append(brand)
    archive.lines("brands.jsonl", brands)
    archive.lines("forwarding.jsonl", (rule for rule in forwarding.rules()
                                       if branding.owner(rule["prefix"], tenant_list) == scope))
    config = sso.get(sso.scope_id(scope))
    archive.json("sso.json", pick(config, SSO_FIELDS) if config else None)
    archive.lines("api-keys.jsonl", (pick(apikeys.public(doc), API_KEY_FIELDS) for doc in apikeys.load(scope)))
    archive.lines("request-counts.jsonl", ({k: plain(v) for k, v in doc.items() if k not in COUNT_LEFT_OUT}
                                           for doc in requestlog.daily().find(
                                               requestlog.scope_filter(tenant_list, scope, None, False))
                                           .sort([("day", 1), ("ai", 1), ("v", 1)])))
    chains = journal.chains(scope)
    archive.lines("journal.jsonl", (
        {k: sealed(v) for k, v in doc.items() if k not in JOURNAL_LEFT_OUT}
        for chain in chains
        for doc in store.col("journal").find({"chain": chain}).sort([("seq", 1), ("at", 1), ("_id", 1)])))
    heads = {doc["_id"]: doc for doc in store.col("journal_heads").find({"_id": {"$in": chains}})}
    archive.lines("journal-heads.jsonl", ({"chain": chain, **{k: sealed(heads[chain][k]) for k in HEAD_FIELDS
                                                               if k in heads[chain]}}
                                          for chain in chains if chain in heads))
    subject = {"organisation": {"id": scope or "operator", "name": tenant["name"] if tenant else ""}}
    counts = {f["name"]: f["lines"] for f in archive.files if "lines" in f}
    return archive.close(manifest("organisation", made_by, suite_version, installation, **subject)), counts


# ----------------------------------------------------------------------------------------------- an account
def build_account(username: str, account: dict, tenant: dict | None, suite_version: str | None = None,
                  installation: str | None = None):
    """A person's archive: their profile, their open sessions, the API keys they created and the journal's events they
    made. Returns the archive's file, rewound."""
    archive = Archive()
    archive.json("profile.json", {
        "username": username, **pick(account, USER_FIELDS),
        "organisation": {"id": tenant["id"], "name": tenant["name"]} if tenant else None,
        "secondFactor": secondfactor.enabled(account),
        "singleSignOn": bool(account.get("sso")),
    })
    archive.lines("sessions.jsonl", (pick(row, SESSION_FIELDS) for row in sessions.list_user(username)))
    archive.lines("api-keys.jsonl", (pick(apikeys.public(doc), API_KEY_FIELDS)
                                     for doc in store.col("api_keys").find({"createdBy": username}).sort("created", 1)))
    archive.lines("journal.jsonl", (journal._output(doc, with_doc=False)
                                    for doc in store.col("journal").find({"user": username}).sort([("at", 1),
                                                                                                    ("_id", 1)])))
    return archive.close(manifest("account", username, suite_version, installation, account={"username": username}))


# ----------------------------------------------------------------------------------------------- reading an archive
class ArchiveError(Exception):
    """An archive that is not one of this format, or whose content does not match its manifest."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


def read_manifest(fh) -> tuple[zipfile.ZipFile, dict]:
    """Opens an archive (a file, or a ZIP already open) and checks its manifest: the format, a version this reader knows, and every file's SHA-256 and
    lines. Returns (the ZIP, the manifest). A reader of version 1 refuses a later major version and ignores fields it
    does not know (ADR 0085 §4)."""
    try:
        archive = fh if isinstance(fh, zipfile.ZipFile) else zipfile.ZipFile(fh)
        found = json.loads(archive.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ArchiveError("dataImport.notArchive") from exc
    if not isinstance(found, dict) or found.get("format") != FORMAT:
        raise ArchiveError("dataImport.notArchive")
    if not isinstance(found.get("version"), int) or found["version"] > VERSION:
        raise ArchiveError("dataImport.laterVersion", version=found.get("version"))
    for entry in found.get("files") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ArchiveError("dataImport.notArchive")
        digest, newlines = hashlib.sha256(), 0
        try:
            with archive.open(entry["name"]) as fh:            # in blocks: a large file is never held whole here
                for block in iter(lambda: fh.read(STREAM_BYTES), b""):
                    digest.update(block)
                    newlines += block.count(b"\n")
        except KeyError as exc:
            raise ArchiveError("dataImport.fileMissing", file=entry.get("name")) from exc
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, EOFError) as exc:
            raise ArchiveError("dataImport.checksum", file=entry["name"]) from exc
        if digest.hexdigest() != entry.get("sha256"):
            raise ArchiveError("dataImport.checksum", file=entry["name"])
        if "lines" in entry and newlines != entry["lines"]:
            raise ArchiveError("dataImport.checksum", file=entry["name"])
    return archive, found


def json_lines(archive: zipfile.ZipFile, name: str) -> list[dict]:
    """The objects of a JSON Lines file of an archive."""
    return [json.loads(line) for line in archive.read(name).decode("utf-8").splitlines() if line.strip()]


def check_chain(events: list[dict]) -> dict | None:
    """Checks the exported events of the journal's chains from their own seals (ADR 0026): each event's hash over its
    content, and each one's link to the previous one of its chain. A chain may start after its first event (retention
    removes a chain's beginning). Returns None, or the first problem {"chain", "seq", "kind": hash | prev | gap}."""
    last: dict = {}
    for event in events:
        chain, seq = event.get("chain"), event.get("seq")
        if seq is None:
            continue                                   # an event never sealed (ADR 0026: none after the upgrade)
        if journal.content_hash(event) != event.get("hash"):
            return {"chain": chain, "seq": seq, "kind": "hash"}
        if chain in last:
            before = last[chain]
            if seq != before["seq"] + 1:
                return {"chain": chain, "seq": seq, "kind": "gap"}
            if event.get("prev") != before["hash"]:
                return {"chain": chain, "seq": seq, "kind": "prev"}
        last[chain] = event
    return None


# ----------------------------------------------------------------------------------------------- an archive to import
# The checks of an archive before anything is read from it (ADR 0085 §5.2): its size (PORTAL_IMPORT_MAX_MB), how many
# entries it holds, where each would land and how much each expands (a ZIP bomb); then its manifest (read_manifest())
# and every line against its JSON Schema (problems()).
IMPORT_MAX_MB = 50
MAX_ENTRIES = 50_000
MAX_RATIO = 100                       # no entry may expand more than this many times …
RATIO_FLOOR = 64 * 1024               # … once larger than this (a small file of repeated characters is harmless)
MAX_EXPANDED_TIMES = 10               # and all of them together at most this many times the largest archive taken
PART_BYTES = 512 * 1024               # an upload's part: under the proxies' 1 MB per request once in base64
STREAM_BYTES = 1024 * 1024            # files are read this much at a time when their SHA-256 is checked


def import_max_bytes() -> int:
    """PORTAL_IMPORT_MAX_MB in bytes: the largest archive an import takes (IMPORT_MAX_MB when empty, absent or not a
    whole number from 1 to 1,000)."""
    text = os.environ.get("PORTAL_IMPORT_MAX_MB", "").strip()
    try:
        value = int(text) if text else IMPORT_MAX_MB
    except ValueError:
        value = IMPORT_MAX_MB
    return (value if 1 <= value <= 1000 else IMPORT_MAX_MB) * 1024 * 1024


def safe_name(name: str) -> bool:
    """Whether an entry's name stays inside the archive's root: relative, no "..", no drive or backslash, no control
    character."""
    if not name or name.startswith("/") or "\\" in name or ":" in name or any(ord(c) < 32 for c in name):
        return False
    return all(part not in ("", ".", "..") for part in name.rstrip("/").split("/"))


def open_archive(data: bytes) -> tuple[zipfile.ZipFile, dict]:
    """An archive to import, checked before anything else is read from it (ADR 0085 §5.2): at most
    import_max_bytes(), at most MAX_ENTRIES entries, each inside the archive's root (once), none expanding more than
    MAX_RATIO times and all together at most MAX_EXPANDED_TIMES the largest archive taken; then the manifest
    (read_manifest(): the format, the version, every file's SHA-256 and lines), of an organisation, naming every file
    of its kind and no other. Returns (the ZIP, the manifest); ArchiveError otherwise."""
    if len(data) > import_max_bytes():
        raise ArchiveError("dataImport.tooLarge", mb=import_max_bytes() // (1024 * 1024))
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        entries = archive.infolist()
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise ArchiveError("dataImport.notArchive") from exc
    if len(entries) > MAX_ENTRIES:
        raise ArchiveError("dataImport.tooManyEntries", max=MAX_ENTRIES)
    if sum(entry.file_size for entry in entries) > MAX_EXPANDED_TIMES * import_max_bytes():
        raise ArchiveError("dataImport.expands", file="*", ratio=MAX_EXPANDED_TIMES)
    seen = set()
    for entry in entries:
        name = entry.filename
        if not safe_name(name) or name in seen:
            raise ArchiveError("dataImport.badPath", file=name[:120])
        seen.add(name)
        if entry.file_size > RATIO_FLOOR and entry.file_size > MAX_RATIO * max(entry.compress_size, 1):
            raise ArchiveError("dataImport.expands", file=name[:120], ratio=MAX_RATIO)
    archive, found = read_manifest(archive)
    if found.get("kind") != "organisation":
        raise ArchiveError("dataImport.notOrganisation")
    named = {entry.get("name") for entry in found.get("files") or [] if isinstance(entry, dict)}
    unknown = sorted(n for n in named if n not in ORGANISATION_FILES and not str(n).startswith("brands/"))
    if unknown:
        raise ArchiveError("dataImport.fileUnknown", file=str(unknown[0])[:120])
    missing = [n for n in ORGANISATION_FILES if n not in named]
    if missing:
        raise ArchiveError("dataImport.fileMissing", file=missing[0])
    return archive, found


# A JSON Schema checker for the keywords portal/export_schema uses (draft 2020-12: type, enum, const, pattern, minimum,
# required, properties, additionalProperties, items, prefixItems, anyOf, not, dependentRequired), so that the portal's
# image needs no library for it; the development test compares it with the jsonschema library on every file.
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
_SCHEMAS: dict = {}


def _is(value, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[kind])


def schema_errors(value, schema: dict, path: str = "") -> list[str]:
    """Where a value breaks its schema: ["<path>: <keyword>", …], empty when it holds."""
    if schema is True or not isinstance(schema, dict):
        return []
    found = []
    kinds = schema.get("type")
    if kinds is not None and not any(_is(value, k) for k in ([kinds] if isinstance(kinds, str) else kinds)):
        return [f"{path or '/'}: type"]
    if "const" in schema and value != schema["const"]:
        found.append(f"{path or '/'}: const")
    if "enum" in schema and value not in schema["enum"]:
        found.append(f"{path or '/'}: enum")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        found.append(f"{path or '/'}: pattern")
    if _is(value, "number") and "minimum" in schema and value < schema["minimum"]:
        found.append(f"{path or '/'}: minimum")
    if isinstance(value, dict):
        found += [f"{path}/{name}: required" for name in schema.get("required", []) if name not in value]
        for name, needs in (schema.get("dependentRequired") or {}).items():
            if name in value:
                found += [f"{path}/{need}: required" for need in needs if need not in value]
        properties = schema.get("properties") or {}
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            if name in properties:
                found += schema_errors(item, properties[name], f"{path}/{name}")
            elif extra is False:
                found.append(f"{path}/{name}: additionalProperties")
            elif isinstance(extra, dict):
                found += schema_errors(item, extra, f"{path}/{name}")
    if isinstance(value, list):
        first = schema.get("prefixItems") or []
        for i, item in enumerate(value):
            rule = first[i] if i < len(first) else schema.get("items")
            if rule is not None:
                found += schema_errors(item, rule, f"{path}/{i}")
    if "anyOf" in schema and not any(not schema_errors(value, option, path) for option in schema["anyOf"]):
        found.append(f"{path or '/'}: anyOf")
    if "not" in schema and not schema_errors(value, schema["not"], path):
        found.append(f"{path or '/'}: not")
    return found


def schema_of(kind: str, file: str) -> dict | None:
    name = schema_name(kind, file)
    if name is None:
        return None
    if name not in _SCHEMAS:
        with open(os.path.join(SCHEMA_DIR, name), encoding="utf-8") as fh:
            _SCHEMAS[name] = json.load(fh)
    return _SCHEMAS[name]


def read_checked(archive: zipfile.ZipFile, name: str, kind: str = "organisation"):
    """A file of an archive read and checked against its JSON Schema: a JSON Lines file as a list of objects, another
    as its JSON value. ArchiveError dataImport.schema {file, line, where} at the first line that breaks it (line 0 for
    a file that is not JSON Lines), dataImport.notJson for one that is not JSON."""
    text = archive.read(name).decode("utf-8", errors="strict") if name in archive.namelist() else ""
    schema = schema_of(kind, name)
    if not name.endswith(".jsonl"):
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise ArchiveError("dataImport.notJson", file=name, line=0) from exc
        problems = schema_errors(value, schema) if schema else []
        if problems:
            raise ArchiveError("dataImport.schema", file=name, line=0, where=problems[0][:120])
        return value
    values = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError as exc:
            raise ArchiveError("dataImport.notJson", file=name, line=number) from exc
        problems = schema_errors(value, schema) if schema else []
        if problems:
            raise ArchiveError("dataImport.schema", file=name, line=number, where=problems[0][:120])
        values.append(value)
    return values


def summary(found: dict) -> dict:
    """What step 1 of an import shows of a checked archive: its origin and organisation, and each file's lines."""
    counts = {entry["name"]: entry.get("lines") for entry in found.get("files") or [] if isinstance(entry, dict)}
    organisation = found.get("organisation") if isinstance(found.get("organisation"), dict) else {}
    return {"format": found.get("format"), "version": found.get("version"), "madeAt": found.get("madeAt"),
            "madeBy": found.get("madeBy"), "suiteVersion": found.get("suiteVersion"),
            "installation": found.get("installation"), "files": len(counts) + 1,
            "organisation": {"id": organisation.get("id"), "name": organisation.get("name")},
            "counts": {name: counts.get(name) for name in ORGANISATION_FILES if counts.get(name) is not None}}


# ----------------------------------------------------------------------------------------------- an upload
def save_part(upload: str, n: int, data: bytes, user: str) -> int:
    """Keeps one part of an archive being uploaded (in FILES, as an archive's chunks, for FILE_SECONDS); returns the
    bytes received so far."""
    _files().replace_one({"_id": f"{upload}:{n:05d}"},
                         {"_id": f"{upload}:{n:05d}", "export": upload, "n": n, "data": data, "user": user,
                          "upload": True, "expiresAt": store.now() + timedelta(seconds=FILE_SECONDS)}, upsert=True)
    return sum(len(bytes(doc["data"])) for doc in _files().find({"export": upload}, {"data": 1}))


def upload_parts(upload: str, user: str) -> int:
    """How many parts of an upload of this user are kept (0: unknown, someone else's or gone)."""
    return _files().count_documents({"export": upload, "user": user, "upload": True,
                                     "expiresAt": {"$gt": store.now()}})


def upload_data(upload: str, user: str) -> bytes | None:
    """An uploaded archive's bytes, for the user who sent it, None when it is unknown, incomplete or gone."""
    if not upload_parts(upload, user):
        return None
    return load(upload)


# ----------------------------------------------------------------------------------------------- keeping a file
def _files():
    return store.col(FILES)


def save(token: str, fh) -> dict:
    """Keeps an archive for FILE_SECONDS, in chunks; returns {"size", "sha256", "until"}."""
    until = store.now() + timedelta(seconds=FILE_SECONDS)
    digest, size, n = hashlib.sha256(), 0, 0
    _files().delete_many({"export": token})
    while True:
        chunk = fh.read(CHUNK_BYTES)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
        _files().insert_one({"_id": f"{token}:{n:05d}", "export": token, "n": n, "data": chunk,
                             "expiresAt": until})
        n += 1
    return {"size": size, "sha256": digest.hexdigest(), "until": until}


def load(token: str) -> bytes | None:
    """A kept archive's bytes, None when it is gone (expired, or never finished). MongoDB removes expired chunks about
    once a minute, so their date is checked too."""
    chunks = list(_files().find({"export": token, "expiresAt": {"$gt": store.now()}}).sort("n", 1))
    if not chunks or [c["n"] for c in chunks] != list(range(len(chunks))):
        return None
    return b"".join(bytes(c["data"]) for c in chunks)


def discard(token: str) -> None:
    _files().delete_many({"export": token})


def file_name(subject: str, when: datetime | None = None) -> str:
    """The name an archive is downloaded under: "<subject>-<date>.gs1suite.zip", the subject reduced to ASCII letters,
    digits and hyphens (accents dropped)."""
    ascii_text = unicodedata.normalize("NFKD", gs1.without_invisible(subject)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:60] or "export"
    return f"{slug}-{(when or store.now()).strftime('%Y-%m-%d')}.gs1suite.zip"
