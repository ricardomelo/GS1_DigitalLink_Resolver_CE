#!/usr/bin/env python3
"""
Development test for the two installations (Documentation/adr/0084-installation-profiles.md): the whole Suite (full,
the default) and the resolver alone (core), without Docker:
  * docker compose config of both, with the core override named on the command line and through COMPOSE_FILE (as
    .env names it): the services each starts, the proxy's dependencies, SUITE_PROFILE given to portal-db-init, the
    resolver and the proxy only in core, the request log off in core unless RESOLVER_LOG_DAYS is set, the override
    combined with the records in PostgreSQL (ADR 0083);
  * portal/db_init.py in core, with a stand-in MongoDB client: the users of the resolver and of the data entry API
    only, the portal's user and journal untouched, PORTAL_DB_PASSWORD not needed; another value read as full;
  * the resolver's pages (web_server/src/web_pages.py) know the profile from SUITE_PROFILE.
The proxy and the home page in core are checked through the real nginx by dev-tests/home/test_home.py.

Requirements: COMPOSE_BIN (a Docker Compose v2 binary).
Run from anywhere:  python dev-tests/install/test_profiles.py
Exits with status 1 on any failure.
"""
import contextlib
import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = os.environ.get("COMPOSE_BIN", "")
CORE_FILES = "docker-compose.yml:docker-compose.core.yml"
CORE_SERVICES = {"database-service", "portal-db-init", "data-entry-service", "web-service", "frontend-proxy-service"}
FULL_ONLY = {"portal-service", "portal-worker"}
results: list[tuple[bool, str]] = []


def check(condition, label: str, detail=None) -> None:
    results.append((bool(condition), label))
    print(("PASS " if condition else "FAIL ") + label + ("" if condition or detail is None else f"  → {detail}"))


def compose_config(files: list[str] | None, env: dict[str, str] | None = None) -> dict | None:
    """docker compose config of these files (None: as COMPOSE_FILE in env says), as JSON."""
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp, "interpolation.env")
        env_file.write_text("")
        command = [COMPOSE, "--project-directory", str(REPO)]
        for name in files or []:
            command += ["-f", str(REPO / name)]
        run = subprocess.run(command + ["--env-file", str(env_file), "config", "--format", "json"],
                             env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, **(env or {})},
                             capture_output=True, text=True, cwd=REPO)
    if run.returncode:
        print(run.stderr[-400:])
        return None
    return json.loads(run.stdout)


def environment_of(config: dict, service: str) -> dict:
    return config["services"][service].get("environment") or {}


def depends(config: dict, service: str) -> set[str]:
    return set(config["services"][service].get("depends_on") or {})


# --------------------------------------------------------------------------- docker compose config
def compose_checks() -> None:
    full = compose_config(["docker-compose.yml"])
    core = compose_config(["docker-compose.yml", "docker-compose.core.yml"])
    check(full and core, "docker compose config accepts the whole Suite and the core override")
    if not (full and core):
        return
    check(set(full["services"]) == CORE_SERVICES | FULL_ONLY,
          "full: the seven services of the whole Suite (mailpit only in its test profile)", sorted(full["services"]))
    check(set(core["services"]) == CORE_SERVICES,
          "core: database, portal-db-init, the data entry API, the resolver and the proxy; no portal, no worker",
          sorted(core["services"]))
    check(depends(full, "frontend-proxy-service") == {"web-service", "data-entry-service", "portal-service"},
          "full: the proxy waits for the resolver, the data entry API and the portal", depends(full, "frontend-proxy-service"))
    check(depends(core, "frontend-proxy-service") == {"web-service", "data-entry-service"},
          "core: the proxy waits for the resolver and the data entry API only", depends(core, "frontend-proxy-service"))
    check(all(depends(core, s) >= {"portal-db-init"} for s in ("web-service", "data-entry-service")),
          "core: the resolver and the data entry API still start after portal-db-init (their own database users)")
    check(all(environment_of(core, s).get("SUITE_PROFILE") == "core"
              for s in ("portal-db-init", "web-service", "frontend-proxy-service")),
          "core: SUITE_PROFILE=core given to portal-db-init, the resolver and the proxy",
          {s: environment_of(core, s).get("SUITE_PROFILE") for s in core["services"]})
    check(not any("SUITE_PROFILE" in environment_of(full, s) for s in full["services"]),
          "full: no service is given SUITE_PROFILE (the whole Suite, as before)")
    check(environment_of(core, "web-service").get("RESOLVER_LOG_DAYS") == "0",
          "core: the request log is off by default (RESOLVER_LOG_DAYS 0: nothing reads it)",
          environment_of(core, "web-service").get("RESOLVER_LOG_DAYS"))
    check(environment_of(full, "web-service").get("RESOLVER_LOG_DAYS") != "0",
          "full: the request log keeps its default (90 days, then the portal's setting)",
          environment_of(full, "web-service").get("RESOLVER_LOG_DAYS"))
    days = compose_config(["docker-compose.yml", "docker-compose.core.yml"], {"RESOLVER_LOG_DAYS": "30"})
    check(days and environment_of(days, "web-service").get("RESOLVER_LOG_DAYS") == "30",
          "core: …unless .env sets RESOLVER_LOG_DAYS", days and environment_of(days, "web-service").get("RESOLVER_LOG_DAYS"))
    named = compose_config(None, {"COMPOSE_FILE": CORE_FILES})
    check(named and set(named["services"]) == CORE_SERVICES
          and environment_of(named, "frontend-proxy-service").get("SUITE_PROFILE") == "core",
          f"COMPOSE_FILE={CORE_FILES} (as .env names it) selects core with no -f", named and sorted(named["services"]))
    plain = compose_config(None, {})
    check(plain and set(plain["services"]) == CORE_SERVICES | FULL_ONLY,
          "without COMPOSE_FILE: the whole Suite, as every installation before", plain and sorted(plain["services"]))
    both = compose_config(None, {"COMPOSE_FILE": CORE_FILES + ":docker-compose.postgres.yml"})
    check(both and set(both["services"]) == CORE_SERVICES | {"postgres-service"}
          and environment_of(both, "web-service").get("DB_BACKEND") == "postgres",
          "core with the records in PostgreSQL: the two overrides combine (ADR 0083)", both and sorted(both["services"]))
    text = (REPO / "docker-compose.core.yml").read_text()
    check(f"#   COMPOSE_FILE={CORE_FILES}\n" in text and "SUITE_PROFILE=core" not in text.replace("SUITE_PROFILE=core is given", ""),
          "docker-compose.core.yml says the one line of .env that selects it, and no SUITE_PROFILE line for .env")


