# Document id helpers shared by all database backends (MongoDB and PostgreSQL;
# Documentation/adr/0083-official-postgresql-backend.md section 3).


# The document id of an anchor: '/01/05392000229648' -> '01_05392000229648', '/8004/A_B' -> '8004_A_B'. The leading
# '/' is removed and the slash after the AI becomes '_' (some document databases do not allow '/' in the primary
# identifier). Only the first one: the data entry API stores /AI/value anchors only, the AI is digits, so the first '_'
# of an id ends the AI and the value keeps its own '_' (Documentation/adr/0049-data-entry-anchors.md). The official
# function turned every '/' into '_', so /8004/A/B and /8004/A_B were one document (finding U-004).
# Called with an id already in the internal form, it returns it unchanged.
def reformat_id_for_db(document_id: str) -> str:
    if document_id[:1] == '/':
        document_id = document_id[1:]
    return document_id.replace('/', '_', 1)


# The reverse of reformat_id_for_db(): '8004_A_B' -> '/8004/A_B' (the first '_' only; the official function turned
# every '_' into '/', so a value with '_' came back under another anchor). An anchor is returned unchanged.
def reformat_id_for_external_use(document_id: str) -> str:
    if document_id[0:1] == '/':
        return document_id
    return '/' + document_id.replace('_', '/', 1)
