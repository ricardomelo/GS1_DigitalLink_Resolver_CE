import logging
from typing import Any

import psycopg
import psycopg_pool

import db_budget
from postgres_db_init import get_pool   # the table: gs1resolver (postgres_db_init.TABLE_NAME)
from web_db_ids import reformat_id_for_db

logger = logging.getLogger(__name__)


# Read a document from the 'gs1resolver' table (the PostgreSQL back end, Documentation/adr/0083-official-postgresql-backend.md):
# a connection is waited for within the request's time budget (ADR 0052), each statement is limited to it
# (statement_timeout, postgres_db_init), and a failure answers a fixed text, the exception going to the log (finding
# U-006): web_logic then answers 503 with Retry-After (ADR 0051).
def read_document(anchor: str) -> dict[str, Any]:
    try:
        anchor = reformat_id_for_db(anchor)
        with get_pool().connection(timeout=db_budget.seconds()) as conn:
            row = conn.execute("SELECT doc FROM gs1resolver WHERE id = %s", (anchor,)).fetchone()
        if row is None:
            return {"response_status": 404, "error": f"No document found for anchor: {anchor}"}
        return {"response_status": 200, "data": row[0]}
    except (psycopg.Error, psycopg_pool.PoolTimeout):
        logger.error("Database error reading %s", anchor, exc_info=True)
        return {"response_status": 500, "error": "Database error: see the resolver's log"}
