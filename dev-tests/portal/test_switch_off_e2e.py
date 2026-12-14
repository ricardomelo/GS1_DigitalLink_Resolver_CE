"""
Records switched off in the editor and the records list, in a real browser (Playwright/Chromium;
Documentation/adr/0078-records-switched-off-and-recalls.md, second delivery): Switch off… on an existing record only;
the dialog naming the code, listing the safety-critical targets that still answer, offering the code's other records
and a reason; the record switched off (with its batch) through the data entry API; the notice above the form with the
time in the installation's time zone, the targets set aside dimmed and marked, Switch off… hidden; Switch on again
after a confirmation; a batch's dialog saying its requests receive the product's targets and offering no others; the
records list's filter Switched off and its mark; Portuguese.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_switch_off_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import os
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
PORT, DATA_ENTRY_PORT = 8442, 3442
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_switch_off_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0",
                  PORTAL_TIME_ZONE="America/Sao_Paulo")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "embedded"
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import users  # noqa: E402
import tenants  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)

users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Acme Pharma", ["7891234"], "root")
users.create("eva", "eva-password-long", "editor", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
G = "07891234000170"
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def L(kind, path):
    return {"linktype": kind, "href": f"https://farma.example/{path}", "title": kind, "hreflang": ["pt"]}


mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Amoxicilina 500 mg", "defaultLinktype": "gs1:pip",
                        "links": [L("gs1:pip", "p"), L("gs1:epil", "bula.pdf"), L("gs1:promotion", "promo")]})
mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Lote L1", "defaultLinktype": "gs1:pip",
                        "qualifiers": [{"10": "L1"}], "links": [L("gs1:pip", "lot1")]})


def stored(qualifiers=None):
    return next(e for e in mock_data_entry.v3(f"01_{G}") if (e.get("qualifiers") or []) == (qualifiers or []))


def open_record(page, lot=""):
    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", G); page.wait_for_timeout(200)
    if lot:
        page.fill("#q-10", lot); page.wait_for_timeout(200)
    page.click("#open"); page.wait_for_timeout(1200)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1800}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", "eva"); page.fill("#password", "eva-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(500)

    # a new record: nothing to switch off
    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", "07891234000187"); page.wait_for_timeout(200); page.click("#open"); page.wait_for_timeout(1000)
    check("a record that does not exist yet: no Switch off…, no notice",
          page.is_hidden("#switch-off") and page.is_hidden("#switch-notice"))

    open_record(page)
    check("an existing record: Switch off… shown (Portuguese), no notice",
          page.is_visible("#switch-off") and page.inner_text("#switch-off").strip() == "Desligar…"
          and page.is_hidden("#switch-notice"), page.inner_text("#switch-off"))
    page.click("#switch-off"); page.wait_for_timeout(300)
    check("the dialog opens, titled, naming the code", page.is_visible("#switch-dialog")
          and "Desligar este registro?" in page.inner_text("#switch-title")
          and "09506" not in page.inner_text("#switch-text") and "7891234" in page.inner_text("#switch-text"),
          page.inner_text("#switch-text"))
    kept = page.inner_text("#switch-kept")
    check("…listing the safety-critical targets that still answer, not the others",
          "gs1:epil" in kept and "bula.pdf" in kept and "promo" not in kept and "gs1:pip" not in kept, kept)
    check("…saying what a scan will show", "Produto não é mais oferecido" in page.inner_text("#switch-note"),
          page.inner_text("#switch-note"))
    check("…offering the code's other record, checked", page.is_visible("#switch-others-box")
          and page.is_checked("#switch-others") and "1 registros" in page.inner_text("#switch-others-text"),
          page.inner_text("#switch-others-text"))
    shot(page, "1-dialog")
    page.click("#switch-cancel"); page.wait_for_timeout(300)
    check("Cancel closes it and writes nothing", page.is_hidden("#switch-dialog") and not stored().get("switchedOff"))

    page.click("#switch-off"); page.wait_for_timeout(300)
    page.fill("#switch-reason", "Descontinuado")
    page.click("#switch-confirm"); page.wait_for_timeout(1200)
    check("Switch off: the record and its batch switched off through the data entry API",
          stored().get("switchedOff") and stored([{"10": "L1"}]).get("switchedOff"), stored())
    status = page.inner_text("#status")
    check("…the status says how many records", "2" in status and "Desligado" in status, status)
    notice = page.inner_text("#switch-notice")
    check("…the notice above the form, with the time in the installation's time zone",
          page.is_visible("#switch-notice") and "Desligado desde" in notice and "Ligar de novo" in notice
          and "Z" not in notice.split("Desligado desde", 1)[1][:30], notice)
    check("…Switch off… hidden", page.is_hidden("#switch-off"))
    marks = page.eval_on_selector_all("#links > li", "rows => rows.map(r => [r.querySelector('.link-type').value,"
                                      " r.classList.contains('is-switched-off'), !!r.querySelector('.switch-chip')])")
    check("…the targets set aside dimmed and marked Switched off, the leaflet not",
          marks == [["gs1:pip", True, True], ["gs1:epil", False, False], ["gs1:promotion", True, True]], marks)
    shot(page, "2-switched-off")

    open_record(page)
    check("opened again: the notice and the marks stay", page.is_visible("#switch-notice")
          and page.locator("#links > li.is-switched-off").count() == 2)

    page.click("#switch-on"); page.wait_for_timeout(300)
    check("Switch on again asks first", page.is_visible("#ask-dialog") and "Ligar" in page.inner_text("#ask-text"),
          page.inner_text("#ask-text"))
    page.click("#ask-ok"); page.wait_for_timeout(1200)
    check("…the record switched on, its batch left off", not stored().get("switchedOff")
          and stored([{"10": "L1"}]).get("switchedOff"))
    check("…no notice, no marks, Switch off… back", page.is_hidden("#switch-notice")
          and page.locator("#links > li.is-switched-off").count() == 0 and page.is_visible("#switch-off"))

    open_record(page, "L1")
    check("the batch's record: switched off", page.is_visible("#switch-notice"))
    page.click("#switch-on"); page.wait_for_timeout(300); page.click("#ask-ok"); page.wait_for_timeout(1200)
    page.click("#switch-off"); page.wait_for_timeout(300)
    check("a batch's dialog says its requests receive the product's targets, offers no other records, keeps none",
          "receberá os destinos do produto" in page.inner_text("#switch-note") and page.is_hidden("#switch-others-box")
          and page.is_hidden("#switch-kept-title"), page.inner_text("#switch-note"))
    page.click("#switch-confirm"); page.wait_for_timeout(1200)

    # the records list
    page.goto(BASE + "#records"); page.wait_for_timeout(1500)
    options = page.eval_on_selector_all("#records-state option", "os => os.map(o => [o.value, o.textContent])")
    check("the records list's Status filter offers Switched off with how many", ["off", "Desligados · 1"] in options,
          options)
    page.select_option("#records-state", "off"); page.wait_for_timeout(400)
    rows = page.locator("#records-view table.records-table tbody tr")
    check("…which lists the batch only, marked Switched off since …", rows.count() == 1
          and "L1" in rows.first.inner_text() and "Desligado desde" in rows.first.inner_text(),
          [rows.nth(i).inner_text() for i in range(rows.count())])
    shot(page, "3-records")
    browser.close()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
