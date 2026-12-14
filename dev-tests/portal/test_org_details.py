#!/usr/bin/env python3
"""
An organisation's details (Documentation/adr/0079-organisation-details.md): its legal name, the GLN of its legal entity
(AI 417), a national registration number, a postal address, an e-mail address, a telephone and a website, and the switch
that shows them on the item's page. The fields cleaned and checked (the GLN by the portal's key rules, by the GS1 Barcode
Syntax Engine and against the organisation's prefixes, or declared; the country one of ISO 3166-1 alpha-2), who may set
them (the organisation's administrators, the server administrators, the operator's; nobody in support access, no
editor, no other organisation), the journal with the names of the fields changed and never their values, a GLN that a
prefix moved leaves outside.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_org_details.py
"""
import os
import sys
import tempfile
import threading

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
DATA_ENTRY_PORT = 3461
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=tempfile.mkdtemp(), PORTAL_DB_NAME=f"devtest_org_details_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8461", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import details  # noqa: E402
import syntax  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8461"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


def signed_in(name):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    return client


def journal(**match):
    return list(store.col("journal").find({"action": "organisation-details", **match}, sort=[("at", 1), ("_id", 1)]))


def gln(body):
    """A GLN with its check digit (13 digits)."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


acme = tenants.create("Acme Pharma", ["7894900", "7898765"], "root")
beta = tenants.create("Beta Health", ["7891000"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
ana, eva, bob, root = (signed_in(n) for n in ("ana", "eva", "bob", "root"))
ACME_GLN, BETA_GLN, FREE_GLN = gln("789490000001"), gln("789100010010"), gln("506000000000")

FULL = {"legalName": "  Acme  Pharma​ Indústria Ltda. ", "gln": f" {ACME_GLN[:4]} {ACME_GLN[4:]} ",
        "registration": "12.345.678/0001-90", "street": "Av. das Nações Unidas, 12901\r\n\r\n  Torre Norte,  15º andar ",
        "postalCode": "04578-910", "locality": "São Paulo", "region": "SP", "country": "br",
        "email": " SAC@Acme.Example ", "telephone": "+55 (11) 4000-1234", "website": "https://www.acme.example/contato",
        "published": True, "glnDeclared": False, "ignored": "a field the portal does not know"}


def put(client, body, tenant=None):
    return client.put("/portal/api/organisation/details", json={"tenant": tenant or acme["id"], "details": body},
                      headers=ORIGIN)


def refused(body, want_code, tenant=None, client=None):
    r = put(client or ana, body, tenant)
    return r.status_code == 422 and code(r) == want_code, (r.status_code, r.get_json())


# ===================================================================================================== the page
page = ana.get("/portal/api/organisation").get_json()
x = page.get("details") or {}
check("the organisation's page: no details at first, editable by its administrator, with its prefixes",
      x.get("details") == {} and x.get("editable") is True and x.get("updated") is None
      and x.get("prefixes") == ["7894900", "7898765"] and x.get("glnWithin") is False, x)
check("…the countries offered: the 249 codes of ISO 3166-1 alpha-2, sorted",
      len(x.get("countries") or []) == 249 and x["countries"] == sorted(x["countries"]) and "BR" in x["countries"]
      and "XK" not in x["countries"])

# ===================================================================================================== saved
r = put(ana, FULL)
kept = store.col("tenants").find_one({"_id": acme["id"]})
check("saved by the organisation's administrator: 200 details.saved, kept in the organisation's document",
      r.status_code == 200 and code(r) == "details.saved" and kept.get("detailsBy") == "ana"
      and kept.get("detailsUpdated") is not None, r.get_json())
check("…cleaned: spaces collapsed, invisible characters removed, the GLN's spaces, the country in capitals, the e-mail "
      "address in lower case, the empty lines of the street dropped, unknown fields left out",
      kept.get("details") == {"legalName": "Acme Pharma Indústria Ltda.", "gln": ACME_GLN,
                              "registration": "12.345.678/0001-90",
                              "street": "Av. das Nações Unidas, 12901\nTorre Norte, 15º andar", "postalCode": "04578-910",
                              "locality": "São Paulo", "region": "SP", "country": "BR", "email": "sac@acme.example",
                              "telephone": "+55 (11) 4000-1234", "website": "https://www.acme.example/contato",
                              "published": True}, kept.get("details"))
answer = r.get_json()["details"]
check("…the answer gives the details, who and when, and that the GLN lies within the prefixes",
      answer["details"] == kept["details"] and answer["updatedBy"] == "ana" and answer["glnWithin"] is True
      and answer["editable"] is True)
events = journal(tenant=acme["id"])
check("…journalled once, with the names of the fields changed and the switch, never their values",
      len(events) == 1 and events[0]["detail"] == "fields=legalName,gln,registration,street,postalCode,locality,region,"
      "country,email,telephone,website published=true" and events[0]["user"] == "ana"
      and "Acme" not in events[0]["detail"] and "sac@" not in str(events[0]), events)
r = put(ana, FULL)
check("saved again unchanged: details.unchanged, nothing journalled", code(r) == "details.unchanged"
      and len(journal(tenant=acme["id"])) == 1)
r = put(ana, {**FULL, "published": False})
check("the switch alone: journalled as published=false", code(r) == "details.saved"
      and journal(tenant=acme["id"])[-1]["detail"] == "published=false"
      and "published" not in store.col("tenants").find_one({"_id": acme["id"]})["details"])
r = put(ana, {**FULL, "telephone": "", "website": None, "region": "   "})
check("an empty field is removed", r.status_code == 200 and not {"telephone", "website", "region"} & set(
    store.col("tenants").find_one({"_id": acme["id"]})["details"])
      and journal(tenant=acme["id"])[-1]["detail"] == "fields=region,telephone,website published=true")
check("the page gives them back", ana.get("/portal/api/organisation").get_json()["details"]["details"]["legalName"]
      == "Acme Pharma Indústria Ltda.")

# ===================================================================================================== refused
ok, d = refused({"legalName": "x" * 161}, "details.textInvalid")
check("a legal name of more than 160 characters: details.textInvalid, with the field and its maximum",
      ok and d[1]["params"] == {"field": "legalName", "max": 160}, d)
check("…of one character", refused({"legalName": "x"}, "details.textInvalid")[0])
check("…on two lines", refused({"legalName": "Acme\nPharma"}, "details.textInvalid")[0])
check("…not text (a number, a list, an object)", all(refused({"legalName": v}, "details.textInvalid")[0]
                                                      for v in (5, ["Acme"], {"$ne": None})))
check("a street of four lines refused, of three kept", refused({"street": "a\nb\nc\nd"}, "details.textInvalid")[0]
      and put(ana, {"street": "a\nb\nc"}).status_code == 200)
check("a registration number of 41 characters, a postal code of 21, a city of 81 refused",
      all(refused({f: "9" * n}, "details.textInvalid")[0]
          for f, n in (("registration", 41), ("postalCode", 21), ("locality", 81))))
check("a control character is removed, not kept", put(ana, {"legalName": "Acme\x07 Ltd"}).status_code == 200
      and store.col("tenants").find_one({"_id": acme["id"]})["details"]["legalName"] == "Acme Ltd")
ok, d = refused({"gln": ACME_GLN[:-1] + str((int(ACME_GLN[-1]) + 1) % 10)}, "details.glnInvalid")
check("a GLN with a wrong check digit: details.glnInvalid (the portal's rule)", ok and d[1]["params"]["detail"], d)
check("…of 12 or 14 digits, or with letters", all(refused({"gln": v}, "details.glnInvalid")[0]
                                                   for v in (ACME_GLN[:12], ACME_GLN + "0", "78949000000AB", 7894900000016)))
ok, d = refused({"gln": BETA_GLN}, "details.glnOutside")
check("a GLN outside the organisation's prefixes: details.glnOutside, with the GLN and the prefixes",
      ok and d[1]["params"] == {"gln": BETA_GLN, "prefixes": "7894900, 7898765"}, d)
r = put(ana, {"gln": BETA_GLN, "glnDeclared": True, "legalName": "Acme Ltd"})
x = r.get_json().get("details") or {}
check("…declared as issued under another prefix: kept, the declaration with it, outside the prefixes",
      r.status_code == 200 and x["details"].get("gln") == BETA_GLN and x["details"].get("glnDeclared") is True
      and x["glnWithin"] is False, r.get_json())
r = put(ana, {"glnDeclared": True, "legalName": "Acme Ltd"})
check("…a declaration without a GLN is not kept", "glnDeclared" not in r.get_json()["details"]["details"])
check("…\"yes\" is not true: only true declares", refused({"gln": BETA_GLN, "glnDeclared": "yes"}, "details.glnOutside")[0])
saved_engine = syntax.ENGINE.check_ai
syntax.ENGINE.check_ai = lambda ai, value: "AI (417): something only the engine sees" if ai == "417" else None
ok, d = refused({"gln": ACME_GLN}, "details.glnInvalid")
syntax.ENGINE.check_ai = saved_engine
check("the GS1 Barcode Syntax Engine is asked too: its message in the refusal",
      ok and d[1]["params"]["detail"] == "AI (417): something only the engine sees", d)
check("…the engine of this installation judges AI 417 (it is loaded, and refuses a wrong check digit itself)",
      syntax.ENGINE.available and syntax.ENGINE.check_ai("417", ACME_GLN) is None
      and "check digit" in (syntax.ENGINE.check_ai("417", ACME_GLN[:-1] + str((int(ACME_GLN[-1]) + 1) % 10)) or ""),
      syntax.ENGINE.reason)
check("a country outside ISO 3166-1 alpha-2: details.countryInvalid (a made-up code, a name, Kosovo's user code, "
      "a number)", all(refused({"country": v}, "details.countryInvalid")[0] for v in ("XX", "Brazil", "XK", 76, "BRA")))
check("an e-mail address that is not one: details.emailInvalid", all(refused({"email": v}, "details.emailInvalid")[0]
                                                                      for v in ("sac", "sac@", "a b@c.example", ["x"])))
check("a telephone that is not one: details.telephoneInvalid (too few digits, letters, + inside, too long, not text)",
      all(refused({"telephone": v}, "details.telephoneInvalid")[0]
          for v in ("1234", "1-2-3-4", "(((12)))", "+55 11 CALL-NOW", "55+11 40001234", "+" + "1" * 30, 5511400012345)))
r = put(ana, {"legalName": "Acme Ltda.", "published": "yes"})
check("…published only when true (\"yes\" is not)", r.status_code == 200
      and "published" not in store.col("tenants").find_one({"_id": acme["id"]})["details"])
check("…a telephone with separators is kept", put(ana, {"telephone": "(011) 4000.1234-5"}).status_code == 200)
check("a website that is not an https address with a host: details.websiteInvalid",
      all(refused({"website": v}, "details.websiteInvalid")[0] for v in (
          "http://www.acme.example", "www.acme.example", "https://user:pw@acme.example", "https://localhost",
          "javascript:alert(1)", "https://acme.example/" + "a" * 300, "https://acme .example", 5)))
check("details that are not an object: details.invalid", all(refused(v, "details.invalid")[0]
                                                             for v in ("Acme", ["Acme"], 5)))
check("a save replaces the details as a whole (the form sends every field); a refusal changes nothing", store.col("tenants").find_one({"_id": acme["id"]})["details"].get("telephone")
      == "(011) 4000.1234-5")

# ===================================================================================================== who
r = put(eva, {"legalName": "Eva Ltd"})
check("an editor cannot set them (403)", r.status_code == 403
      and store.col("tenants").find_one({"_id": acme["id"]})["details"].get("legalName") != "Eva Ltd")
r = put(bob, {"legalName": "Bob Ltd"})
check("another organisation's administrator: as if it did not exist (404 tenants.unknown)",
      r.status_code == 404 and code(r) == "tenants.unknown")
r = put(bob, {"legalName": "Bob Ltd"}, tenant="operator")
check("…nor the operator's", r.status_code == 404)
r = put(bob, {"legalName": "Beta Health S.A.", "gln": BETA_GLN}, tenant=beta["id"])
check("…its own organisation's: saved, the GLN within its prefix", r.status_code == 200
      and r.get_json()["details"]["glnWithin"] is True)
r = put(root, {"legalName": "Acme Pharma (by root)"}, tenant=acme["id"])
check("a server administrator sets any organisation's", r.status_code == 200
      and store.col("tenants").find_one({"_id": acme["id"]})["detailsBy"] == "root")
r = put(root, {"legalName": "x"}, tenant="t-nobody")
check("…an organisation that does not exist: 404", r.status_code == 404 and code(r) == "tenants.unknown")
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 77 check"}, headers=ORIGIN)
r = put(root, {"legalName": "In support"}, tenant=acme["id"])
check("…read only in support access (403 details.readOnly), and the page says so",
      r.status_code == 403 and code(r) == "details.readOnly"
      and root.get("/portal/api/organisation").get_json()["details"]["editable"] is False)
root.delete("/portal/api/support", headers=ORIGIN)
check("an API key cannot reach the route (the tenant API is for records)",
      portal.app.test_client().put("/portal/api/organisation/details", json={"tenant": acme["id"], "details": {}},
                                   headers={**ORIGIN, "Authorization": "Bearer gs1p_x"}).status_code in (401, 403))

# ===================================================================================================== the operator
r = put(root, {"legalName": "The Operator S.A.", "gln": FREE_GLN, "published": True}, tenant="operator")
x = (r.get_json() or {}).get("details") or {}
check("the operator's: set by a server administrator, a GLN within no organisation's prefixes, kept in a setting",
      r.status_code == 200 and x.get("glnWithin") is True and x.get("prefixes") == []
      and store.get_setting(details.SETTING)["details"]["gln"] == FREE_GLN
      and store.get_setting(details.SETTING)["updatedBy"] == "root", r.get_json())
check("…journalled without an organisation", journal(tenant=None)[-1]["detail"] == "fields=legalName,gln published=true")
ok, d = refused({"gln": ACME_GLN}, "details.glnOther", tenant="operator", client=root)
check("…a GLN within an organisation's prefixes: details.glnOther", ok and d[1]["params"] == {"gln": ACME_GLN}, d)
check("…unless declared", put(root, {"gln": ACME_GLN, "glnDeclared": True}, tenant="operator").status_code == 200)
check("…the operator's page gives them", root.get("/portal/api/organisation?id=operator").get_json()["details"]
      ["details"]["gln"] == ACME_GLN)

# ===================================================================================================== a prefix moved
put(ana, {"legalName": "Acme Ltd", "gln": gln("789876500001")})
tenants.update(acme["id"], prefixes=["7894900"])
x = ana.get("/portal/api/organisation").get_json()["details"]
check("a prefix taken away: the GLN kept, said to lie outside the organisation's prefixes now",
      x["details"]["gln"] == gln("789876500001") and x["glnWithin"] is False and x["prefixes"] == ["7894900"])
ok, _ = refused({"legalName": "Acme Ltd", "gln": gln("789876500001")}, "details.glnOutside")
check("…the next save refuses it unless declared", ok)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
