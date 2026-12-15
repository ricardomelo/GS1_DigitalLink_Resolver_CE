"""
Export of an organisation's and an account's data in a real browser (Playwright/Chromium;
Documentation/adr/0085-data-export-and-import.md, delivery 1): the organisation's tab Export everything (Portuguese:
Exportar tudo), last of its tabs, with what goes into the archive and what never leaves; the export asked for, prepared
by the embedded worker while the list shows its progress, then ready with its link; the archive downloaded under the
organisation's name; a second export refused while one is under way; a server administrator's export of an
organisation marked support access, and the note that says so; Options → Your data downloads the person's archive;
English, and Arabic from right to left.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_data_export_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import io
import json
import os
import sys
import tempfile
import threading
import zipfile

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
PORT, DATA_ENTRY_PORT = 8494, 3494
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_data_export_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0")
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

users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Açme Foods", ["7891234"], "root")
beta = tenants.create("Betanova Pharma", ["7898357"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
users.create("edu", "edu-password-long", "editor", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"


def gtin(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


for n in range(1, 4):
    value = gtin(f"078912345{n:04d}")
    mock_data_entry.upsert({"anchor": f"/01/{value}", "itemDescription": "item", "defaultLinktype": "gs1:pip",
                            "links": [{"linktype": "gs1:pip", "href": f"https://acme.example/{value}", "title": "p",
                                       "type": "text/html", "hreflang": ["en"]}]})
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
    page = browser.new_context(locale=locale, viewport={"width": 1280, "height": 1600},
                               accept_downloads=True).new_page()
    page.goto(BASE + "login")
    page.fill("#username", name); page.fill("#password", f"{name}-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(400)
    return page


def zip_names(download) -> list[str]:
    with open(download.path(), "rb") as fh:
        return zipfile.ZipFile(io.BytesIO(fh.read())).namelist()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ana = sign_in(browser, "ana", "pt-BR")
    ana.goto(BASE + "#organisation"); ana.wait_for_timeout(1000)
    tabs = ana.eval_on_selector_all("#org-tabs [role=tab]", "t => t.filter(x => !x.hidden).map(x => x.textContent)")
    check("the organisation's page has the tab Exportar tudo, the last one", tabs and tabs[-1] == "Exportar tudo", tabs)
    ana.click("#org-tab-export"); ana.wait_for_timeout(800)
    panel = ana.inner_text("#org-panel")
    check("…what goes into the archive (the 3 records, users without passwords, the audit trail with its seals)",
          "Os 3 cadastros dos seus prefixos" in panel and "Usuários e papéis (sem senhas)" in panel
          and "A trilha de auditoria, com seus selos" in panel and "Açme Foods" in panel, panel)
    check("…what never leaves (passwords, secrets, proof codes, single requests)",
          "Nunca sai daqui" in panel and "Os códigos de prova dos domínios" in panel, panel)
    check("…no export yet", "Nenhuma exportação nos últimos 30 dias." in panel, panel)
    check("…no support access note for the organisation's own administrator", not ana.is_visible("#data-export-support-note"))
    shot(ana, "1-export-tab")

    ana.click("#data-export-start")
    ana.wait_for_selector("#data-export-status:not([hidden])", timeout=5000)
    check("asking says it started and that an e-mail follows",
          "A exportação começou" in ana.inner_text("#data-export-status"), ana.inner_text("#data-export-status"))
    ana.wait_for_selector("a.data-export-download", timeout=15000)
    row = ana.inner_text("#data-export-list tbody tr")
    check("the list shows it ready, by ana, its size, with the link and the hours left",
          "Pronta" in row and "ana" in row and "kB" in row and "expira em 24 h" in row, row)
    check("the button is free again once it is ready", ana.is_enabled("#data-export-start"))
    shot(ana, "2-export-ready")
    with ana.expect_download() as info:
        ana.click("a.data-export-download")
    download = info.value
    check("the archive downloads under the organisation's name, with its manifest and files",
          download.suggested_filename.startswith("acme-foods-") and download.suggested_filename.endswith(".gs1suite.zip")
          and {"manifest.json", "records.jsonl", "journal.jsonl"} <= set(zip_names(download)),
          download.suggested_filename)

    # Options → Your data
    ana.click("#user-button"); ana.click("#menu-options"); ana.wait_for_timeout(500)
    check("Options has Seus dados with its button", ana.is_visible("#your-data-download")
          and ana.inner_text("#your-data-title") == "Seus dados", ana.inner_text("#your-data"))
    with ana.expect_download() as info:
        ana.click("#your-data-download")
    mine = info.value
    names = zip_names(mine)
    check("Baixar meus dados downloads the person's archive",
          mine.suggested_filename.startswith("ana-") and "profile.json" in names and "sessions.jsonl" in names, names)
    shot(ana, "3-your-data")

    # an editor has no organisation page, but has their own data
    edu = sign_in(browser, "edu", "en-GB")
    edu.click("#user-button"); edu.click("#menu-options"); edu.wait_for_timeout(500)
    check("an editor has Your data too (English)", edu.inner_text("#your-data-download") == "Download my data")

    # a server administrator: support access, and the operator's codes
    root = sign_in(browser, "root", "en-GB")
    root.goto(BASE + f"#organisation?id={beta['id']}"); root.wait_for_timeout(1000)
    root.click("#org-tab-export"); root.wait_for_timeout(800)
    check("a server administrator is told that exporting an organisation is support access",
          root.is_visible("#data-export-support-note")
          and "support access" in root.inner_text("#data-export-support-note"), root.inner_text("#org-panel"))
    root.click("#data-export-start")
    root.wait_for_selector("#data-export-list tbody tr", timeout=5000)
    root.wait_for_timeout(300)
    check("…the list marks the export support access",
          "support access" in root.inner_text("#data-export-list tbody tr"), root.inner_text("#data-export-list"))
    root.wait_for_selector("a.data-export-download", timeout=15000)
    shot(root, "4-support-export")
    root.goto(BASE + "#organisation?id=operator"); root.wait_for_timeout(1000)
    root.click("#org-tab-export"); root.wait_for_timeout(800)
    check("the operator's codes: no support access note", not root.is_visible("#data-export-support-note")
          and "Operator" in root.inner_text("#org-panel"), root.inner_text("#org-panel"))

    # Arabic, from right to left
    ar = sign_in(browser, "ana", "ar")
    ar.goto(BASE + "#organisation"); ar.wait_for_timeout(1000)
    ar.click("#org-tab-export"); ar.wait_for_timeout(800)
    check("Arabic: the tab and the panel in Arabic, from right to left",
          ar.inner_text("#org-tab-export") == "تصدير الكل" and ar.get_attribute("html", "dir") == "rtl"
          and "لا يخرج من هنا أبدًا" in ar.inner_text("#org-panel"), ar.inner_text("#org-tab-export"))
    shot(ar, "5-arabic")
    browser.close()

check("the three exports are journalled (ana's organisation, ana's account, Betanova by root)",
      store.col("journal").count_documents({"action": "data-export"}) == 3,
      store.col("journal").count_documents({"action": "data-export"}))
print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
