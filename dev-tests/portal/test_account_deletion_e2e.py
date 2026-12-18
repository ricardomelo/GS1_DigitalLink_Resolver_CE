#!/usr/bin/env python3
"""
Deleting one's own account in a real browser (Playwright/Chromium; Documentation/adr/0086-account-and-organisation-
deletion.md, deliveries 1 and 2; mock-ups 66 to 70): Options → Delete my account… (Portuguese: Excluir minha conta…); the dialog
saying what goes (the API keys counted only when there are some) and what stays, the archive offered, the user name and
password asked; a wrong user name refused in place; with mail, the link sent; the link opened on the sign-in page
(#delete=…), naming the account and the grace days, and confirmed; signing in again shows only the closed account's
page (its day, Escape does not close it), whose Cancel the deletion opens the portal again; without mail, the account
closed at once and the sign-in page saying so; an administrator's Users list showing the day and cancelling it; an
organisation's last administrator's dialog (delivery 2, mock-up 67: the organisation named, its counts, the way to
Users, the records' choice), its link naming the organisation, the closed page naming it, its other people kept out,
Organisations showing it and cancelling it (mock-up 70); English, and Arabic from right to left.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_account_deletion_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import os
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
PORT, DATA_ENTRY_PORT = 8498, 3498
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_account_deletion_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0",
                  PORTAL_MAIL_HOST="127.0.0.1", PORTAL_MAIL_PORT="2599", PORTAL_MAIL_SECURITY="starttls",
                  PORTAL_MAIL_FROM="Link portal <noreply@example.org>")
os.environ.pop("PORTAL_DELETION_GRACE_DAYS", None)
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "embedded"
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import users  # noqa: E402
import tenants  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import deletion  # noqa: E402
import mail  # noqa: E402

DELIVERED = []
mail.send = lambda msg: DELIVERED.append({"to": msg["To"], "subject": msg["Subject"],
                                          "text": msg.get_body(("plain",)).get_content()}) or "250 ok"

users.create("root", "root-password-long", "admin", must_change=False, email="root@operator.example")
acme = tenants.create("Acme Foods", ["7891234"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False, email="ana@acme.example")
users.create("edu", "edu-password-long", "editor", tenant=acme["id"], must_change=False, email="edu@acme.example")
users.create("lia", "lia-password-long", "reader", tenant=acme["id"], must_change=False)
users.create("nur", "nur-password-long", "reader", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def sign_in(context, name, wait=True):
    page = context.new_page()
    page.goto(BASE + "login")
    page.fill("#username", name); page.fill("#password", f"{name}-password-long"); page.click("#login-submit")
    if wait:
        page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(500)
    return page


def open_dialog(page):
    page.click("#user-button"); page.click("#menu-options")
    page.wait_for_selector("#account-deletion-open", state="visible")
    page.click("#account-deletion-open")
    page.wait_for_selector("#deletion-submit", state="visible", timeout=5000)


def wait_mail(subject_part, to_part):
    for _ in range(100):
        found = [m for m in DELIVERED if subject_part in m["subject"] and to_part in m["to"]]
        if found:
            return found[-1]
        threading.Event().wait(0.1)
    return None


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    context = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1300})
    page = sign_in(context, "edu")
    page.click("#user-button"); page.click("#menu-options")
    page.wait_for_selector("#account-deletion-open", state="visible")
    check("Options shows Excluir minha conta… below Seus dados, with the 30 days",
          page.inner_text("#account-deletion-title") == "Excluir minha conta"
          and "30 dias" in page.inner_text("#account-deletion-intro")
          and page.evaluate("() => { const d = document.querySelector('#your-data'), z = document.querySelector('#account-deletion');"
                            " return Boolean(d.compareDocumentPosition(z) & Node.DOCUMENT_POSITION_FOLLOWING); }"))
    shot(page, "66-options")
    page.click("#account-deletion-open")
    page.wait_for_selector("#deletion-submit", state="visible", timeout=5000)
    check("the dialog says what goes after 30 days and what stays",
          "30 dias" in page.inner_text("#deletion-goes-title") and "trilha de auditoria" in page.inner_text(".deletion-box.stays")
          and "cópias de segurança" in page.inner_text(".deletion-box.stays"))
    check("no API keys of the person: their line is hidden", page.is_hidden("#deletion-keys"))
    check("with mail, the button sends the confirmation link, the note says so",
          page.inner_text("#deletion-submit") == "Enviar o link de confirmação" and "link" in page.inner_text("#deletion-note"))
    check("the password asked, no code without two-step verification",
          page.is_visible("#deletion-password") and page.is_hidden("#deletion-code-field"))
    shot(page, "67-dialog")
    page.fill("#deletion-username", "Edu"); page.fill("#deletion-password", "edu-password-long")
    page.click("#deletion-submit"); page.wait_for_timeout(600)
    check("a wrong user name is refused in place, the password emptied",
          "nome de usuário" in page.inner_text("#deletion-status") and page.input_value("#deletion-password") == ""
          and not deletion.closing(users.get("edu")))
    page.fill("#deletion-username", "edu"); page.fill("#deletion-password", "edu-password-long")
    page.click("#deletion-submit"); page.wait_for_timeout(800)
    check("the link is sent: the status names the address, the form goes, Cancelar becomes Fechar",
          "edu@acme.example" in page.inner_text("#deletion-status") and page.is_hidden("#deletion-content")
          and page.is_hidden("#deletion-submit") and page.inner_text("#deletion-cancel") == "Fechar")
    message = wait_mail("exclusão", "edu@acme.example")
    link = next((w for w in (message or {}).get("text", "").split() if "#delete=" in w), None)
    check("the e-mail carries the link to the sign-in page", link and link.startswith(
        "http://127.0.0.1:%d/portal/login#delete=" % PORT), message)
    context.close()

    context = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
    page = context.new_page()
    page.goto(link)
    page.wait_for_selector("#delete-submit", state="visible", timeout=5000)
    check("the link's page names the account and the 30 days, the token gone from the address",
          "edu" in page.inner_text("#delete-lede") and "30 dias" in page.inner_text("#delete-lede")
          and "#delete=" not in page.url)
    shot(page, "login-delete-link")
    page.click("#delete-submit"); page.wait_for_timeout(600)
    check("confirmed: the page gives the day, the account closed",
          "será excluída em" in page.inner_text("#delete-status") and deletion.closing(users.get("edu"))
          and page.is_hidden("#delete-fields"))
    page.goto(BASE + "login")
    page.fill("#username", "edu"); page.fill("#password", "edu-password-long"); page.click("#login-submit")
    page.wait_for_selector("#closing-dialog[open]", timeout=5000)
    page.wait_for_timeout(300)
    check("signing in again shows only the closed account's page with its day",
          page.inner_text("#closing-title") == "Sua conta será excluída" and page.inner_text("#closing-day").strip()
          and page.inner_text("#closing-day") in page.inner_text("#closing-text"))
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    check("Escape does not close it", page.is_visible("#closing-dialog"))
    shot(page, "68-closed")
    page.click("#closing-cancel")
    page.wait_for_selector("#closing-dialog", state="hidden", timeout=5000)
    page.wait_for_timeout(500)
    check("Cancelar a exclusão opens the portal again", not deletion.closing(users.get("edu"))
          and page.is_visible("#user-button"))
    context.close()

    # without mail: closed at once
    context = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1300})
    page = sign_in(context, "lia")
    open_dialog(page)
    check("without an address the button deletes at once, the note says when",
          page.inner_text("#deletion-submit") == "Excluir minha conta" and "30 dias" in page.inner_text("#deletion-note"))
    page.fill("#deletion-username", "lia"); page.fill("#deletion-password", "lia-password-long")
    page.click("#deletion-submit")
    page.wait_for_url("**/login?reason=deletionScheduled", timeout=5000)
    page.wait_for_timeout(400)
    check("the account closed, the sign-in page says how to change one's mind",
          deletion.closing(users.get("lia")) and "entre de novo" in page.inner_text("#login-status"))
    context.close()

    # an administrator sees it in Users and cancels it
    context = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1100})
    page = sign_in(context, "ana")
    page.goto(BASE + "#users"); page.wait_for_selector("#users-body tr", timeout=5000); page.wait_for_timeout(400)
    row = page.locator("#users-body tr", has_text="lia")
    check("Users shows Exclusão em <day> for the closed account", "Exclusão em" in row.inner_text()
          and row.locator(".user-deletion").count() == 1)
    shot(page, "69-users")
    row.get_by_role("button", name="Cancelar a exclusão").click(); page.wait_for_timeout(600)
    check("its Cancelar a exclusão opens the account again", not deletion.closing(users.get("lia"))
          and "lia" in page.inner_text("#users-status"))
    # the organisation's last administrator (delivery 2, mock-up 67)
    page.click("#user-button"); page.click("#menu-options")
    page.wait_for_selector("#account-deletion-open", state="visible"); page.click("#account-deletion-open")
    page.wait_for_selector("#deletion-organisation", state="visible", timeout=5000)
    page.wait_for_timeout(300)
    check("the last administrator's dialog: its title, the organisation named, the counts",
          page.inner_text("#deletion-dialog-title") == "Excluir minha conta e a organização"
          and "Acme Foods" in page.inner_text("#deletion-org-lede")
          and page.locator("#deletion-counts > span").count() == 5
          and page.locator("#deletion-counts > span").first.inner_text().startswith("4"))
    check("it lists what goes with the organisation and asks about the records",
          "4 pessoas" in page.inner_text("#deletion-goes-people") and page.is_visible("#deletion-records")
          and page.is_checked("#deletion-records-delete") and page.is_visible("#deletion-org-export")
          and page.inner_text("#deletion-submit") == "Enviar o link de confirmação")
    shot(page, "67-dialog-organisation")
    page.check("#deletion-way-admin"); page.wait_for_timeout(200)
    check("making someone else administrator first leaves only the way to Users",
          page.is_hidden("#deletion-details") and page.is_hidden("#deletion-submit") and page.is_visible("#deletion-open-users"))
    page.check("#deletion-way-organisation"); page.wait_for_timeout(200)
    page.check("#deletion-records-operator")
    page.fill("#deletion-username", "ana"); page.fill("#deletion-password", "ana-password-long")
    page.click("#deletion-submit"); page.wait_for_timeout(800)
    check("the link is sent for the account and the organisation", "ana@acme.example" in page.inner_text("#deletion-status")
          and not deletion.tenant_closing(tenants.get(acme["id"])))
    message = wait_mail("exclusão", "ana@acme.example")
    link = next((w for w in (message or {}).get("text", "").split() if "#delete=" in w), None)
    context.close()
    context = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
    page = context.new_page()
    page.goto(link)
    page.wait_for_selector("#delete-submit", state="visible", timeout=5000)
    check("the link's page names the organisation and the records left to the installation",
          "Acme Foods" in page.inner_text("#delete-lede") and "ficam com a instalação" in page.inner_text("#delete-lede"))
    page.click("#delete-submit"); page.wait_for_timeout(600)
    check("confirmed: the organisation closed, its records left to the installation",
          (deletion.tenant_closing(tenants.get(acme["id"])) or {}).get("records") == "operator")
    page.goto(BASE + "login")
    page.fill("#username", "ana"); page.fill("#password", "ana-password-long"); page.click("#login-submit")
    page.wait_for_selector("#closing-dialog[open]", timeout=5000)
    page.wait_for_timeout(300)
    check("the administrator who asked sees the closed page naming the organisation",
          "Acme Foods" in page.inner_text("#closing-text") and "registros continuam" in page.inner_text("#closing-text"))
    context.close()
    context = browser.new_context(locale="pt-BR", viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    page.goto(BASE + "login")
    page.fill("#username", "edu"); page.fill("#password", "edu-password-long"); page.click("#login-submit")
    page.wait_for_timeout(800)
    check("its other people cannot sign in", "#overview" not in page.url)
    page = sign_in(context, "root")
    page.goto(BASE + "#tenants"); page.wait_for_selector("#tenants-body tr", timeout=5000); page.wait_for_timeout(500)
    row = page.locator("#tenants-body tr", has_text="7891234")
    check("Organisations shows Exclusão em <day>, who asked and the records' choice (mock-up 70)",
          "Exclusão em" in row.inner_text() and "pedida por ana" in row.inner_text()
          and "deixados com a instalação" in row.inner_text())
    shot(page, "70-organisations")
    row.get_by_role("button", name="Cancelar a exclusão").click(); page.wait_for_timeout(700)
    check("its Cancelar a exclusão opens the organisation and the account again",
          not deletion.tenant_closing(tenants.get(acme["id"])) and not deletion.closing(users.get("ana"))
          and "Acme Foods" in page.inner_text("#tenants-status"))
    context.close()

    # English, and Arabic from right to left
    for locale, title, rtl in (("en-GB", "Delete my account", False), ("ar", "حذف حسابي", True)):
        context = browser.new_context(locale=locale, viewport={"width": 1280, "height": 1300})
        page = sign_in(context, "nur")
        open_dialog(page)
        check(f"{locale}: the dialog in its language" + (", right to left" if rtl else ""),
              page.inner_text("#deletion-dialog-title") == title
              and (page.evaluate("document.documentElement.dir") == "rtl") == rtl)
        if rtl:
            shot(page, "67-dialog-ar")
        context.close()
    browser.close()

print()
print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
