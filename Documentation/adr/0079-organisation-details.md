# ADR 0079 — More about each organisation: its legal identity, address and contact

| | |
|---|---|
| Status | **Delivered** (14 December 2026): decided, and the one delivery of §8 made on the same day (`cc1aacb`), its screens with their mock-ups |
| Backlog item | 11.3, *More about each organisation*; 12.3 (structured data with the GS1 Web Vocabulary) and 11.1 (export of an organisation's data) build on it |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) an organisation keeps, besides its name and its prefixes, **its details**: legal name, the **GLN of the legal entity** (AI 417), a national registration number, a postal address, an e-mail address, a telephone number and a website; every field optional; (2) the GLN is **checked as AI 417** by the portal's key rules and by the GS1 Barcode Syntax Engine when the installation has it, and must lie **within one of the organisation's prefixes**, unless the administrator **declares** that it was issued under another prefix (a parent company's, a GS1 Member Organisation's): the declaration is kept and shown beside the GLN; (3) the address is **structured** (street, postal code, city, region, country as an ISO 3166-1 alpha-2 code), so that 12.3 can describe it with the GS1 Web Vocabulary; the country's name shown in the reader's language; (4) the details are **edited by the organisation's administrators** and by server administrators (who also keep the operator's, for the keys no organisation holds), never in support access, never with an API key; every change journalled with the names of the fields changed; (5) the details are **private to the portal until the organisation publishes them**: one switch, off by default, shows them on the **item's page** of every key the organisation holds, in a block *About the brand owner*, its labels in the reader's language; (6) the data themselves are entered **once**, in the organisation's own words (a legal name is not translated); (7) a tab **Details** opens the organisation's page. Not taken: a field per language (§6); details per prefix or per brand (the brand of ADR 0011 is the face of a prefix, the details are the legal entity behind all of them); a check of the registration number per country (each country has its own rules; the number is kept as written); the details in the tenant API (they are an administrator's setting, and the API's keys hold records' scopes only, ADR 0016); the details published field by field (one switch is clearer, and every field is the organisation's, not a person's: the screen asks for a role address, §3.3); a time zone per organisation (it changes how every date is read and written, ADR 0077 §2.4: a backlog item of its own, 11.4) |
| Related | [ADR 0002](0002-tenants.md) (organisations and their prefixes), [ADR 0011](0011-item-page.md) (the item's page), [ADR 0013](0013-administration-and-navigation.md) (the organisation's page), [ADR 0014](0014-interface-languages.md) (the twelve languages), [ADR 0053](0053-settings-age.md) (settings the resolver reads), [ADR 0026](0026-journal-integrity.md) (the journal) |

## 1. Context

An organisation is today a name and a list of GS1 Company Prefixes (ADR 0002). Who it is in law, where it is and how to
reach it are nowhere in the portal, so:

- the item's page shows a brand (a logo, colours, a name: ADR 0011) but not the company behind the product, which
  consumers, pharmacists and inspectors look for, and which regulations on product information ask to be reachable;
- 12.3 cannot describe the brand owner of a product in the GS1 Web Vocabulary (`gs1:Organization`: its name, its
  GLN, its address, its contact point) without these data;
- 11.1 cannot export an organisation as a whole.

A GLN identifies the legal entity (AI 417, *Party GLN*). It is issued by the company under one of its own GS1 Company
Prefixes, or by a GS1 Member Organisation to a company without a prefix of its own, or under a parent company's prefix.

## 2. The fields

| Field | Stored as | Rule (refusal) |
|---|---|---|
| Legal name (`legalName`) | text | 2 to 160 printable characters, invisible characters removed, spaces collapsed (`details.textInvalid`) |
| GLN of the legal entity (`gln`) | 13 digits | AI 417: digits, length and check digit by the portal's key rules, and the GS1 Barcode Syntax Engine's check when it is installed (`details.glnInvalid` with the engine's message); within one of the organisation's prefixes (`details.glnOutside`) unless `glnDeclared`; the operator's within no organisation's prefixes (`details.glnOther`) unless `glnDeclared` |
| GLN issued under another prefix (`glnDeclared`) | true or false | only with a GLN; ignored without one |
| National registration number (`registration`) | text | 2 to 40 printable characters (`details.textInvalid`); kept as written, not checked per country |
| Street address (`street`) | text | up to 200 characters, one line per line break, at most 3 lines (`details.textInvalid`) |
| Postal code (`postalCode`) | text | up to 20 characters |
| City (`locality`) | text | up to 80 characters |
| State or region (`region`) | text | up to 80 characters |
| Country (`country`) | ISO 3166-1 alpha-2 code | one of the codes of §5 (`details.countryInvalid`) |
| E-mail address (`email`) | text | an address as the portal's users have (`details.emailInvalid`) |
| Telephone (`telephone`) | text | a leading `+`, digits, spaces, `-`, `(`, `)` and `.`; 5 to 30 characters with at least 5 digits (`details.telephoneInvalid`) |
| Website (`website`) | an `https` address | `https://` and a host, at most 300 characters, no user name or password (`details.websiteInvalid`) |
| Published (`published`) | true or false | — |

Every field is optional; an empty one is removed. Values that are not text are refused (`details.textInvalid`).

## 3. Who edits them, and where

1. **The organisation's administrators** edit their own organisation's details; **server administrators** any
   organisation's, and the operator's (the keys no organisation holds); **nobody in support access** (the page is read
   only there, as its other settings are); **no API key** (the tenant API is for records).
2. **Where**: a tab *Details* (*Dados*), the first of the organisation's page (ADR 0013), with the fields grouped
   *Identity* (legal name, GLN and its declaration, registration number), *Address*, *Contact* (e-mail, telephone,
   website) and *Publication* (the switch, with what it shows). The screen names the prefixes a GLN must lie within and
   says when a GLN is declared.
3. **A role address**: the screen asks for the organisation's own e-mail address and telephone (a service desk, not a
   person's), because the item's page publishes them.
4. **A save replaces the details as a whole** (the screen sends every field): a field left empty is removed.
5. **Stored**: in the organisation's document (collection `tenants`, field `details`, with `detailsUpdated` and
   `detailsBy`); the operator's in the setting `organisation.details`.
6. **The journal**: an event `organisation-details` with the names of the fields changed and the switch's new state
   (`fields=legalName,gln published=true`), and the audit log's line; never the values (the record of the change is
   the event; the values are in the organisation's page).
7. **A prefix taken away** from an organisation leaves a GLN declared or outside its prefixes: the GLN is kept and the
   screen says it no longer lies within the organisation's prefixes, as the editor would refuse it now.

## 4. The item's page

1. **What it shows**: when the organisation that holds the key (the longest of its prefixes that starts the key's
   company part, as everywhere) has **published** its details, the item's page ends with a block *About the brand
   owner* (*Sobre o titular da marca*): the legal name, the address in lines (street, postal code and city, region,
   country in the reader's language), the website as a link, the e-mail address and the telephone as links
   (`mailto:`, `tel:`), the GLN and the registration number with their labels. The fields left empty are not shown;
   nothing is shown when nothing was published.
2. **Where it comes from**: the resolver reads the organisations' published details from the portal's database (the
   `tenants` collection, with their prefixes, and the operator's setting) with its own connection, at most every minute,
   keeping the last ones read when the database does not answer, for `RESOLVER_SETTINGS_MAX_AGE_S` at most, as it does
   for the brands (ADR 0053); only the published details are read.
3. **No third party**: nothing is loaded from the organisation's website; its links open in the same tab with
   `rel="noopener"`.
4. **Labels** in the twelve languages (`page_texts.json`); the country names from the country table.

## 5. The country table

The codes are those of ISO 3166-1 alpha-2 the portal already ships (`portal/static/iso3166.json`, the map of the
Requests screen); the portal checks a country against them and its list shows their names in the language of the
screen, sorted in it (the browser's `Intl.DisplayNames`, from the Unicode CLDR). The resolver's page has no script: its
names in the twelve languages are generated from the same CLDR data (through Node.js's `Intl.DisplayNames`) by
`portal/tools/gen_country_names.mjs` into `web_server/src/country_names.json`; a development test checks that it holds
every code of the portal's list with a name in every language.

## 6. Languages

The labels, hints and refusals are in the twelve languages (ADR 0014). The data are not: a legal name, an address and a
registration number are written once, as the organisation is registered; only the country is shown in the reader's
language. A translated description of the organisation, if ever wanted, belongs to the brand.

## 7. What it prepares

- **12.3** ([ADR 0080](0080-structured-data-web-vocabulary.md), which takes `gs1:partyGLN`, the vocabulary's term for
  the GLN of a legal entity, and `gs1:homepage` for the website): `gs1:Organization` with `gs1:organizationName` (the legal name), `gs1:globalLocationNumber` (the GLN),
  `gs1:address` (a `gs1:PostalAddress`), `gs1:contactPoint` (a `gs1:ContactPoint` with the e-mail address and the
  telephone), from the published details only; the website's property is chosen by 12.3's ADR.
- **11.1**: the details are part of an organisation's export.

## 8. Delivery

One delivery, the screens with their mock-ups (the tab *Details*, its refusals and its read-only state; the item's page
with the block): `portal/details.py` (the fields, the checks, the store), `portal/app.py` (`GET /portal/api/organisation`
gives `details`, `PUT /portal/api/organisation/details`), the AI 417 check through `syntax.py`, the resolver's country names and
their generator, the tab in `app.js` and `index.html`, `web_server/src/landing.py` (the published details read and the block),
the texts in the twelve languages, the tests and their mutations, the threat model (a new kind of public data on the
item's page), the guides, the CHANGELOG, `features.md`, the inventory and a section of the test plan.

## 9. Consequences

- A consumer, a pharmacist or an inspector who scans a product sees which company stands behind it and how to reach it,
  when the organisation chooses to say so.
- 12.3 and 11.1 have the data they need.
- A server administrator sees each organisation's legal identity in one place.

## 10. Residuals

- The details are what the organisation's administrators say: the portal checks the GLN's form and that it lies within
  the organisation's prefixes, not that the legal name, the address or the registration number are true; a GLN declared
  under another prefix is the administrator's word (shown as declared). GS1's registry (Verified by GS1, ADR 0011)
  remains the authority on who licensed a key.
- A published e-mail address or telephone draws messages and calls from whoever scans the product; the screen asks
  for a role address.
