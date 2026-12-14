"""
Validity dates on links in the editor, in a real browser (Playwright/Chromium;
Documentation/adr/0077-link-validity-dates.md, second delivery): each target's dates shown in the installation's time
zone (an end at midnight as the day before, whose end it is), opened when the link has them and named in a summary
when not; the chips Scheduled, Ends … and Ended, an ended target dimmed and left out of the link check; dates typed and
saved, read back; the refusals of overlapping versions and of a key's own record left without a current default link,
with the instant in the time zone; the warning of a target already ended; Portuguese.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_link_dates_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
PORT, DATA_ENTRY_PORT = 8278, 3278
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_link_dates_e2e_{os.getpid()}",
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
import linkcheck  # noqa: E402

linkcheck.check_url = lambda url: {"url": url, "ok": True, "problem": None, "status": 200, "finalUrl": url, "params": {}}
users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Acme Pharma", ["7891234"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
ORIGIN = {"Origin": f"http://127.0.0.1:{PORT}"}
G = "07891234000170"
ZONE = ZoneInfo("America/Sao_Paulo")
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def sign_in(page, user, password):
    page.goto(BASE + "login")
    page.fill("#username", user); page.fill("#password", password); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(500)


def link(kind, path, lang="en", **dates):
    return {"linkType": kind, "url": f"https://farma.example/{path}", "title": "", "hreflang": [lang], **dates}


def open_record(page):
    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", G); page.wait_for_timeout(200)
    page.click("#open"); page.wait_for_timeout(1200)


def rows(page):
    return page.locator("#links .link-row")


def visible(locator):
    return locator.count() > 0 and locator.first.is_visible()


in5 = (datetime.now(ZONE) + timedelta(days=5)).strftime("%Y-%m-%d")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 1000}).new_page()
    sign_in(page, "ana", "ana-password-long")
    r = page.request.post(BASE + "api/record", headers=ORIGIN, data={
        "key": "01", "value": G, "description": "Amoxicillin", "links": [
            link("gs1:pip", "product"), link("gs1:epil", "leaflet-v3", validUntil="2027-03-31"),
            link("gs1:promotion", "christmas-2025", validFrom="2025-12-01", validUntil="2025-12-25"),
            link("gs1:recipeInfo", "recipes", validFrom="2099-01-01T08:30")]})
    check("(a record with dated targets saved through the portal)", r.status in (200, 201), r.text())

    # ------------------------------------------------------------ the dates shown
    open_record(page)
    first, leaflet, ended, scheduled = (rows(page).nth(i) for i in range(4))
    check("a target without dates: the box closed, the summary says it always answers",
          not first.locator(".dates-box").is_visible()
          and first.locator(".dates-summary").inner_text() == "(no dates: always answers)",
          first.locator(".dates-summary").inner_text())
    check("a target with an end: the box open, the end shown as its last day in the time zone, no time",
          leaflet.locator(".dates-box").is_visible() and leaflet.locator(".valid-until-date").input_value() == "2027-03-31"
          and leaflet.locator(".valid-until-time").input_value() == "" and leaflet.locator(".valid-from-date").input_value() == "",
          (leaflet.locator(".valid-until-date").input_value(), leaflet.locator(".valid-until-time").input_value()))
    check("…the time zone named under the dates", "America/Sao_Paulo" in leaflet.locator(".dates-zone").inner_text(),
          leaflet.locator(".dates-zone").inner_text())
    check("…its summary names the end, at 24:00 of that day (the next midnight)",
          "until 01/04/2027" in leaflet.locator(".dates-summary").inner_text(), leaflet.locator(".dates-summary").inner_text())
    check("…an end months away: no chip", not leaflet.locator(".row-state").is_visible())
    check("a target that has ended: the chip Ended, the row dimmed",
          ended.locator(".row-state").inner_text() == "Ended" and "is-ended" in (ended.get_attribute("class") or ""),
          ended.locator(".row-state").inner_text())
    check("a target that has not started: the chip Scheduled, the start with its time",
          scheduled.locator(".row-state").inner_text() == "Scheduled"
          and scheduled.locator(".valid-from-date").input_value() == "2099-01-01"
          and scheduled.locator(".valid-from-time").input_value() == "08:30")
    shot(page, "editor-dates")

    # ------------------------------------------------------------ typing dates
    first.locator(".dates-toggle").click(); page.wait_for_timeout(200)
    check("the dates button opens the box", first.locator(".dates-box").is_visible()
          and first.locator(".dates-toggle").get_attribute("aria-expanded") == "true")
    first.locator(".valid-until-date").fill(in5); page.wait_for_timeout(300)
    chip = first.locator(".row-state")
    check("an end within 14 days typed: the chip Ends … appears at once", chip.is_visible()
          and chip.inner_text().startswith("Ends ") and "state-ending" in (chip.get_attribute("class") or ""),
          chip.inner_text())
    first.locator(".valid-until-date").fill(""); page.wait_for_timeout(300)
    check("…cleared: the chip goes", not chip.is_visible())
    page.wait_for_timeout(700)
    box = page.inner_text("#dup-warnings") if page.is_visible("#dup-warnings") else ""
    check("the warning of a target already ended, with its end in the time zone",
          "Target already ended" in box and "Target 3 ended on 26/12/2025" in box, box)

    # ------------------------------------------------------------ the link check
    page.click("#check-links"); page.wait_for_timeout(1500)
    check("the link check leaves out the ended target, checks the others",
          not ended.locator(".row-check").is_visible() and first.locator(".row-check").is_visible())

    # ------------------------------------------------------------ an overlapping version refused
    page.click("#add"); page.wait_for_timeout(200)
    new = rows(page).last
    new.locator(".link-type").select_option("gs1:epil")
    new.locator(".url").fill("https://farma.example/leaflet-v4")
    new.locator(".dates-toggle").click()
    new.locator(".valid-from-date").fill("2027-03-15"); page.wait_for_timeout(200)
    page.click("#save"); page.wait_for_timeout(1200)
    status = page.inner_text("#status") if page.is_visible("#status") else ""
    check("a next version that starts before the current one ends: refused, both targets named",
          "Targets 2 and 5" in status and "overlap" in status, status)
    new.locator(".valid-from-date").fill("2027-04-01"); page.wait_for_timeout(200)
    page.click("#save"); page.wait_for_timeout(1500)
    status = page.inner_text("#status") if page.is_visible("#status") else ""
    check("…starting on 1 April: saved", "saved" in status.lower() or "updated" in status.lower(), status)
    open_record(page)
    v4 = next((rows(page).nth(i) for i in range(rows(page).count())
               if rows(page).nth(i).locator(".url").input_value().endswith("leaflet-v4")), None)
    check("…opened again: the new version's start read back, the chip Scheduled",
          v4 is not None and v4.locator(".valid-from-date").input_value() == "2027-04-01"
          and v4.locator(".row-state").inner_text() == "Scheduled")
    shot(page, "editor-next-version")

    # ------------------------------------------------------------ the key's own record without a default ahead
    first = rows(page).first
    first.locator(".dates-toggle").click()
    first.locator(".valid-until-date").fill("2027-06-30"); page.wait_for_timeout(200)
    page.click("#save"); page.wait_for_timeout(1200)
    status = page.inner_text("#status") if page.is_visible("#status") else ""
    check("the code's own record with its default target ending: refused, the first instant uncovered in the time zone",
          "must always answer a plain scan" in status and "01/07/2027" in status, status)
    shot(page, "editor-default-gap")

    # ------------------------------------------------------------ the warnings (ADR 0077 section 7)
    r = page.request.post(BASE + "api/record", headers=ORIGIN, data={
        "key": "01", "value": "07891234000187", "description": "Sunscreen", "links": [
            link("gs1:pip", "sunscreen"), link("gs1:promotion", "summer", validUntil=in5)]})
    page.goto(BASE + "#records"); page.wait_for_timeout(1500)
    options = page.eval_on_selector_all("#records-state option", "os => os.map(o => [o.value, o.textContent])")
    check("the records list: the filters Links ending within 14 days, With ended links, With scheduled links",
          any(v == "ending" and "Links ending within 14 days" in t and t.endswith(" 1") for v, t in options)
          and any(v == "ended" for v, _ in options) and any(v == "scheduled" for v, _ in options), options)
    page.select_option("#records-state", "ending"); page.wait_for_timeout(500)
    shown = page.locator("#records-view table.records-table tbody tr")
    check("…links ending within 14 days: the record, marked Ends … in its links' cell",
          shown.count() == 1 and "Sunscreen" in shown.first.inner_text()
          and shown.first.locator(".records-ending").inner_text().startswith("Ends "), shown.count())
    shot(page, "records-ending")
    page.goto(BASE + "#overview"); page.wait_for_timeout(2000)
    tiles = page.inner_text("#overview-records-tiles")
    check("the overview: links ending within 14 days, ended in the last 14 days, requests outside the dates",
          "Links ending within 14 days" in tiles and "Links ended in the last 14 days" in tiles
          and "Requests for links outside their dates" in tiles, tiles)
    import requestlog  # noqa: E402
    from datetime import timezone as _tz
    moment = datetime.now(_tz.utc).replace(tzinfo=None)
    requestlog.events().insert_one({"t": moment - timedelta(minutes=2), "m": "GET", "f": "uri", "s": 404, "o": "noLink",
                                    "dev": "mobile", "ai": "01", "v": G, "cp": G[1:], "lt": "promotion", "dt": "ended",
                                    "expiresAt": moment + timedelta(days=90)})
    page.goto(BASE + "#requests"); page.wait_for_timeout(1500)
    page.select_option("#requests-outcome", "dates"); page.click("#requests-filters button[type=submit]")
    page.wait_for_timeout(1000)
    body = page.inner_text("#requests-body")
    check("the Requests screen: the filter Link outside its dates, the mark outside its dates: ended",
          "outside its dates: ended" in body and G[1:] in body.replace("/01/0", "/01/"), body[:300])
    shot(page, "requests-dates")
    page.goto(BASE + "#alerts"); page.wait_for_timeout(1200)
    kinds = page.eval_on_selector_all("#alerts-kind option", "os => os.map(o => o.value)") \
        if page.locator("#alerts-kind").count() else []
    check("the Alerts screen offers the kind Links ending soon", "linkdates" in kinds, kinds)

    # ------------------------------------------------------------ Portuguese
    pt = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000}).new_page()
    sign_in(pt, "ana", "ana-password-long")
    open_record(pt)
    texts = [rows(pt).nth(i).locator(".row-state").inner_text() for i in range(rows(pt).count())
             if rows(pt).nth(i).locator(".row-state").is_visible()]
    check("in Portuguese: Encerrado and Programado, the dates button and the time zone note",
          "Encerrado" in texts and "Programado" in texts
          and rows(pt).first.locator(".dates-toggle").inner_text() == "Datas de validade…"
          and "Horário de America/Sao_Paulo" in rows(pt).nth(1).locator(".dates-zone").inner_text(), texts)
    browser.close()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