# --------------------------------------------------------------------------- db_init.py
class FakeDatabase:
    def __init__(self, client, name):
        self.client, self.name = client, name

    def command(self, name, value, **kw):
        self.client.calls.append((self.name, name, value))
        if name in ("rolesInfo", "usersInfo"):
            return {"roles": [], "users": []}
        return {"ok": 1}


class FakeClient:
    def __init__(self, *args, **kwargs):
        self.calls: list[tuple[str, str, str]] = []
        CLIENTS.append(self)

    def __getitem__(self, name):
        return FakeDatabase(self, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


CLIENTS: list[FakeClient] = []


@contextlib.contextmanager
def environment(**values):
    saved = {name: os.environ.get(name) for name in values}
    os.environ.update({name: value for name, value in values.items() if value is not None})
    for name, value in values.items():
        if value is None:
            os.environ.pop(name, None)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def load(folder: Path, name: str):
    sys.path.insert(0, str(folder))
    try:
        sys.modules.pop(name, None)
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(folder))


def db_init_checks() -> None:
    db_init = load(REPO / "portal", "db_init")
    db_init.MongoClient = FakeClient
    touched = []
    db_init.connect_store = lambda *a, **k: touched.append("store") or (_ for _ in ()).throw(RuntimeError("store"))
    db_init.move_journal = lambda *a, **k: touched.append("journal") or []
    base = dict(MONGO_URI="mongodb://root:pw-root-5@database-service:27017/?authSource=admin",
                RESOLVER_DB_USERNAME="resolver_web", RESOLVER_DB_PASSWORD="pw-resolver-77",
                DATA_ENTRY_DB_USERNAME="resolver_data_entry", DATA_ENTRY_DB_PASSWORD="pw-entry-88",
                PORTAL_DB_PASSWORD=None, ENVIRONMENT="development")
    CLIENTS.clear()
    out = io.StringIO()
    with environment(SUITE_PROFILE="core", **base), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        status = db_init.main()
    calls = [c for client in CLIENTS for c in client.calls]
    made = sorted((db, value) for db, name, value in calls if name in ("createUser", "updateUser"))
    check(status == 0, "db_init in core: succeeds without PORTAL_DB_PASSWORD (no portal)", out.getvalue()[-300:])
    check(made == [("admin", "resolver_data_entry"), ("admin", "resolver_web")],
          "db_init in core: the users of the resolver and of the data entry API, in admin", made)
    check({db for db, name, value in calls} == {"admin"},
          "db_init in core: nothing outside admin (no portal user, no role in the request log's or the journal's database)",
          sorted({db for db, name, value in calls}))
    check(not touched, "db_init in core: the journal and the portal's store left as they are", touched)
    check("the resolver alone (SUITE_PROFILE=core)" in out.getvalue() and "pw-" not in out.getvalue(),
          "db_init in core: says so, and prints no password", out.getvalue()[-300:])
    CLIENTS.clear()
    out = io.StringIO()
    with environment(SUITE_PROFILE="lite", **base), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        status = db_init.main()
    check(status == 1 and "'lite' is neither full nor core; read as full" in out.getvalue()
          and "PORTAL_DB_PASSWORD is not set" in out.getvalue(),
          "db_init: another SUITE_PROFILE is read as full, with a warning (the portal's password then needed)",
          out.getvalue()[-300:])
    out = io.StringIO()
    with environment(SUITE_PROFILE=None, **base), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        status = db_init.main()
    check(status == 1 and "PORTAL_DB_PASSWORD is not set" in out.getvalue(),
          "db_init without SUITE_PROFILE: the whole Suite, the portal's password needed as before", out.getvalue()[-300:])


# --------------------------------------------------------------------------- the resolver's pages
def pages_checks() -> None:
    for value, expected in (("core", "False"), (" Core ", "False"), ("full", "True"), (None, "True"), ("lite", "True")):
        env = {k: v for k, v in os.environ.items() if k != "SUITE_PROFILE"}
        if value is not None:
            env["SUITE_PROFILE"] = value
        run = subprocess.run([sys.executable, "-c", "import web_pages; print(web_pages.PORTAL)"],
                             cwd=REPO / "web_server" / "src", env=env, capture_output=True, text=True)
        check(run.stdout.strip() == expected,
              f"web_pages: SUITE_PROFILE={value!r} → the pages {'link' if expected == 'True' else 'do not link'} "
              "the portal's privacy notice", (run.stdout.strip(), run.stderr[-200:]))


def main() -> int:
    if not COMPOSE or not Path(COMPOSE).exists():
        print(f"FAIL COMPOSE_BIN is not set or is not a file ({COMPOSE!r})")
        return 1
    compose_checks()
    db_init_checks()
    pages_checks()
    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
