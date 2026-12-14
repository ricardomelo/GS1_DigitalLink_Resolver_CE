"""
Writes dev-tests/resolver/gs1voc-terms.json: the classes and properties of the GS1 Web Vocabulary, for the check of the
item's page's structured data against the vocabulary's definitions (Documentation/adr/0080-structured-data-web-vocabulary.md
section 6). Each class with the classes it is a subclass of; each property with its kind (object or datatype), its
domain (unions resolved into their classes) and its range. The source's version, date and SHA-256 are written too.

  curl -sSLo /tmp/gs1Voc.jsonld https://ref.gs1.org/voc/data/gs1Voc.jsonld
  python3 dev-tests/resolver/gen_gs1voc_terms.py /tmp/gs1Voc.jsonld            # writes the extract
  python3 dev-tests/resolver/gen_gs1voc_terms.py /tmp/gs1Voc.jsonld --check    # is this the copy extracted?

The vocabulary is © GS1 AISBL under the Apache License 2.0 (Documentation/third-party.md).
"""
import hashlib
import json
import os
import sys

SOURCE = "https://ref.gs1.org/voc/data/gs1Voc.jsonld"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gs1voc-terms.json")


def ids(value) -> list[str]:
    """The @id values of a JSON-LD value (one object or a list of them)."""
    items = value if isinstance(value, list) else [value] if value else []
    return [item["@id"] for item in items if isinstance(item, dict) and "@id" in item]


def extract(path: str) -> dict:
    raw = open(path, "rb").read()
    graph = json.loads(raw)["@graph"]
    nodes = {node["@id"]: node for node in graph if "@id" in node}
    unions = {key: ids((node.get("owl:unionOf") or {}).get("@list")) for key, node in nodes.items()
              if key.startswith("_:") and node.get("owl:unionOf")}

    def classes(value) -> list[str]:
        found = []
        for key in ids(value):
            found += unions.get(key, [key])
        return sorted(set(found))

    ontology = next(node for node in graph if "owl:Ontology" in (node.get("@type") or []))
    out = {"source": SOURCE, "version": ontology.get("owl:versionInfo"),
           "modified": (ontology.get("dct:modified") or {}).get("@value"),
           "sha256": hashlib.sha256(raw).hexdigest(), "classes": {}, "properties": {}}
    for key, node in sorted(nodes.items()):
        if not key.startswith("gs1:"):
            continue
        types = node.get("@type") or []
        types = types if isinstance(types, list) else [types]
        if "owl:Class" in types or "rdfs:Class" in types:
            out["classes"][key] = {"subClassOf": classes(node.get("rdfs:subClassOf"))}
        elif "rdf:Property" in types or "owl:ObjectProperty" in types or "owl:DatatypeProperty" in types:
            out["properties"][key] = {
                "kind": "object" if "owl:ObjectProperty" in types else "datatype",
                "domain": classes(node.get("schema:domainIncludes") or node.get("rdfs:domain")),
                "range": classes(node.get("schema:rangeIncludes") or node.get("rdfs:range"))}
    return out


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    found = extract(sys.argv[1])
    if "--check" in sys.argv[2:]:
        kept = json.load(open(OUT, encoding="utf-8"))
        same = kept.get("sha256") == found["sha256"]
        print(f"{'the same' if same else 'another'} copy: kept {kept.get('version')} {kept.get('sha256')}, "
              f"given {found['version']} {found['sha256']}")
        return 0 if same else 1
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(found, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"{OUT}: version {found['version']} of {found['modified']}, {len(found['classes'])} classes, "
          f"{len(found['properties'])} properties")
    return 0


if __name__ == "__main__":
    sys.exit(main())
