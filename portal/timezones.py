"""
A time zone per organisation (Documentation/adr/0087-organisation-time-zone.md).

An organisation keeps "timeZone" (an IANA name) on its tenant document, with "timeZoneUpdated" and "timeZoneBy"; absent,
it uses the installation's, PORTAL_TIME_ZONE (requestlog.zone(), which the request log's days keep for everyone).

The zone of a request is the zone of the organisation whose records it reaches (flask's g.tenant: the person's
organisation, the organisation in support access, an API key's organisation), else the installation's: current().
linkdates reads and writes validity dates in it (the editor, the spreadsheets, the tenant API); of_tenant() gives an
organisation's zone where there is no request (the daily check of links about to end, a deletion's day).
"""
import zoneinfo
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requestlog
import store
from users import UserError


def known(name) -> bool:
    """Whether the name is an IANA time zone this installation knows."""
    return isinstance(name, str) and name in zoneinfo.available_timezones()


def name_of(tenant: dict | None) -> str | None:
    """The organisation's own zone's name, or None (the installation's)."""
    name = (tenant or {}).get("timeZone")
    return name if known(name) else None


def of_tenant(tenant: dict | None) -> ZoneInfo:
    """An organisation's zone; the installation's for the operator, or an organisation without its own."""
    name = name_of(tenant)
    return ZoneInfo(name) if name else requestlog.zone()


def of_id(tenant_id: str | None, tenant_list: list[dict] | None = None) -> ZoneInfo:
    """The zone of an organisation by id (None: the operator's codes, the installation's)."""
    if not tenant_id:
        return requestlog.zone()
    if tenant_list is not None:
        return of_tenant(next((t for t in tenant_list if t["id"] == tenant_id), None))
    import tenants
    return of_tenant(tenants.get(tenant_id))


def current() -> ZoneInfo:
    """The zone of this request: its organisation's (g.tenant, from g.tenants), else the installation's; outside a
    request, the installation's."""
    from flask import g, has_app_context
    if not has_app_context() or not getattr(g, "tenant", None):
        return requestlog.zone()
    return of_id(g.tenant, getattr(g, "tenants", None))


def offset(zone: ZoneInfo, now: datetime | None = None) -> str:
    """The zone's offset now, as UTC+HH:MM."""
    text = (now or datetime.now(timezone.utc)).astimezone(zone).strftime("%z")
    return f"UTC{text[:3]}:{text[3:]}"


def choices() -> list[list[str]]:
    """Every zone the installation knows with its offset now ([[name, "UTC+HH:MM"]]), by name."""
    now = datetime.now(timezone.utc)
    return [[name, offset(ZoneInfo(name), now)] for name in sorted(zoneinfo.available_timezones())
            if not name.startswith(("Etc/", "SystemV/")) and "/" in name or name == "UTC"]


def view(tenant: dict | None) -> dict:
    """What the Details tab shows: the organisation's zone (None: the installation's), the installation's, who set it
    and when."""
    doc = store.col("tenants").find_one({"_id": tenant["id"]}, {"timeZoneUpdated": 1, "timeZoneBy": 1}) if tenant else None
    installation = requestlog.zone()
    return {"zone": name_of(tenant), "installation": str(installation), "installationOffset": offset(installation),
            "updated": store.iso((doc or {}).get("timeZoneUpdated")), "by": (doc or {}).get("timeZoneBy")}


def save(tenant_id: str, name, by: str) -> tuple[str | None, str | None]:
    """Sets an organisation's zone (None or "": the installation's); (before, after). 422 timeZone.unknown."""
    name = str(name or "").strip() or None
    if name is not None and not known(name):
        raise UserError("timeZone.unknown", zone=name)
    doc = store.col("tenants").find_one({"_id": tenant_id}, {"timeZone": 1})
    if doc is None:
        raise UserError("tenants.unknown")
    before = doc.get("timeZone") or None
    if before != name:
        change = ({"$set": {"timeZone": name, "timeZoneUpdated": store.now(), "timeZoneBy": by}} if name else
                  {"$unset": {"timeZone": ""}, "$set": {"timeZoneUpdated": store.now(), "timeZoneBy": by}})
        store.col("tenants").update_one({"_id": tenant_id}, change)
    return before, name
