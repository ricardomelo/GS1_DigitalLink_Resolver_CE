"""
An organisation's details in a real browser (Playwright/Chromium; Documentation/adr/0079-organisation-details.md): the
tab Details opens the organisation's page; its groups Identity, Address, Contact and Publication; the countries named
and sorted in the screen's language; a save kept and journalled; a GLN outside the organisation's prefixes refused with
the prefixes named, then kept when declared and marked declared; a refusal naming the field in the screen's language;
the operator's page; read only in support access; an editor never reaches it; the organisation's time zone (ADR
0087: chosen in Details and saved with it, the editor's dates named in it, the operator's the installation's, read
only in support access); Portuguese and English.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_org_details_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import os
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
PORT, DATA_ENTRY_PORT = 8462, 3462
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_org_details_e2e_{os.getpid()}",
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
acme = tenants.create("Acme Pharma", ["7894900"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
users.create("eva", "eva-password-long", "editor", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
ACME_GLN, OTHER_GLN = "7894900000016", "7891000100103"
GTIN = "07894900000023"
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
    page = browser.new_context(locale=locale, viewport={"width": 1280, "height": 1800}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", name); page.fill("#password", f"{name}-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(400)
    return page


def stored():
    return (store.col("tenants").find_one({"_id": acme["id"]}) or {}).get("details") or {}


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ana = sign_in(browser, "ana", "pt-BR")
    ana.goto(BASE + "#organisation"); ana.wait_for_timeout(1000)
    check("the organisation's page opens on its tab Details (Portuguese: Dados), the first",
          ana.get_attribute("#org-tab-details", "aria-selected") == "true"
          and ana.inner_text("#org-tabs [role=tab] >> nth=0").strip() == "Dados", ana.inner_text("#org-tabs"))
    panel = ana.inner_text("#org-panel")
    check("…its groups Identity, Address, Contact and Publication, empty at first",
          all(w in panel for w in ("Identidade", "Endereço", "Contato", "Publicação"))
          and ana.input_value("#org-details-legalName") == "" and not ana.is_checked("#org-details-published"), panel)
    check("…the GLN's hint names the organisation's prefix", "7894900" in ana.inner_text("#org-details-gln-note"))
    names = ana.eval_on_selector_all("#org-details-country option", "o => o.map(x => x.textContent)")
    check("…the countries named in Portuguese and sorted in it, after an empty choice",
          len(names) == 250 and names[0] == "— nenhum país —" and "Brasil" in names and "Alemanha" in names
          and names.index("Alemanha") < names.index("Brasil") < names.index("Estados Unidos") < names.index("Zâmbia")
          and names.index("África do Sul") < names.index("Alemanha"), names[:5])
    ana.fill("#org-details-legalName", "Acme Pharma Indústria Ltda.")
    ana.fill("#org-details-gln", OTHER_GLN)
    ana.fill("#org-details-street", "Av. Paulista, 1000\nConjunto 12")
    ana.fill("#org-details-locality", "São Paulo")
    ana.select_option("#org-details-country", "BR")
    ana.fill("#org-details-email", "sac@acme.example")
    ana.fill("#org-details-website", "https://acme.example")
    ana.check("#org-details-published")
    ana.click("#org-save-details"); ana.wait_for_timeout(600)
    status = ana.inner_text("#org-status")
    check("a GLN outside the organisation's prefixes: refused, the prefixes named, nothing kept",
          "7891000100103" in status and "7894900" in status and "outro prefixo" in status and stored() == {}, status)
    shot(ana, "1-gln-outside")
    ana.check("#org-details-glnDeclared")
    ana.click("#org-save-details"); ana.wait_for_timeout(800)
    check("…declared: saved (Dados salvos.)", "Dados salvos." in ana.inner_text("#org-status")
          and stored().get("gln") == OTHER_GLN and stored().get("glnDeclared") is True
          and stored().get("street") == "Av. Paulista, 1000\nConjunto 12" and stored().get("published") is True,
          (ana.inner_text("#org-status"), stored()))
    check("…the GLN marked declared, the last change named", "declarado" in ana.inner_text("#org-details-gln-note")
          and "ana" in ana.inner_text("#org-details-state"), ana.inner_text("#org-details-gln-note"))
    check("…journalled with the names of the fields", store.col("journal").find_one(
        {"action": "organisation-details", "tenant": acme["id"]}) is not None)
    shot(ana, "2-saved")
    ana.fill("#org-details-website", "http://acme.example")
    ana.click("#org-save-details"); ana.wait_for_timeout(600)
    check("a website that is not https: refused", "https://" in ana.inner_text("#org-status")
          and stored().get("website") == "https://acme.example", ana.inner_text("#org-status"))
    ana.fill("#org-details-website", "https://acme.example")
    ana.fill("#org-details-legalName", "A" * 161)
    ana.click("#org-save-details"); ana.wait_for_timeout(600)
    check("…a legal name too long: the field named in Portuguese, with its maximum",
          "Razão social" in ana.inner_text("#org-status") and "160" in ana.inner_text("#org-status"),
          ana.inner_text("#org-status"))
    # its time zone (ADR 0087, mock-up 71)
    ana.goto(BASE + "#records"); ana.wait_for_timeout(300)
    ana.goto(BASE + "#organisation"); ana.wait_for_timeout(1000)
    first = ana.eval_on_selector("#org-time-zone-select", "s => s.options[0].textContent")
    check("Details ends with its time zone: the installation's first and chosen, then the IANA zones with their offset",
          ana.is_visible("#org-time-zone") and first.startswith("O da instalação — UTC")
          and ana.input_value("#org-time-zone-select") == ""
          and ana.locator("#org-time-zone-select option[value='Europe/Lisbon']").count() == 1, first)
    shot(ana, "4-time-zone")
    ana.select_option("#org-time-zone-select", "Europe/Lisbon")
    ana.click("#org-save-details"); ana.wait_for_timeout(800)
    check("…saved with the details' button: kept, and shown chosen",
          (store.col("tenants").find_one({"_id": acme["id"]}) or {}).get("timeZone") == "Europe/Lisbon"
          and ana.input_value("#org-time-zone-select") == "Europe/Lisbon")
    ana.request.post(BASE + "api/record", headers={"Origin": f"http://127.0.0.1:{PORT}"}, data={
        "key": "01", "value": GTIN, "description": "Amoxicillin", "links": [
            {"linkType": "gs1:pip", "url": "https://acme.example/p", "title": "", "hreflang": ["en"]}]})
    ana.goto(BASE); ana.wait_for_timeout(300); ana.reload(); ana.wait_for_timeout(1200)
    ana.fill("#key-value", GTIN); ana.wait_for_timeout(200); ana.click("#open"); ana.wait_for_timeout(1200)
    zone_text = ana.evaluate("document.querySelector('#links .dates-zone')?.textContent || ''")
    check("the editor's dates are named in the organisation's zone (mock-up 72)",
          "Europe/Lisbon" in zone_text and "Acme Pharma" in zone_text, zone_text)
    ana.context.close()

    eva = sign_in(browser, "eva", "en-GB")
    eva.goto(BASE + "#organisation"); eva.wait_for_timeout(800)
    check("an editor never reaches the organisation's page (its tabs not shown)",
          not eva.is_visible("#org-tab-details"))
    eva.context.close()

    root = sign_in(browser, "root", "en-GB")
    root.goto(BASE + "#organisation?id=operator"); root.wait_for_timeout(1000)
    check("the operator's page: Details first (English), the GLN's hint for the keys no organisation holds",
          root.get_attribute("#org-tab-details", "aria-selected") == "true"
          and "Within no organisation's prefixes" in root.inner_text("#org-details-gln-note"),
          root.inner_text("#org-panel")[:300])
    root.fill("#org-details-legalName", "The Operator Ltd")
    root.fill("#org-details-gln", ACME_GLN)
    root.click("#org-save-details"); root.wait_for_timeout(600)
    check("…a GLN within an organisation's prefixes refused for the operator",
          "within an organisation's prefixes" in root.inner_text("#org-status"), root.inner_text("#org-status"))
    root.fill("#org-details-gln", "")
    root.click("#org-save-details"); root.wait_for_timeout(600)
    check("the operator's time zone is the installation's, said with where it is set, nothing to choose",
          "PORTAL_TIME_ZONE" in root.inner_text("#org-time-zone") and root.locator("#org-time-zone-select").count() == 0)
    check("…saved without it", "Details saved." in root.inner_text("#org-status")
          and store.get_setting("organisation.details")["details"] == {"legalName": "The Operator Ltd"})
    root.evaluate(f"""fetch('api/support', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
                   body: JSON.stringify({{tenant: '{acme["id"]}', reason: 'ticket 9 check'}})}})""")
    root.wait_for_timeout(500)
    root.goto(BASE + "#records"); root.wait_for_timeout(300)
    root.goto(BASE + "#organisation"); root.wait_for_timeout(1200)
    check("in support access: read only, said above the fields, no Save",
          root.is_visible("#org-details-readonly") and root.is_disabled("#org-details-legalName")
          and root.locator("#org-save-details").count() == 0
          and root.input_value("#org-details-legalName") == "Acme Pharma Indústria Ltda."
          and root.is_disabled("#org-time-zone-select"),
          root.inner_text("#org-panel")[:300])
    shot(root, "3-support")
    browser.close()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
