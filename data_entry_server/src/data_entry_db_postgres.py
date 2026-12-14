import json
import logging
from typing import Any

import psycopg
from psycopg.types.json import Json

from data_entry_db_ids import reformat_id_for_db, reformat_id_for_external_use
from postgres_db_init import get_pool   # the table: gs1resolver (postgres_db_init.TABLE_NAME)

logger = logging.getLogger(__name__)

# The PostgreSQL back end of the records (Documentation/adr/0083-official-postgresql-backend.md): the same functions,
# response dictionaries and status codes as data_entry_db_mongo.py. Each document is one row (id, doc JSON; JSON, not
# JSONB, keeps the order of its members). Error answers carry fixed texts, the exception goes to the log (finding U-006,
# Documentation/adr/0050-error-answers.md); the official module answered the exception's text.
DATABASE_ERROR = "Database error: see the data entry service's log"
INTERNAL_ERROR = "Internal server error: see the data entry service's log"
INVALID_DATA = "Invalid document data"


# Create a new document in the 'gs1resolver' table
def create_document(data: dict[str, Any]) -> dict[str, Any]:
    if '_id' not in data:
        return {"response_status": 400, "error": "Missing '_id' in data"}
    try:
        with get_pool().connection() as conn:
            result = conn.execute("INSERT INTO gs1resolver (id, doc) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
                                  (data['_id'], Json(data)))
            if result.rowcount == 0:                    # a document with this id exists
                return {"response_status": 409, "error": f"Document with id {data['_id']} already exists"}
        return {"response_status": 201, "data": f"Document with id {data['_id']} created successfully"}
    except psycopg.errors.DataError:
        logger.warning("create_document: invalid data", exc_info=True)
        return {"response_status": 400, "error": INVALID_DATA}
    except psycopg.Error:
        logger.error("Database error in create_document", exc_info=True)
        return {"response_status": 500, "error": DATABASE_ERROR}
    except Exception:
        logger.error("Internal error in create_document", exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}


# Read a document from the 'gs1resolver' table
def read_document(document_id: str) -> dict[str, Any]:
    try:
        internal_document_id = reformat_id_for_db(document_id)
        with get_pool().connection() as conn:
            row = conn.execute("SELECT doc FROM gs1resolver WHERE id = %s", (internal_document_id,)).fetchone()
        if row is None:
            return {"response_status": 404,
                    "error": f"No document found for anchor: {reformat_id_for_external_use(document_id)}"}
        return {"response_status": 200, "data": row[0]}
    except psycopg.Error:
        logger.error("Database error in read_document", exc_info=True)
        return {"response_status": 500, "error": DATABASE_ERROR}


def read_index() -> dict[str, Any]:
    try:
        with get_pool().connection() as conn:
            document_ids = [row[0] for row in conn.execute("SELECT id FROM gs1resolver ORDER BY id")]
        if not document_ids:
            return {"response_status": 404, "error": "No document ids found"}
        return {"response_status": 200, "data": document_ids}
    except psycopg.Error:
        logger.error("Database error in read_index", exc_info=True)
        return {"response_status": 500, "error": DATABASE_ERROR}


# Read every document (used for the summary of all records)
def read_all_documents() -> dict[str, Any]:
    try:
        with get_pool().connection() as conn:
            return {"response_status": 200, "data": [row[0] for row in conn.execute("SELECT doc FROM gs1resolver")]}
    except psycopg.Error:
        logger.error("Database error in read_all_documents", exc_info=True)
        return {"response_status": 500, "error": DATABASE_ERROR}


# Replace or delete a document only while it is still the one read (ADR 0023, ADR 0027), as the MongoDB back end does:
# one statement whose condition is the document read, compared as the JSON text stored (the column is JSON, kept as
# written; the document read is written again the same way, its members in the same order; jsonb would refuse a \u0000)
def write_document_if_unchanged(document: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """Writes document over the stored one, or deletes the stored one when document has no records left, provided the
    stored document is still expected (the document read): 200 when written, 409 when it changed or went in the
    meantime (the caller reads it again)."""
    try:
        match = {**expected, "_id": document["_id"]}
        with get_pool().connection() as conn:
            if document.get("data"):
                result = conn.execute("UPDATE gs1resolver SET doc = %s WHERE id = %s AND doc::text = %s",
                                      (Json(document), document["_id"], json.dumps(match)))
            else:
                result = conn.execute("DELETE FROM gs1resolver WHERE id = %s AND doc::text = %s",
                                      (document["_id"], json.dumps(match)))
        if result.rowcount == 0:
            return {"response_status": 409, "error": f"Document {document['_id']} changed while it was being written"}
        return {"response_status": 200, "data": f"Document with anchor {document['_id']} written"}
    except psycopg.errors.DataError:
        logger.warning("write_document_if_unchanged: invalid data", exc_info=True)
        return {"response_status": 400, "error": INVALID_DATA}
    except psycopg.Error:
        logger.error("write_document_if_unchanged: Database error", exc_info=True)
        return {"response_status": 500, "error": DATABASE_ERROR}


# Delete a document from the 'gs1resolver' table
def delete_document(document_id: str) -> dict[str, Any]:
    try:
        document_id = reformat_id_for_db(document_id)
        with get_pool().connection() as conn:
            result = conn.execute("DELETE FROM gs1resolver WHERE id = %s", (document_id,))
        if result.rowcount == 0:
            return {"response_status": 404, "error": f"No document found with id: {document_id}"}
        return {"response_status": 200, "data": f"Document with anchor {document_id} deleted successfully"}
    except psycopg.Error:
        logger.error("delete_document: Database error", exc_info=True)
        return {"response_status": 500, "error": DATABASE_ERROR}
    except Exception:
        logger.error("delete_document: Internal error", exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}
