"""
The map of a record's answers in the editor, in a real browser (Playwright/Chromium;
Documentation/adr/0082-answer-map.md): Answer map only on a record that exists; the panel drawn under the actions
(the lead naming the code, the chips of the strict mode and the number of records, a line per kind of request with
its stations and its answer, the legend, the instant of the dates), closed and opened again; a recall's chip and its
red answer; the links no line reaches; on a phone the lines as lists of stations; English; drawn again after a save;
nothing the browser's rules refuse.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_answer_map_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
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
PORT, DATA_ENTRY_PORT = 8472, 3472
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_answer_map_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "embedded"
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import users  # noqa: E402
import tenants  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401

users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Acme Pharma", ["7891234"], "root")
users.create("eva", "eva-password-long", "editor", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
G, R = "07891234000170", "07891234000187"
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def L(kind, path, lang="pt", **extra):
    return {"linktype": kind, "href": f"https://farma.example/{path}", "title": kind.split(":")[1], "hreflang": [lang],
            **extra}


ended = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Amoxicilina 500 mg", "defaultLinktype": "gs1:pip",
                        "links": [L("gs1:pip", "p"), L("gs1:pip", "en", "en"), L("gs1:epil", "bula.pdf"),
                                  L("gs1:epil", "bula-2025.pdf", validUntil=ended)]})
mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Lote L1", "defaultLinktype": "gs1:pip",
                        "qualifiers": [{"10": "L1"}], "links": [L("gs1:pip", "lot1"), L("gs1:epil", "lot1.pdf")]})
mock_data_entry.upsert({"anchor": f"/01/{R}", "itemDescription": "Recalled", "defaultLinktype": "gs1:pip",
                        "recall": {"since": ended},
                        "links": [L("gs1:pip", "r"), L("gs1:recallStatus", "r-recall")]})


def open_record(page, value, lot=""):
    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", value); page.wait_for_timeout(200)
    page.fill("#q-10", lot); page.wait_for_timeout(200)
    page.click("#open"); page.wait_for_timeout(1200)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1800}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", "eva"); page.fill("#password", "eva-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)

    open_record(page, G, "L9")
    check("a record that does not exist yet: no Answer map", page.locator("#answer-map-toggle").is_hidden())
    open_record(page, G, "L1")
    toggle = page.locator("#answer-map-toggle")
    check("an existing record: Mapa de respostas beside Histórico, closed",
          toggle.is_visible() and toggle.text_content().strip() == "Mapa de respostas"
          and toggle.get_attribute("aria-expanded") == "false" and page.locator("#answer-map").is_hidden())
    toggle.click(); page.wait_for_timeout(1200)
    shot(page, "1-map")
    panel = page.locator("#answer-map")
    check("…opens the panel: its title and the lead naming the code", panel.is_visible()
          and page.locator("#answer-map-title").text_content() == "Como o Resolver responde a este código"
          and f"(01) {G}" in page.locator("#answer-map-lead").text_content()
          and toggle.get_attribute("aria-expanded") == "true")
    chips = page.locator("#answer-map-chips span").all_text_contents()
    check("…the chips: strict mode off, the code's 2 records", chips == ["Modo estrito: desligado",
                                                                         "Cadastros deste código: 2"], chips)
    groups = page.locator("#answer-map-draw svg > g")
    kinds = [g.get_attribute("data-kind") for g in groups.all()]
    check("…a line per kind of request, drawn in the SVG (the code, English, the batch, another batch, a serial number, "
          "the types, the linkset)", kinds[:5] == ["key", "language", "record", "otherBatch", "serial"]
          and kinds[-1] == "linkset" and len(kinds) >= 8, kinds)
    other = page.locator('#answer-map-draw g[data-kind="otherBatch"]')
    check("…another batch: a hollow station 'sem cadastro', then the code answers: 307 to the product page, walk-up",
          "sem cadastro" in other.text_content() and other.locator('circle[data-state="answer"]').count() == 1
          and other.locator('circle[fill="#fff"]').count() == 1
          and "307 → pip" in other.text_content() and "sobe de nível" in other.text_content(), other.text_content())
    lang = page.locator('#answer-map-draw g[data-kind="language"]').text_content()
    check("…the line in English names the language and answers with the English link", "Inglês" in lang
          and "Accept-Language: en" in lang and "en" in lang, lang)
    check("…the legend and the instant the dates were read", "termina sem resposta" in
          page.locator("#answer-map-legend").text_content()
          and page.locator("#answer-map-note").text_content().startswith("Datas de validade lidas em"))
    unreached = page.locator("#answer-map-unreached")
    check("…the product's leaflet past its end among the links no request reaches, with its date",
          unreached.is_visible() and "bula-2025" not in unreached.text_content()
          and "epil" in unreached.text_content() and "encerrado em" in unreached.text_content(), unreached.text_content())
    toggle.click(); page.wait_for_timeout(300)
    check("Mapa de respostas again closes it", panel.is_hidden() and toggle.get_attribute("aria-expanded") == "false")

    # drawn again after a save: a batch leaflet removed, the leaflet line now walks up
    toggle.click(); page.wait_for_timeout(1000)
    before = page.locator('#answer-map-draw g[data-kind="type"]').all_text_contents()
    rows = page.locator("#links > li")
    for i in range(rows.count()):
        if rows.nth(i).locator(".url").input_value().endswith("lot1.pdf"):
            rows.nth(i).locator(".remove").click()
            break
    page.wait_for_timeout(300)
    page.click("#save"); page.wait_for_timeout(1800)
    after = page.locator('#answer-map-draw g[data-kind="type"]').all_text_contents()
    check("after a save the open map is drawn again from the saved records", page.locator("#answer-map").is_visible()
          and after != before and any("sobe de nível" in t and "epil" in t for t in after), (before, after))

    # a recall in effect
    open_record(page, R)
    page.locator("#answer-map-toggle").click(); page.wait_for_timeout(1200)
    shot(page, "2-recall")
    chips = page.locator("#answer-map-chips span").all_text_contents()
    key = page.locator('#answer-map-draw g[data-kind="key"]')
    check("a recall in effect: its chip, and the scan of the code answered by the notice (kind recall)",
          any(c.startswith("Recall de O código desde") for c in chips) and key.get_attribute("data-answer") == "recall"
          and "o aviso do recall" in key.text_content(), (chips, key.text_content()))

    # English
    page.evaluate("I18N.setLocale('en-GB')"); page.wait_for_timeout(300)
    open_record(page, G, "L1")
    page.locator("#answer-map-toggle").click(); page.wait_for_timeout(1200)
    check("in English: Answer map, How the resolver answers this code, Scan of the code",
          page.locator("#answer-map-toggle").text_content().strip() == "Answer map"
          and page.locator("#answer-map-title").text_content() == "How the resolver answers this code"
          and "Scan of the code" in page.locator('#answer-map-draw g[data-kind="key"]').text_content())

    # a phone: the lines as lists of stations
    phone = browser.new_context(locale="pt-BR", viewport={"width": 390, "height": 1600}).new_page()
    phone.goto(BASE + "login")
    phone.fill("#username", "eva"); phone.fill("#password", "eva-password-long"); phone.click("#login-submit")
    phone.wait_for_url(BASE + "#overview", timeout=5000)
    open_record(phone, G, "L1")
    phone.locator("#answer-map-toggle").click(); phone.wait_for_timeout(1200)
    shot(phone, "3-phone")
    items = phone.locator("#answer-map-rows > li")
    check("on a phone: no drawing, a list per line with its stations (passed ones struck through) and its answer",
          phone.locator("#answer-map-draw").is_hidden() and items.count() == groups.count()
          and items.nth(3).locator("ol li.is-pass").count() == 1 and items.nth(3).locator("ol li").last
          .text_content().startswith("307 →"), items.count())
    browser.close()

print(f"\n{'FAILED' if failures else 'ALL PASSED'}: {len(failures)} failure(s)")
sys.exit(1 if failures else 0)
