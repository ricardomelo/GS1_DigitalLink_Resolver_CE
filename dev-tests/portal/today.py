"""
A moment of today, for the development tests that write request-log events "a few minutes ago" and then read today's
counts (the overview, the item page's numbers, the Requests screen). The portal counts today from the events and the
earlier days from the aggregates; a program that makes no aggregates and runs in the first minutes after midnight in
PORTAL_TIME_ZONE (UTC by default) would write yesterday's events and find none today (seen on the CI at 00:02 UTC).

    import today
    NOW = today.moment(minutes=3)      # three minutes ago, but never before today's start

Import it after the portal's folder is on sys.path (it reads the installation's time zone through requestlog).
"""
from datetime import datetime, timedelta, timezone

import requestlog


def moment(minutes: float) -> datetime:
    """Now minus `minutes` (naive UTC, as the request log stores times), or, when that falls before today's start in
    the installation's time zone, halfway between that start and now: always today, never in the future."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = requestlog.day_bounds(requestlog.today())[0]
    return max(now - timedelta(minutes=minutes), start + (now - start) / 2)
