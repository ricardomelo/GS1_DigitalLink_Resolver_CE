import logging
import os

from psycopg_pool import ConnectionPool

import db_budget

logger = logging.getLogger(__name__)

# The resolver's connection to PostgreSQL when DB_BACKEND is 'postgres' (Documentation/adr/0083-official-postgresql-backend.md).
# Documents are stored as JSON (not JSONB, which does not preserve the key order of objects) in a single table: the id
# column holds the document id (e.g. '01_09506000134369') and the doc column the whole linkset document. The resolver
# only reads it: the data entry API creates the table (data_entry_server/src/postgres_db_init.py), so the resolver's
# database user needs SELECT on it alone (ADR 0030). The pool opens without waiting: while the database is down the
# resolver starts and answers 503 (ADR 0051), and each statement is limited to the request's time budget (ADR 0052).
TABLE_NAME = 'gs1resolver'

_pool: ConnectionPool | None = None


def init_postgres() -> None:
    global _pool
    database_url = os.getenv('DATABASE_URL')
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    # Log the host only — do not log credentials
    database_host = database_url.split('@')[-1] if '@' in database_url else database_url
    logger.info("Connecting to PostgreSQL at %s", database_host)
    budget_ms = int(db_budget.seconds() * 1000)
    _pool = ConnectionPool(database_url,
                           min_size=1,
                           max_size=int(os.getenv('DB_POOL_MAX_SIZE', '10')),
                           kwargs={'autocommit': True, 'options': f'-c statement_timeout={budget_ms}',
                                   'connect_timeout': max(1, budget_ms // 1000)},
                           open=False)
    _pool.open(wait=False)
    logger.info("PostgreSQL connection pool opened (statement timeout %d ms)", budget_ms)


def get_pool() -> ConnectionPool:
    if _pool is None:
        raise RuntimeError("PostgreSQL connection pool is not initialised")
    return _pool
