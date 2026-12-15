#!/usr/bin/env python3
"""
The pictures of the README's "Features at a glance" that show a screen of the portal in English
(Documentation/images/highlights/): the recall dialog, the answer map and the tab Export everything. Drives the real
portal in Chromium against mongomock and the in-memory stand-in for the data entry API, as the browser tests do; the
other pictures of that folder were cut from the browser tests' own screenshots (SCREENSHOTS=<folder>).

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/docs/highlights.py
"""
import io
import os
import sys
import tempfile
import threading

from PIL import Image
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
PORTAL = os.path.join(REPO, "portal")
OUT = os.path.join(REPO, "Documentation", "images", "highlights")
PORT, DATA_ENTRY_PORT = 8497, 3497
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"highlights_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0",
                  PORTAL_TIME_ZONE="Europe/London", PORTAL_DB_URI="mongomock://", PORTAL_WORKER="embedded")
sys.path[:0] = [os.path.join(HERE, "..", "portal"), PORTAL]

import mock_data_entry  # noqa: E402
import users  # noqa: E402
import tenants  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401

users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Acme Pharma", ["7894682"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
G = "07894682000136"


def L(kind, path, lang="en"):
    return {"linktype": kind, "href": f"https://pharma.example/{path}", "title": kind.split(":")[1], "type": "text/html",
            "hreflang": [lang]}


mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Amoxicillin 500 mg", "defaultLinktype": "gs1:pip",
                        "links": [L("gs1:pip", "amoxicillin"), L("gs1:pip", "amoxicilina", "pt"),
                                  L("gs1:epil", "leaflet.pdf"), L("gs1:recallStatus", "recall")]})
mock_data_entry.upsert({"anchor": f"/01/{G}", "itemDescription": "Batch L1", "defaultLinktype": "gs1:pip",
                        "qualifiers": [{"10": "L1"}], "links": [L("gs1:pip", "batch-l1"), L("gs1:epil", "leaflet-l1.pdf")]})


def save(png: bytes, name: str, width: int = 900) -> None:
    """A picture as the README shows it: at most 900 pixels wide, 128 colours, optimised."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
    image = image.quantize(colors=128, method=Image.MEDIANCUT, dither=Image.Dither.NONE)
    image.save(os.path.join(OUT, name), optimize=True)
    print("wrote", os.path.join("Documentation", "images", "highlights", name), image.size)


def open_record(page, lot=""):
    page.goto(BASE); page.wait_for_timeout(500)
    page.fill("#key-value", G); page.wait_for_timeout(200)
    if lot:
        page.fill("#q-10", lot); page.wait_for_timeout(200)
    page.click("#open"); page.wait_for_timeout(1200)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 1800}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", "ana"); page.fill("#password", "ana-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(500)

    open_record(page)
    page.click("#recall-start"); page.wait_for_timeout(300)
    page.check("#recall-batch"); page.fill("#recall-lot", "L7"); page.wait_for_timeout(200)
    page.fill("#recall-url", "https://pharma.example/recall/L7")
    page.fill("#recall-reason", "Quality deviation")
    page.wait_for_timeout(300)
    save(page.locator("#recall-dialog").screenshot(), "recall.png", width=576)
    page.keyboard.press("Escape"); page.wait_for_timeout(300)

    open_record(page, lot="L1")
    page.click("#answer-map-toggle"); page.wait_for_timeout(1500)
    save(page.locator("#answer-map").screenshot(), "answer-map.png")

    page.goto(BASE + "#organisation"); page.wait_for_timeout(1000)
    page.click("#org-tab-export"); page.wait_for_timeout(800)
    page.click("#data-export-start")
    page.wait_for_selector("a.data-export-download", timeout=20000)
    page.wait_for_timeout(300)
    save(page.locator("#org-panel").screenshot(), "export.png")
    browser.close()
