# ADR 0080 — Structured data on the item's page, in the GS1 Web Vocabulary

| | |
|---|---|
| Status | **Delivered** (14 December 2026): decided, and the one delivery of §9 made on the same day (`0e802f9`); no new screen, so no mock-ups |
| Backlog item | 12.3, *Structured data with the GS1 Web Vocabulary*; it builds on 11.3 ([ADR 0079](0079-organisation-details.md)) |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) the item's page of a **GTIN** carries, besides the linkset in JSON-LD it has today, a **second JSON-LD block** describing the product in the **GS1 Web Vocabulary** (version 1.19 of 23 November 2026): a `gs1:Product` with its GTIN, its batch or lot and its serial number when the request names them, its name, its brand and its brand owner; (2) the product's **identifier is the request's GS1 Digital Link URI** on the name the request was made on, the address the linkset's anchors use, so that the two blocks describe one item; (3) the **brand owner** is the `gs1:Organization` of the **published details** of ADR 0079 — exactly what the block *About the brand owner* shows, never more; nothing when nothing is published; (4) the texts are written **without a language tag** (the record's description and the organisation's details are written once, in a language the portal does not know), the country as its ISO 3166-1 code: the block is the same in every language of the page; (5) a development test **checks every class and property against the vocabulary's definitions** (an extract of the vocabulary kept with the tests, its source's SHA-256 pinned); (6) the switch *Publish* of the organisation's *Details* says that the details go into the page's structured data too (its label, in the twelve languages); no new screen, so no mock-ups. Not taken: schema.org types beside the GS1 ones (§8); other keys than the GTIN (§8); the links as `gs1:referencedFile` (§8); the recall in the structured data (§8); a context loaded from GS1's site (§5) |
| Related | [ADR 0011](0011-item-page.md) (the item's page), [ADR 0079](0079-organisation-details.md) (the organisations' details), [ADR 0014](0014-interface-languages.md) (the twelve languages), [ADR 0053](0053-settings-age.md) (settings the resolver reads), [ADR 0038](0038-browser-hardening.md) (the browser's rules) |

## 1. Context

The item's page (ADR 0011) is HTML for a person, with the record's linkset as JSON-LD for machines (GS1-Conformant
Resolver 1.2.1, section 2.10): the links, their types, titles and languages. What the page shows besides the links —
the item's description, the brand and, since ADR 0079, the brand owner's legal identity, address and contact — is not
there in a form a machine can read. The **GS1 Web Vocabulary** (`https://ref.gs1.org/voc/`) has the terms for it:
`gs1:Product`, `gs1:gtin`, `gs1:productName`, `gs1:brand`, `gs1:brandOwner`, `gs1:Organization` and the organisation's
address and contact. Applications that read a page reached from a product's code (a retailer's app, a pharmacy's
system, a regulator's crawler) can then take the product's identity and its brand owner without scraping the HTML.

## 2. Where

1. **The item's page** (`landing.render_page()`): every answer that is the page — a browser asking for the linkset
   (`?linkType=linkset`), a record's default target `?linkType=linkset&view=page` — of a key **AI 01 (GTIN)**.
2. **A block of its own**, a second `<script type="application/ld+json">` after the linkset's: the linkset's block is
   the standard's (its context, `gs1:elementStrings` and the links) and stays as it is.
3. **Not** on the linkset itself (`Accept: application/ld+json` answers the linkset as section 2.10 says), the page
   of a 300 *Multiple Choices*, the error pages, nor for other keys.

## 3. What it says

```json
{
  "@context": {"gs1": "https://ref.gs1.org/voc/", "xsd": "http://www.w3.org/2001/XMLSchema#"},
  "@id": "https://id.example.org/01/07891234500014/10/LOT1",
  "@type": "gs1:Product",
  "gs1:gtin": "07891234500014",
  "gs1:hasBatchLotNumber": "LOT1",
  "gs1:productName": "Acme coffee, lot 1",
  "gs1:brand": {"@type": "gs1:Brand", "gs1:brandName": "Acme Coffee"},
  "gs1:brandOwner": {
    "@type": "gs1:Organization",
    "gs1:organizationName": "Acme Foods Ltda.",
    "gs1:partyGLN": "7891234000006",
    "gs1:additionalOrganizationID": {"@type": "gs1:OrganizationID_Details", "gs1:organizationID": "12.345.678/0001-90"},
    "gs1:address": {"@type": "gs1:PostalAddress", "gs1:streetAddress": "Rua A, 1, Bloco 2", "gs1:postalCode": "01000-000",
                    "gs1:addressLocality": "São Paulo", "gs1:addressRegion": "SP",
                    "gs1:addressCountry": {"@type": "gs1:Country", "gs1:countryCode": "BR"}},
    "gs1:contactPoint": {"@type": "gs1:ContactPoint", "gs1:email": "sac@acme.example", "gs1:telephone": "+55 (11) 4000-1234"},
    "gs1:homepage": {"@id": "https://www.acme.example/"}
  }
}
```

| Term | From | Rule |
|---|---|---|
| `@id` | the request | the GS1 Digital Link URI of the request (key and qualifiers, no query) on the name the request was made on, as the linkset's anchors (`web_logic.public_root()`) |
| `gs1:gtin` | the key | the GTIN in 14 digits (the vocabulary's form; a shorter GTIN padded with zeros) |
| `gs1:hasBatchLotNumber`, `gs1:hasSerialNumber` | the request's AI 10 and AI 21 | only when the request names them; other qualifiers are not described |
| `gs1:productName` | the record | the description the page takes as its title: the first level, the most specific first, that has one; none without one |
| `gs1:brand` (`gs1:Brand`, `gs1:brandName`) | the portal's branding (ADR 0011) | the brand of the longest prefix of the key, when it has a name; never the installation's (`*`), which is the operator's look and not the product's brand |
| `gs1:brandOwner` (`gs1:Organization`) | the published details (ADR 0079) | the organisation that holds the key, else the operator's for the keys no organisation holds, exactly as the block *About the brand owner*; absent when nothing is published |
| `gs1:organizationName` | `legalName` | |
| `gs1:partyGLN` | `gln` | the GLN of the legal entity (AI 417, *Party GLN*): the vocabulary's term for it, rather than `gs1:globalLocationNumber` that ADR 0079 §7 named, which is for locations and parties alike |
| `gs1:additionalOrganizationID` (`gs1:OrganizationID_Details`, `gs1:organizationID`) | `registration` | the number as written, without `gs1:organizationID_Type`: the portal does not know which register issued it (ADR 0079 §2) |
| `gs1:address` (`gs1:PostalAddress`) | `street`, `postalCode`, `locality`, `region`, `country` | the street's lines joined by `, `; `gs1:addressCountry` a `gs1:Country` with `gs1:countryCode` (ISO 3166-1 alpha-2); the address only when one of its fields is given |
| `gs1:contactPoint` (`gs1:ContactPoint`) | `email`, `telephone` | only when one of them is given |
| `gs1:homepage` | `website` | an `https` address, as a node (`{"@id": …}`); left out otherwise, as the page does |

Empty fields are left out; an object left empty is left out with its property.

## 4. Languages

The record's description and the organisation's details are written once, in the words of whoever wrote them; the
portal does not know their language (ADR 0079 §6). The vocabulary gives `rdf:langString` as the range of
`gs1:productName`, `gs1:brandName`, `gs1:organizationName` and the address's texts: the block writes them as plain
strings, which a JSON-LD processor reads as `xsd:string` — an honest *language not stated* — rather than tagging them with
the page's language, which would claim a language the text may not be in. The country is its code, so the block is the
same whichever language the reader chose for the page.

## 5. The context

The block's `@context` is written in it (`gs1` and `xsd` prefixes): a reader resolves every term without loading
anything from GS1's site, and the page keeps loading nothing from other sites (ADR 0011, ADR 0038). The block is data,
not a script the browser runs: it gets no nonce, and `<` is written `<` so that no value closes the element, as for
the linkset's block.

## 6. The check against the vocabulary

1. `dev-tests/resolver/gs1voc-terms.json` holds the vocabulary's classes and properties (each property's kind — object
   or datatype —, its domain with unions resolved, its range), extracted by `dev-tests/resolver/gen_gs1voc_terms.py`
   from `https://ref.gs1.org/voc/data/gs1Voc.jsonld` (version 1.19; the source's SHA-256 is written into the extract,
   and `--check` tells whether a downloaded copy is the one extracted).
2. The test program `structured_data` reads the block of real pages and checks that every `@type` is a class of the
   vocabulary, every property exists, its domain includes the type of the object that carries it, an object property
   has a node and a datatype property a literal; that the GTIN has 14 digits and the country is one of the portal's
   codes; and that nothing unpublished, nor the installation's brand, gets into the block.
3. A newer version of the vocabulary is taken by running the generator on it and the tests again.

## 7. The portal

The switch *Publish* of the tab *Details* (ADR 0079 §3.2) says what publishing shows: its label adds that the details
also go into the page's structured data, read by applications (`details.publishLabel`, twelve languages). Nothing
else changes in the portal: the block is built from what the portal already keeps.

## 8. Not taken

- **schema.org beside the GS1 types** (`schema:Product`, as search engines read): the vocabulary builds on schema.org,
  and `gs1:gtin`'s domain includes `schema:Product`; adding schema.org's own terms is a later choice of what search
  engines should show, not of what the GS1 Web Vocabulary says.
- **Other keys**: a GLN (AI 414) as a `gs1:Place`, an SSCC or a GRAI have other classes and other data the portal does
  not keep.
- **The links as `gs1:referencedFile`**: the linkset's block already says them, with the standard's link types.
- **The recall** (ADR 0078): the page says it to the reader, the linkset carries the notice as `gs1:recallStatus`.
- **A context from GS1's site** (`"@context": "https://ref.gs1.org/voc/"`): every reader would have to load it.

## 9. Delivery

One delivery: `web_server/src/landing.py` (`structured_data()` and the block in `render_page()`), the label in the
twelve languages, `dev-tests/resolver/test_structured_data.py` with the vocabulary's extract and its generator, the
tests' mutations, the threat model (the published details now machine-readable too), the guides, the CHANGELOG,
`features.md`, the inventory and a section of the test plan.

## 10. Consequences

- An application that reads the item's page finds the product's GTIN, its name, its brand and its brand owner in the
  GS1 Web Vocabulary, identified by the same address as the linkset.
- What a machine reads is what a person sees: the same record, the same brand, the same published details.

## 11. Residuals

- The block says what the record and the organisation say; the brand owner's details are the organisation's word
  (ADR 0079 §10). GS1's registry (Verified by GS1) remains the authority on who licensed a GTIN.
- Texts without a language tag are read as `xsd:string`, not the `rdf:langString` the vocabulary gives as their range;
  a reader that insists on a language finds none.
