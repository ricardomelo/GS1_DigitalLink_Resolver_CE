"""
An organisation's details (Documentation/adr/0079-organisation-details.md): its legal name, the GLN of its legal entity
(AI 417), a national registration number, a postal address, an e-mail address, a telephone and a website, and whether
the item's page shows them ("published"). Every field is optional.

Kept in the organisation's document of the "tenants" collection (field TENANT_FIELD, with …Updated and …By) and, for the
keys no organisation holds, in the setting SETTING (the operator's). The resolver reads the published ones
(web_server/src/landing.py) to show them on the item's page.

Rules (ADR 0079 §2): texts cleaned of invisible characters, spaces collapsed, within their lengths; the GLN checked as
AI 417 by the portal's key rules and by the GS1 Barcode Syntax Engine when it is installed, and within one of the
organisation's prefixes unless "glnDeclared" (issued under another prefix); the country one of ISO 3166-1 alpha-2
(portal/static/iso3166.json); an e-mail address as users have; a telephone of +, digits and separators; a website an
https address without user name or password.
"""
import json
import os
import re
import unicodedata
from urllib.parse import urlsplit

import gs1
import store
import syntax
import users
from gs1 import ValidationError

SETTING = "organisation.details"
TENANT_FIELD = "details"
# (field, the most characters, the fewest, lines allowed)
TEXTS = {"legalName": (160, 2, 1), "registration": (40, 2, 1), "street": (200, 1, 3), "postalCode": (20, 1, 1),
         "locality": (80, 1, 1), "region": (80, 1, 1)}
FIELDS = ("legalName", "gln", "glnDeclared", "registration", "street", "postalCode", "locality", "region", "country",
          "email", "telephone", "website", "published")
WEBSITE_MAX = 300
_TELEPHONE = re.compile(r"^\+?[0-9 ().\-]{5,30}$")
_SPACES = re.compile(r"[ \t ]+")

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "iso3166.json"), encoding="utf-8") as fh:
    COUNTRIES = frozenset(json.load(fh))


