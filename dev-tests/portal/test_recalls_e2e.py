"""
Recalls in the editor, the records list, the overview and the Requests screen, in a real browser (Playwright/Chromium;
Documentation/adr/0078-records-switched-off-and-recalls.md, third delivery): Start a recall… on the key's own record
and on a batch's, not on a serial number's nor on a record that does not exist; the dialog naming the product, offering
the whole product or one batch (with what each covers), prefilled with the record's recall status link, saying what a
scan will open; a batch without a record refused without its value, then created with the notice only; the reason
asked for when the organisation requires one (the reason dialog over the recall's); the notice above the form with
the time in the installation's time zone and End the recall… after a confirmation; a batch's record under its
product's recall told so; the records list's filter Under recall and its marks; the overview's tiles; the Requests
screen's filter Recall notice and its mark; Portuguese.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_recalls_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
PORT, DATA_ENTRY_PORT = 8452, 3452
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_recalls_e2e_{os.getpid()}",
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
import reasons  # noqa: E402
import requestlog  # noqa: E402

users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Acme Remedios", ["7894682"], "root")
users.create("eva", "eva-password-long", "editor", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
G = "07894682000136"
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        dialog = page.locator("dialog[open]")            # a dialog is drawn on its own, the page in full otherwise
        if dialog.count():
            dialog.first.screenshot(path=os.path.join(SHOTS, name + ".png"))
        else:
            page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def L(kind, path):
    return {"linktype": kind, "href": f"https://farma.example/{path}", "title": kind, "hreflang": ["pt"]}


mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Amoxicilina 500 mg", "defaultLinktype": "gs1:pip",
                        "links": [L("gs1:pip", "p"), L("gs1:epil", "bula.pdf"), L("gs1:recallStatus", "recall")]})
for qualifiers in ([{"10": "L1"}], [{"21": "S1"}]):
    mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Lote", "defaultLinktype": "gs1:pip",
                            "qualifiers": qualifiers, "links": [L("gs1:pip", "lot1")]})


def stored(qualifiers=None):
    return next((e for e in mock_data_entry.v3(f"01_{G}") if (e.get("qualifiers") or []) == (qualifiers or [])), None)


def open_record(page, lot="", serial=""):
    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", G); page.wait_for_timeout(200)
    if lot:
        page.fill("#q-10", lot); page.wait_for_timeout(200)
    if serial:
        page.fill("#q-21", serial); page.wait_for_timeout(200)
    page.click("#open"); page.wait_for_timeout(1200)


now = datetime.now(timezone.utc).replace(tzinfo=None)
requestlog.events().insert_one({"t": now - timedelta(minutes=5), "m": "GET", "f": "uri", "s": 307, "o": "redirect",
                                "dev": "mobile", "ai": "01", "v": G, "cp": G[1:], "rc": "batch", "q": {"10": "L1"},
                                "expiresAt": now + timedelta(days=90)})

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1800}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", "eva"); page.fill("#password", "eva-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(500)

    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", "07894682000143"); page.wait_for_timeout(200); page.click("#open"); page.wait_for_timeout(1000)
    check("a record that does not exist yet: no Start a recall…, no notice",
          page.is_hidden("#recall-start") and page.is_hidden("#recall-notice"))
    open_record(page, serial="S1")
    check("a serial number's record: no Start a recall…", page.is_hidden("#recall-start"))

    open_record(page)
    check("the key's own record: Start a recall… shown (Portuguese), no notice",
          page.is_visible("#recall-start") and page.inner_text("#recall-start").strip() == "Iniciar recall…"
          and page.is_hidden("#recall-notice"), page.inner_text("#recall-start"))
    page.click("#recall-start"); page.wait_for_timeout(300)
    check("the dialog opens, titled, naming the product and its code", page.is_visible("#recall-dialog")
          and page.inner_text("#recall-title").strip() == "Iniciar recall"
          and "Amoxicilina 500 mg" in page.inner_text("#recall-record") and G[1:] in page.inner_text("#recall-record"),
          page.inner_text("#recall-record"))
    check("…offering the whole product (its 3 records), chosen, or one batch",
          page.is_checked("#recall-product") and "(3 registros)" in page.inner_text("#recall-product-text")
          and page.is_visible("#recall-batch-box"), page.inner_text("#recall-product-text"))
    check("…prefilled with the record's recall status link and its language",
          page.input_value("#recall-url") == "https://farma.example/recall" and page.input_value("#recall-language") == "pt")
    check("…saying that the Suite is not validated for healthcare", page.is_visible("#recall-health-note")
          and "Não validado para a saúde" in page.inner_text("#recall-health-note"), page.inner_text("#recall-dialog")[:300])
    check("…saying what every scan of the product will open", "qualquer escaneamento do produto"
          in page.inner_text("#recall-effect"), page.inner_text("#recall-effect"))
    page.check("#recall-batch"); page.wait_for_timeout(200)
    page.click("#recall-confirm"); page.wait_for_timeout(500)
    check("one batch without its value: Type the batch., nothing written, the dialog open",
          page.is_visible("#recall-msg") and "Digite o lote" in page.inner_text("#recall-msg")
          and page.is_visible("#recall-dialog") and stored([{"10": "L7"}]) is None, page.inner_text("#recall-msg"))
    page.fill("#recall-lot", "L1"); page.wait_for_timeout(200)
    check("…a batch with a record says so, and what a scan of it will open",
          "tem registro próprio" in page.inner_text("#recall-batch-note")
          and "lote L1" in page.inner_text("#recall-effect"), page.inner_text("#recall-batch-note"))
    page.fill("#recall-lot", "L7"); page.wait_for_timeout(200)
    check("…a batch without one says it gets one, with the notice only",
          "só com o aviso" in page.inner_text("#recall-batch-note"), page.inner_text("#recall-batch-note"))
    page.fill("#recall-url", "https://farma.example/recall/L7")
    page.fill("#recall-reason", "Desvio de qualidade")
    shot(page, "1-dialog")
    page.click("#recall-confirm"); page.wait_for_timeout(1500)
    batch = stored([{"10": "L7"}]) or {}
    check("Start the recall: the batch's record created with the notice only and the recall",
          (batch.get("recall") or {}).get("since") and [l["href"] for l in batch.get("links") or []]
          == ["https://farma.example/recall/L7"], batch)
    check("…the dialog closed, the status says so", page.is_hidden("#recall-dialog")
          and "Recall iniciado" in page.inner_text("#status"), page.inner_text("#status"))

    reasons.set_required(acme["id"], True, "root")
    page.click("#recall-start"); page.wait_for_timeout(300)
    page.fill("#recall-url", "https://farma.example/recall/produto")
    page.click("#recall-confirm"); page.wait_for_timeout(800)
    check("a reason required and none typed: the reason dialog asks for it, over the recall's",
          page.is_visible("#reason-dialog") and "recall" in page.inner_text("#reason-changes").lower(),
          page.inner_text("#reason-changes"))
    page.fill("#reason-input", "Contaminação"); page.click("#reason-ok"); page.wait_for_timeout(1500)
    check("…given: the product's recall started", (stored().get("recall") or {}).get("since"), stored())
    notice = page.inner_text("#recall-notice")
    check("…the notice above the form: since when (installation's time zone), the whole product, the notice's address",
          page.is_visible("#recall-notice") and "Recall em andamento desde" in notice and "o produto inteiro" in notice
          and "https://farma.example/recall/produto" in notice and "Z —" not in notice, notice)
    check("…the form shows the notice as a target (opened again)", "https://farma.example/recall/produto"
          in page.eval_on_selector_all("#links .url", "xs => xs.map(x => x.value)"))
    shot(page, "2-recall")

    open_record(page, "L1")
    check("a batch's record under its product's recall is told so, with Start a recall… for itself",
          page.is_visible("#recall-notice") and "está em recall desde" in page.inner_text("#recall-notice")
          and page.is_hidden("#recall-end") and page.is_visible("#recall-start"), page.inner_text("#recall-notice"))

    open_record(page)
    page.click("#recall-end"); page.wait_for_timeout(300)
    check("End the recall… asks first", page.is_visible("#ask-dialog") and "Encerrar o recall" in page.inner_text("#ask-text"),
          page.inner_text("#ask-text"))
    page.click("#ask-ok"); page.wait_for_timeout(600)
    page.fill("#reason-input", "Recall concluído"); page.click("#reason-ok"); page.wait_for_timeout(1500)
    check("…with the reason: the recall ended, the notice gone, the status says so", not stored().get("recall")
          and page.is_hidden("#recall-notice") and "Recall encerrado" in page.inner_text("#status"),
          page.inner_text("#status"))

    page.goto(BASE + "#records"); page.wait_for_timeout(1500)
    options = page.eval_on_selector_all("#records-state option", "os => os.map(o => [o.value, o.textContent])")
    check("the records list's Status filter offers Under recall with how many", ["recall", "Em recall · 1"] in options,
          options)
    page.select_option("#records-state", "recall"); page.wait_for_timeout(400)
    rows = page.locator("#records-view table.records-table tbody tr")
    check("…which lists the batch L7, marked Recall: batch since …", rows.count() == 1
          and "L7" in rows.first.inner_text() and "Recall: lote desde" in rows.first.inner_text(),
          [rows.nth(i).inner_text() for i in range(rows.count())])
    shot(page, "3-records")

    page.goto(BASE + "#overview"); page.wait_for_timeout(2000)
    tiles = page.inner_text("#overview-records-tiles")
    check("the overview's tiles: recalls in effect (0 of a product, 1 of a batch) and the scans that opened a notice",
          "Recalls em andamento" in tiles and "0 de produto, 1 de lote" in tiles
          and "Escaneamentos que abriram um aviso de recall" in tiles, tiles)

    page.goto(BASE + "#requests"); page.wait_for_timeout(1500)
    values = page.eval_on_selector_all("#requests-outcome option", "os => os.map(o => o.value)")
    check("the Requests screen offers the filter Recall notice", "recall" in values, values)
    page.select_option("#requests-outcome", "recall"); page.wait_for_timeout(1500)
    marks = page.eval_on_selector_all(".requests-recall", "xs => xs.map(x => x.textContent)")
    check("…and marks the request a batch's notice answered", marks == ["aviso de recall: lote"], marks)
    shot(page, "4-requests")
    browser.close()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
