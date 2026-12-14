import logging
from typing import Any

from pymongo import errors
from pymongo.collection import Collection
from bson import errors as bson_errors
from mongo_db_init import mongo
from web_db_ids import reformat_id_for_db

logger = logging.getLogger(__name__)

# Cached collection reference — PyMongo handles connection pooling underneath
_resolver_collection: Collection | None = None


def _get_collection() -> Collection:
    global _resolver_collection
    if _resolver_collection is None:
        resolver_db = mongo.cx['resolver_ce']
        _resolver_collection = resolver_db['gs1resolver']
    return _resolver_collection


# The MongoDB back end of the records (web_db.py selects it with DB_BACKEND; ADR 0083)


# Read a document from the 'gs1resolver' collection
def read_document(anchor: str) -> dict[str, Any]:
    try:
        resolver_coll = _get_collection()
        anchor = reformat_id_for_db(anchor)
        document = resolver_coll.find_one({"_id": anchor})

        # Document not found
        if not document:
            return {"response_status": 404, "error": f"No document found for anchor: {anchor}"}

        return {"response_status": 200, "data": document}

    except (bson_errors.InvalidId, errors.PyMongoError):
        # the exception (it names the database's host and port) to the log, a fixed text to the caller (finding
        # U-006, Documentation/adr/0050-error-answers.md)
        logger.error("Database error reading %s", anchor, exc_info=True)
        return {"response_status": 500, "error": "Database error: see the resolver's log"}
