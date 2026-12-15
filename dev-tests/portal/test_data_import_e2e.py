"""
Import of an organisation's archive in a real browser (Playwright/Chromium; Documentation/adr/0085-data-export-and-
import.md §5, delivery 2; mock-ups 64 and 65): Organisations → Import an organisation… (Portuguese: Importar uma
organização…), for server administrators only; step 1, the file sent in parts and checked, its format, origin,
organisation and content shown, and where it may go (a new organisation with its name, or none while another holds its
prefixes); step 2, the preview prepared by the embedded worker, its table of parts (new, identical, different,
refused) and what comes after (invitations, the domain to prove again, the API keys to make again, single sign-on
switched off); step 3, the import, its results and the organisation in the list; the audit trail's choice of origin
with the imported journal, read only; English, and Arabic from right to left.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_data_import_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import os
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
PORT, DATA_ENTRY_PORT = 8496, 3496
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_data_import_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0",
                  PORTAL_MAIL_HOST="127.0.0.1", PORTAL_MAIL_PORT="2599", PORTAL_MAIL_SECURITY="starttls",
                  PORTAL_MAIL_FROM="Link portal <noreply@example.org>")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "embedded"
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
import tenants  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)

users.create("root", "root-password-long", "admin", must_change=False, email="root@operator.example")
acme = tenants.create("Açme Foods", ["7891234"], "root")
gama = tenants.create("Gama Bebidas", ["7895555"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
users.create("gil", "gil-password-long", "admin", tenant=gama["id"], must_change=False, email="gil@gama.example")
users.create("gui", "gui-password-long", "editor", tenant=gama["id"], must_change=False, email="gui@gama.example")
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"


def gtin(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def sign_in(browser, name, locale):
    page = browser.new_context(locale=locale, viewport={"width": 1280, "height": 1600}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", name); page.fill("#password", f"{name}-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(400)
    return page


# The archive of Gama Bebidas, made by its administrator, then Gama removed: as if it came from another installation
gil = portal.app.test_client()
assert gil.post("/portal/api/login", json={"username": "gil", "password": "gil-password-long"}).status_code == 200
for n in range(1, 4):
    r = gil.post("/portal/api/record", json={"key": "01", "value": gtin(f"078955550{n:03d}0"), "description": f"Suco {n}",
                                             "links": [{"linkType": "gs1:pip", "url": f"https://gama.example/{n}",
                                                        "hreflang": ["pt"], "title": "Produto"}]})
    assert r.status_code == 201, r.get_json()
assert gil.post("/portal/api/domains", json={"domain": "scan.gama.example", "mode": "direct"}).status_code == 201
assert gil.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:read"], "days": 30}).status_code == 201
token = gil.post("/portal/api/organisation/export", json={"tenant": gama["id"]}).get_json()["export"]["id"]
for _ in range(100):
    if store.col("jobs").find_one({"_id": token})["state"] == "finished":
        break
    time.sleep(0.1)
ARCHIVE = os.path.join(tempfile.mkdtemp(), "gama-bebidas.gs1suite.zip")
with open(ARCHIVE, "wb") as fh:
    fh.write(gil.get(f"/portal/api/organisation/exports/{token}").data)
for key in [k for k in mock_data_entry.DB if k.startswith("01_0789555")]:
    del mock_data_entry.DB[key]
for name in ("gil", "gui"):
    users.remove(name)
store.col("domains").delete_many({"tenant": gama["id"]})
store.col("api_keys").delete_many({"tenant": gama["id"]})
tenants.remove(gama["id"])


def choose_file(page, path=ARCHIVE):
    page.set_input_files("#org-import-file", path)
    page.wait_for_selector("#org-import-targets:not([hidden])", timeout=10000)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ana = sign_in(browser, "ana", "pt-BR")
    ana.goto(BASE + "#tenants"); ana.wait_for_timeout(800)
    check("an organisation's administrator has no Organisations screen, so no import",
          not ana.is_visible("#org-import-open"))

    root = sign_in(browser, "root", "pt-BR")
    root.goto(BASE + "#tenants"); root.wait_for_timeout(1000)
    check("Organizações offers Importar uma organização…",
          root.inner_text("#org-import-open") == "Importar uma organização…", root.inner_text("#org-import-open"))
    root.click("#org-import-open"); root.wait_for_timeout(300)
    check("the dialog opens on step 1, nothing to preview before a file",
          root.is_visible("#org-import-dialog") and "is-on" in (root.get_attribute("#org-import-steps li[data-step='1']",
                                                                                   "class") or "")
          and root.is_disabled("#org-import-next"), root.inner_text("#org-import-dialog"))
    choose_file(root)
    manifest = root.inner_text("#org-import-manifest")
    check("step 1: the archive checked, its origin, organisation and content",
          "conferido (SHA-256 de" in manifest and "id.example.org" in manifest and "Gama Bebidas" in manifest
          and "7895555" in manifest and "cadastros: 3" in manifest and "usuários: 2" in manifest, manifest)
    check("…into a new organisation, named as in the archive, chosen",
          root.is_checked("#org-import-new") and root.input_value("#org-import-name") == "Gama Bebidas"
          and root.is_enabled("#org-import-next"), root.inner_text("#org-import-targets"))
    check("…no existing organisation holds its prefixes", root.is_disabled("#org-import-existing")
          and "nenhuma organização daqui" in root.inner_text("#org-import-targets"), root.inner_text("#org-import-targets"))
    shot(root, "1-file")
    root.fill("#org-import-name", "Gama Bebidas Ltda")
    root.click("#org-import-next")
    root.wait_for_selector("#org-import-preview-step:not([hidden])", timeout=15000)
    preview = root.inner_text("#org-import-preview-step")
    check("step 2: the preview into the new organisation, nothing written",
          "Para uma nova organização, Gama Bebidas Ltda. Nada foi gravado." in preview
          and tenants.find("Gama Bebidas Ltda") is None, preview)
    rows = root.eval_on_selector_all("#org-import-preview-table tbody tr",
                                     "rs => rs.map(r => [...r.cells].map(c => c.textContent.trim()))")
    check("…the table of parts: 3 records new, 2 users new, 1 domain new, the audit trail kept apart",
          rows[0][:2] == ["Cadastros", "3"] and rows[1][:2] == ["Usuários", "2"] and rows[2][:2] == ["Domínios", "1"]
          and "guardados à parte como histórico importado de id.example.org" in rows[-1][1], rows)
    after = root.inner_text("#org-import-after-list")
    check("…what comes after: two invitations, the domain to prove, the API key to make again",
          "Usuários novos com e-mail (2) chegam sem senha" in after and "Domínios novos a provar de novo (DNS): 1." in after
          and "Chaves de API que não vêm, para a organização criar novas: 1." in after, after)
    check("…no records differ, so no choice to replace them", not root.is_visible("#org-import-replace-box"))
    check("…no safety-critical link among them, so no notice of healthcare", not root.is_visible("#org-import-health-note"))
    shot(root, "2-preview")
    root.fill("#org-import-reason", "Migração da instalação antiga para esta.")
    root.click("#org-import-apply")
    root.wait_for_selector("#org-import-result-step:not([hidden])", timeout=20000)
    status = root.inner_text("#org-import-status")
    result = root.inner_text("#org-import-result-list")
    new = tenants.find("Gama Bebidas Ltda")
    check("step 3: the import finished, the organisation made", new and "a organização Gama Bebidas Ltda foi criada"
          in status, status)
    check("…the users invited by e-mail", "gil: convidado por e-mail" in result and "gui: convidado por e-mail" in result,
          result)
    check("…its records are here", sum(1 for k in mock_data_entry.DB if k.startswith("01_0789555")) == 3)
    shot(root, "3-done")
    root.click("#org-import-done"); root.wait_for_timeout(800)
    names = root.eval_on_selector_all("#tenants-body input", "xs => xs.map(x => x.value)")
    check("…and the organisation in the list", "Gama Bebidas Ltda" in names, names)

    root.click("#org-import-open"); root.wait_for_timeout(300)
    choose_file(root)
    check("the same archive again: a new organisation is no longer possible (its prefix is held), the existing one is "
          "offered", root.is_disabled("#org-import-new") and "Gama Bebidas Ltda" in root.inner_text(
              "#org-import-new-choice") and root.is_checked("#org-import-existing"),
          root.inner_text("#org-import-targets"))
    root.click("#org-import-next")
    root.wait_for_selector("#org-import-preview-step:not([hidden])", timeout=15000)
    rows = root.eval_on_selector_all("#org-import-preview-table tbody tr",
                                     "rs => rs.map(r => [...r.cells].map(c => c.textContent.trim()))")
    check("…the preview into it: everything identical", rows[0][:3] == ["Cadastros", "—", "3"]
          and rows[1][:3] == ["Usuários", "—", "2"], rows)
    root.click("#org-import-close")

    # the audit trail of the organisation, during support access: the imported journal under its origin
    r = root.request.post(BASE + "api/support", data={"tenant": new["id"], "reason": "ver a importação"},
                          headers={"Origin": f"http://127.0.0.1:{PORT}"})
    root.goto(BASE + "#audit"); root.wait_for_timeout(1200)
    check("the audit trail offers the imported journal as an origin", root.is_visible("#audit-origin-box")
          and "Importado de id.example.org" in root.inner_text("#audit-origin"), root.inner_text("#audit-filters"))
    live = root.inner_text("#audit-body")
    check("…this installation's trail first, with the import itself", "Organização importada" in live, live[:400])
    root.select_option("#audit-origin", index=1); root.wait_for_timeout(1000)
    old = root.inner_text("#audit-body")
    check("…the imported events, marked with their origin", "importado de id.example.org" in old
          and "gil" in old, old[:500])
    root.click("#audit-verify-open"); root.wait_for_timeout(1000)
    chains = root.inner_text("#audit-chains-body")
    check("…its chains verified from their own hashes", "Importado de id.example.org" in chains, chains)
    shot(root, "4-audit-origin")

    en = sign_in(browser, "root", "en-GB")
    en.goto(BASE + "#tenants"); en.wait_for_timeout(800)
    en.click("#org-import-open"); en.wait_for_timeout(300)
    check("English: Import an organisation, File, Preview, Apply",
          en.inner_text("#org-import-title") == "Import an organisation"
          and en.inner_text("#org-import-steps") .split() == ["1", "File", "2", "Preview", "3", "Apply"],
          en.inner_text("#org-import-steps"))
    ar = sign_in(browser, "root", "ar")
    ar.goto(BASE + "#tenants"); ar.wait_for_timeout(800)
    ar.click("#org-import-open"); ar.wait_for_timeout(300)
    check("Arabic: the dialog in Arabic, from right to left",
          ar.inner_text("#org-import-title") == "استيراد مؤسسة" and ar.get_attribute("html", "dir") == "rtl",
          ar.inner_text("#org-import-title"))
    shot(ar, "5-arabic")
    browser.close()

check("the import is journalled once, in the new organisation's trail",
      store.col("journal").count_documents({"action": "data-import", "tenant": new["id"]}) == 1)
print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