class DetailsError(ValueError):
    """A field refused: the message code and its parameters (422)."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


def _text(field: str, value) -> str | None:
    """A text as kept: invisible characters removed, runs of spaces made one, each line trimmed; None when empty."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise DetailsError("details.textInvalid", field=field, max=TEXTS.get(field, (WEBSITE_MAX,))[0])
    most, fewest, lines = TEXTS.get(field, (WEBSITE_MAX, 1, 1))
    kept = []
    for line in gs1.without_invisible(value).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _SPACES.sub(" ", "".join(ch for ch in line
                                        if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn"))).strip()
        if line:
            kept.append(line)
    text = "\n".join(kept)
    if not text:
        return None
    if len(kept) > lines or len(text) > most or len(text) < fewest:
        raise DetailsError("details.textInvalid", field=field, max=most)
    return text


def _gln(value, declared: bool, prefixes: list[str], taken: list[str]) -> str | None:
    """The GLN of the legal entity (AI 417), or None; DetailsError details.glnInvalid (the portal's rules or the
    engine's message), details.glnOutside (not within the organisation's prefixes, not declared) or, for the operator
    (prefixes None), details.glnOther (within an organisation's prefixes, not declared)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise DetailsError("details.glnInvalid", detail="")
    try:
        gln = gs1.normalise_key("417", value)
    except ValidationError as exc:
        raise DetailsError("details.glnInvalid", detail=exc.code) from exc
    problem = syntax.ENGINE.check_ai("417", gln)
    if problem:
        raise DetailsError("details.glnInvalid", detail=problem)
    if not declared and not within(gln, prefixes, taken):
        if prefixes is None:
            raise DetailsError("details.glnOther", gln=gln)
        raise DetailsError("details.glnOutside", gln=gln, prefixes=", ".join(prefixes) or "—")
    return gln


def within(gln: str | None, prefixes: list[str] | None, taken: list[str] = ()) -> bool:
    """Whether a GLN lies within a scope's prefixes: an organisation's own; for the operator (prefixes None), those
    no organisation holds (taken: every organisation's)."""
    if not gln:
        return False
    if prefixes is None:
        return not any(gln.startswith(p) for p in taken)
    return any(gln.startswith(p) for p in prefixes)


def _email(value) -> str | None:
    if value is not None and not isinstance(value, str):
        raise DetailsError("details.emailInvalid")
    try:
        return users.clean_email(value)
    except users.UserError as exc:
        raise DetailsError("details.emailInvalid") from exc


def _telephone(value) -> str | None:
    if value is None:
        return None
    text = _SPACES.sub(" ", gs1.without_invisible(value)).strip() if isinstance(value, str) else None
    if text == "":
        return None
    if not text or len(text) > 30 or not _TELEPHONE.match(text) or sum(ch.isdigit() for ch in text) < 5:
        raise DetailsError("details.telephoneInvalid")
    return text


def _website(value) -> str | None:
    if value is None:
        return None
    text = gs1.without_invisible(value).strip() if isinstance(value, str) else None
    if text == "":
        return None
    try:
        parts = urlsplit(text or "")
        valid = (text and len(text) <= WEBSITE_MAX and parts.scheme.lower() == "https" and parts.hostname
                 and "." in parts.hostname and not parts.username and not parts.password
                 and not any(ch.isspace() or unicodedata.category(ch)[0] == "C" for ch in text))
    except ValueError:
        valid = False
    if not valid:
        raise DetailsError("details.websiteInvalid")
    return text


def clean(data, prefixes: list[str] | None, taken: list[str] = ()) -> dict:
    """The details as kept: only the known fields, the empty ones left out; DetailsError for the first one refused.
    prefixes: the organisation's (None for the operator, with taken: every organisation's)."""
    if not isinstance(data, dict):
        raise DetailsError("details.invalid")
    declared = data.get("glnDeclared") is True
    kept = {field: _text(field, data.get(field)) for field in TEXTS}
    kept["gln"] = _gln(data.get("gln"), declared, prefixes, taken)
    kept["glnDeclared"] = declared and bool(kept["gln"])
    country = data.get("country")
    if country not in (None, ""):
        if not isinstance(country, str) or country.strip().upper() not in COUNTRIES:
            raise DetailsError("details.countryInvalid")
        kept["country"] = country.strip().upper()
    kept["email"] = _email(data.get("email"))
    kept["telephone"] = _telephone(data.get("telephone"))
    kept["website"] = _website(data.get("website"))
    kept["published"] = data.get("published") is True
    return {field: kept[field] for field in FIELDS if kept.get(field) not in (None, False, "")}


def _stored(tenant_id: str | None) -> tuple[dict, object, str | None]:
    if tenant_id is None:
        value = store.get_setting(SETTING) or {}
        return dict(value.get("details") or {}), value.get("updated"), value.get("updatedBy")
    doc = store.col("tenants").find_one({"_id": tenant_id}) or {}
    return dict(doc.get(TENANT_FIELD) or {}), doc.get(TENANT_FIELD + "Updated"), doc.get(TENANT_FIELD + "By")


def view(tenant_id: str | None, prefixes: list[str] | None, taken: list[str] = ()) -> dict:
    """{"details": {...}, "updated", "updatedBy", "prefixes", "glnWithin"} of a scope (None: the operator's keys, with
    prefixes None); glnWithin says whether a GLN kept lies within the scope's prefixes now (a prefix moved, §3.7)."""
    kept, updated, by = _stored(tenant_id)
    return {"details": kept, "updated": store.iso(updated) if updated else None, "updatedBy": by,
            "prefixes": list(prefixes or []), "glnWithin": within(kept.get("gln"), prefixes, taken)}


def save(tenant_id: str | None, data, prefixes: list[str] | None, user: str,
         taken: list[str] = ()) -> tuple[dict, list[str]]:
    """Keeps a scope's details; (the view now, the names of the fields changed, the switch included)."""
    before, _, _ = _stored(tenant_id)
    after = clean(data, prefixes, taken)
    changed = [field for field in FIELDS if before.get(field) != after.get(field)]
    if changed:
        now = store.now()
        if tenant_id is None:
            store.set_setting(SETTING, {"details": after, "updated": store.iso(now), "updatedBy": user})
        else:
            store.col("tenants").update_one({"_id": tenant_id}, {"$set": {TENANT_FIELD: after,
                                                                          TENANT_FIELD + "Updated": now,
                                                                          TENANT_FIELD + "By": user}})
    return view(tenant_id, prefixes, taken), changed
