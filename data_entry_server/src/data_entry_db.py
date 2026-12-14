from db_init import DB_BACKEND

# The functions of the database back end selected with the DB_BACKEND environment variable ('mongo', the default, or
# 'postgres'; Documentation/adr/0083-official-postgresql-backend.md). Both back ends return the same
# {"response_status": <int>, "data"|"error": ...} dictionaries; this fork's writes are guarded by the document read
# (write_document_if_unchanged(), ADR 0023 and ADR 0027) instead of the official update_document().
if DB_BACKEND == 'mongo':
    from data_entry_db_mongo import (create_document, read_document, read_index, read_all_documents,
                                     write_document_if_unchanged, delete_document)
elif DB_BACKEND == 'postgres':
    from data_entry_db_postgres import (create_document, read_document, read_index, read_all_documents,
                                        write_document_if_unchanged, delete_document)
else:
    raise RuntimeError(f"Unsupported DB_BACKEND '{DB_BACKEND}': use 'mongo' or 'postgres'")

__all__ = ['create_document', 'read_document', 'read_index', 'read_all_documents', 'write_document_if_unchanged',
           'delete_document']
