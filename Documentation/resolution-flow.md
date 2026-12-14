# The resolution flow

Every request a scanner, an app or a browser sends to the resolver follows one path: the proxy, three pieces of
middleware, one route, the reading of its form, the checks made before the records are read, the record and its
levels, the choice of an answer, and the answer itself, logged with its outcome. This page follows that path stage by
stage ([ADR 0081](adr/0081-resolution-flow-map.md)). Each stage has a diagram where its decisions branch and a table of
its steps: what is decided, the code that decides it (its module and function in `web_server/src/`) and the development
tests' checks that prove it (`program`: words of a check, as in [features.md](features.md); the checks are listed in
the [inventory](test-inventory.md)). `dev-tests/docs/test_docs.py` fails when a function cited here no longer exists,
a check cited is not in the inventory, or a route or an outcome of the resolver is missing from this page.

The portal draws these rules for one key's records in the editor's *Answer map*
([ADR 0082](adr/0082-answer-map.md); `portal/answers.py`, compared with the resolver's code by
`dev-tests/resolver/test_answer_parity.py`). The portal and the data entry API are otherwise out of scope: they appear only where the proxy sends their paths away. The
standards cited are the GS1-Conformant Resolver standard 1.2.1 (*Resolver*) and the GS1 Digital Link URI Syntax 1.7
(*URI Syntax*).

## Contents

1. [The whole flow](#1-the-whole-flow)
2. [The proxy](#2-the-proxy)
3. [Before the routes](#3-before-the-routes)
4. [The routes](#4-the-routes)
5. [Reading the request](#5-reading-the-request)
6. [Before the records](#6-before-the-records)
7. [The record](#7-the-record)
8. [The levels that apply](#8-the-levels-that-apply)
9. [Choosing the answer](#9-choosing-the-answer)
10. [The answer](#10-the-answer)
11. [The item's page](#11-the-items-page)
12. [The request log's outcomes](#12-the-request-logs-outcomes)

## 1. The whole flow

```mermaid
flowchart TD
    A[Request] --> P{Proxy: path}
    P -->|/| H[Home page]
    P -->|/api, /swaggerui| D[Data entry API, allowed addresses only]
    P -->|/portal/| PO[Portal]
    P -->|anything else| M[Middleware: time budget, slashes, organisation's domain]
    M --> R{Route}
    R -->|/.well-known/gs1resolver| DF[Description file]
    R -->|/heartbeat, /favicon.ico, /robots.txt| S[Service answers]
    R -->|/_click, /_brand/...| IP[Item's page: clicks and logos]
    R -->|/one-segment| C{Compressed link or EPC binary string?}
    R -->|/AI/value/...| F[Read the path]
    C -->|decoded| F
    C -->|not decoded| E400[400]
    F --> Q{compress?}
    Q -->|yes| CMP[200 the compressed link]
    Q -->|no| FW{Prefix forwarded?}
    FW -->|yes| T307F[307 to the other resolver]
    FW -->|no| DOM{Domain allows the key?}
    DOM -->|no| U404[404 unknown]
    DOM -->|yes| REC[Read the record]
    REC -->|invalid syntax| E400
    REC -->|database down| E503[503 Retry-After]
    REC -->|no record| LR{Resolver of last resort?}
    LR -->|on| T307L[307 to the last resort]
    LR -->|off| U404
    REC -->|record| LV[Levels that apply]
    LV --> CH{Choose the answer}
    CH --> A307[307 redirect]
    CH --> A300[300 choice]
    CH --> A200[200 linkset or item's page]
    CH --> A404[404 noLink, withheld, ended, off]
```

## 2. The proxy

`frontend_proxy_server/nginx.conf` receives every request. It limits connections and requests per client address
(429 with `Retry-After`), serves the home page at `/`, sends `/api` and `/swaggerui` to the data entry API only from
the addresses an operator allowed (403 otherwise), `/portal/` to the portal, and every other path to the resolver
**exactly as received** (`$request_uri`, so that a `%2F` inside a value stays one segment), with the public name the
request was made on in `X-Forwarded-Host`.

```mermaid
flowchart LR
    A[Request] --> L{Within the address's limits?}
    L -->|no| T429[429 Retry-After]
    L -->|yes| P{Path}
    P -->|= /| H[Home page]
    P -->|/api, /swaggerui| AL{Address allowed?}
    AL -->|no| T403[403]
    AL -->|yes| DE[Data entry API]
    P -->|/portal/| PO[Portal]
    P -->|other| W["Resolver: /api + the URI as received, X-Forwarded-Host"]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| Home page | `/` alone is not a GS1 Digital Link: the home page answers it, whatever the `Accept` | `frontend_proxy_server/nginx.conf` (`location = /`) | `home`: GET / serves the home page, not the resolver · `home`: home page (no resolver content at /) |
| The data entry API | `/api` and `/swaggerui` reach the data entry API only from `DATA_ENTRY_API_ALLOW` | `frontend_proxy_server/nginx.conf` (`location /api`) | `home`: GET /api/01/09506000134352 → 403 from the proxy |
| Everything else to the resolver | the URI passed on unchanged, `%2F` and `;` included | `frontend_proxy_server/nginx.conf` (`location /`) | `home`: GET /01/09506000134352/10/A%2FB?17=261231;3103=000189 → resolver · `home`: GET /eh30164596f40c0e5cbe991a83 → resolver |

## 3. Before the routes

Three pieces of WSGI middleware wrap the resolver's application, outermost first: a **time budget** for every database
read of the request (finding F-032), **repeated slashes** read as one (finding F-034), and the **organisations' own
domains**, whose path stem is removed before the routes see the path ([ADR 0009](adr/0009-tenant-domains.md)). Then
`request_log.start()` starts the request's event ([ADR 0006](adr/0006-resolver-request-log.md)).

| Step | Decision | Code | Checks |
|---|---|---|---|
| Time budget | every read of the records and of the portal's settings within `RESOLVER_DB_BUDGET`; past it, 503 | `db_budget.Budget()` | `resolver`: the budget wraps the whole application, the domains' middleware included · `resolver`: 503 within the budget |
| Repeated slashes | `//01//…` read as `/01/…`, in the path and the raw URI; never a redirect | `__init__.CollapsedSlashes()` | `fuzz_paths`: a path with repeated slashes is answered as the same path with single ones, never redirected |
| An organisation's domain | the request's public name (`X-Forwarded-Host` when it is a known name) looked up; a domain's stem removed from the path and the raw URI | `domains.Middleware()`, `domains.public_name()` | `domains_resolver`: the organisation's domain with its stem resolves its code · `domains_resolver`: the same code without the stem still resolves |
| The request's event | started, timed; written after the answer by `request_log.record()` | `request_log.start()`, `request_log.record()` | `request_log`: status and outcome |

## 4. The routes

| Route | Answer | Code | Checks |
|---|---|---|---|
| `/.well-known/gs1resolver` | the description file (Resolver §3), its root the name the request was made on | `web_namespace._resolver_description()` | `resolver`: description: validates against the official description file schema · `domains_resolver`: the description file on the domain names the domain and its stem |
| `/heartbeat` | 200 while the portal's settings are current, else their age (ADR 0053) | `web_namespace.Heartbeat()` | `settings_age`: the heartbeat: settings current · `settings_age`: the heartbeat: settings stale |
| `/favicon.ico` | the operator's icon or the project's; not logged | `web_namespace.Favicon()` | `landing`: and the project's favicon.ico · `request_log`: /favicon.ico is not recorded |
| `/robots.txt` | the crawlers' rules; not logged | `web_namespace.RobotsTxt()` | `request_log`: /robots.txt is not recorded |
| `/_click` | a button of the item's page (§11) | `landing.click()` | `landing`: a button per link, through /_click |
| `/_brand/<prefix>` | a brand's logo (§11) | `landing.logo()` | `landing`: its logo, served by the resolver with the logo's version |
| `/<non_gs1dl_request>` | one segment: a compressed GS1 Digital Link or an EPC binary string (§5), else 400 | `web_namespace.DocOperationsNonGS1DigitalLinkRequest()` | `resolver`: a single unknown path segment → 400, not 500 |
| `/<anchor_ai_code>/<anchor_ai>` | a key alone (§5) | `web_namespace.DocOperationsIdentifiersOnly()` | `resolver`: 307 /01/07898357410015?linkType=gs1:instructions |
| `/<anchor_ai_code>/<anchor_ai>/<path:extra_segments>` | a key with qualifiers (§5) | `web_namespace.DocOperationsResource()` | `resolver`: 307 /01/07898357410015/10/123?linkType=pip |

Every route answers `GET`, `HEAD` (the same answer without its body) and `OPTIONS` (`Allow: GET, HEAD, OPTIONS`; not
logged).

| Step | Decision | Code | Checks |
|---|---|---|---|
| HEAD and OPTIONS | HEAD: the GET's status and headers, no body; OPTIONS: the methods | `web_namespace.DocOperationsIdentifiersOnly()` | `resolver`: HEAD: 503 with Retry-After · `request_log`: OPTIONS is not recorded |

## 5. Reading the request

A request names its key in one of three forms. The **path** (`/01/<GTIN>/10/<batch>…`) is read from the raw request
URI, segment by segment, so that a `/` written `%2F` inside a value stays inside it; a GTIN of 13 digits gains its
leading zero. A **compressed GS1 Digital Link** (one segment) is decompressed by the GS1 Digital Link Toolkit. An **EPC
binary string** (`/eh…`, `/ex…`, EPCB 1.0.0) is decoded into the equivalent uncompressed URI, its data attributes
moved to the query string before the request's own. Then the query and the headers say what is asked.

```mermaid
flowchart TD
    S[One segment] --> E{"/eh... or /ex...?"}
    E -->|yes| EP[Decode the EPC binary string]
    EP -->|decoded| U[Uncompressed URI + data attributes in the query]
    EP -->|not decoded| B400[400]
    E -->|no| CL[Decompress with the toolkit]
    CL -->|decompressed| U
    CL -->|not a compressed link| B400
    CL -->|toolkit busy| B503[503 Retry-After]
    K["/AI/value/qualifiers..."] --> RAW["Segments from the raw URI, GTIN-13 to 14"]
    U --> PAR[The query and headers: linkType, context, Accept-Language, Accept]
    RAW --> PAR
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| The path | segments from the raw URI (a `%2F` keeps a value whole); a GTIN-13 gains a leading zero; the key's AI, value and qualifiers noted for the log | `web_namespace._resolve_path()`, `web_namespace._request_segments()`, `web_namespace._confirm_gtin_14()` | `resolver`: batch A/B (%2F) finds its record · `home`: GET /01/09506000134352/10/A%2FB?17=261231;3103=000189 → resolver |
| A compressed link | decompressed by the toolkit's Node.js process; a segment that cannot be one answered 400 without asking it; a busy toolkit 503 (U-002) | `web_logic.uncompress_gs1_digital_link()`, `web_namespace._unavailable()` | `resolver`: a compressed GS1 Digital Link (/ARFKk4XBoA) is decompressed by the toolkit and resolves as /01/09506000134352 · `resolver`: one-segment path that cannot be a compressed GS1 Digital Link (wp-login.php): 400 · `resolver`: 2 toolkit processes busy: 503 with Retry-After |
| An EPC binary string | decoded (EPCB 1.0.0, TDS 2.3); its key qualifiers in the path, its data attributes in the query string before the request's own; a string that does not decode 400 | `web_namespace._resolve_compressed_epc()`, `epc_binary.decompress()` | `epc_binary`: EPCB worked example eh30164596f40c0e5cbe991a83 · `resolver`: its linkset is the decompressed URI's · `resolver`: 400 for an EPC binary string that does not decode (reserved header) · `resolver`: before the request's own query string |
| What is asked | `linkType` in any case of its name and in any of its forms (`pip`, `gs1:pip`, the full URI); `context`; `Accept-Language`; a linkset asked by `Accept` (`application/linkset+json`, `application/json`, `application/ld+json`) or by `linkType=linkset` or `all` | `web_namespace._get_request_parameters()`, `web_logic.normalise_linktype()` | `resolver`: 307 /01/07898357410015?linkType=instructions · `resolver`: 307 /01/07898357410015?linkType=https://ref.gs1.org/voc/instructions · `resolver`: linkset valid /01/07898357410015?linkType=linkset |
| A page or data | a browser asking for HTML (no JSON type in `Accept`), or a request with no `Accept` at all, receives pages; `*/*` (curl, apps) receives JSON | `web_namespace._wants_html()` | `resolver`: no Accept header: the linkset as an HTML page |

## 6. Before the records

```mermaid
flowchart TD
    A[Request read] --> C{?compress}
    C -->|yes| CMP[200: the compressed link]
    C -->|no| F{A forwarding rule for the key's prefix?}
    F -->|yes, the domain allows it and the syntax is valid| T307[307 to that resolver: outcome forwarded]
    F -->|no| D{The organisation's domain allows the key?}
    D -->|no| U404[404 as a code nobody registered: unknown]
    D -->|yes| S{Strict mode on for the key's organisation?}
    S --> R[Read the record]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| `?compress` | the request's URI compressed by the toolkit, answered as JSON (200) | `web_logic.get_compressed_link()` | `request_log`: ?compress: 'compressed' |
| Forwarding by prefix | a key under a prefix the operator forwards goes to that resolver (307), even one registered here, its path and query kept or a fixed address; only once its syntax is valid ([ADR 0018](adr/0018-forwarding.md)) | `forwarding.Forwarding()`, `forwarding.join()`, `web_namespace._forward()` | `forwarding_resolver`: a prefix rule: every key of the prefix sent, even one registered here · `forwarding_resolver`: an invalid request stays a 400 · `forwarding_resolver`: on an organisation's own domain, another organisation's prefix is not forwarded by its rule |
| The organisation's domain | on an organisation's own domain, only its own keys are answered; any other is a 404 as a code nobody registered | `domains.allows()` | `domains_resolver`: another organisation's code: 404, as a code nobody registered · `domains_resolver`: the operator's code: 404 |
| The strict mode | on for the key's organisation, with a batch or serial number in the request and a safety-critical link type asked (or the default one), it decides later whether a less specific level may answer ([ADR 0022](adr/0022-answering-level.md) §2.4) | `resolution.applies()`, `resolution.StrictMode()` | `strict_resolver`: off by default: a batch without a record receives the product's recall link (walk-up) |

## 7. The record

```mermaid
flowchart TD
    A[Key and qualifiers] --> S{URI Syntax valid? the GS1 Barcode Syntax Engine, or the toolkit}
    S -->|no| B400[400 invalid]
    S -->|yes| R{The key's record}
    R -->|database down| D503[503 Retry-After: error]
    R -->|found| L[Its levels]
    R -->|none| T{SSCC, GIAI or GRAI: a stored prefix with a template?}
    T -->|yes| L
    T -->|no| LR{Resolver of last resort on?}
    LR -->|yes| F307[307 there: fallback]
    LR -->|no| U404[404 unknown]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| The syntax | the whole URI (key, qualifiers in their order, data attributes) checked by the GS1 Barcode Syntax Engine, or by the toolkit without it; invalid → 400 (Resolver §2.4.1) | `web_logic._validate_and_fetch_document()`, `web_logic._test_gs1_digital_link_syntax()` | `resolver`: 400 for qualifiers out of order · `resolver`: 400 for a data attribute in the path · `resolver`: 400 for a qualifier without a value · `request_log`: a request the syntax check refuses: 400 'invalid' |
| The record | one document per key; a database that cannot be read answers 503 with `Retry-After`, never 404 (finding F-031) | `web_logic._read()`, `web_namespace._records_unavailable()` | `resolver`: records' database down: a registered code → 503 with Retry-After, not 404 · `forwarding_resolver`: the records' database down, the last resort on: a registered code → 503 |
| Serialised keys | for an SSCC, a GIAI or a GRAI without a record of its own, the longest stored prefix whose record holds `{0}` or `{1}` (a binary search), its values substituted into the links | `web_logic._process_serialised_identifier()` | `resolver`: upstream /8004/0950600013430000001 · `resolver`: a serialised key: 503 after the first read |
| No record | 404 `unknown`; with the resolver of last resort switched on, 307 there instead ([ADR 0018](adr/0018-forwarding.md)) | `forwarding.Forwarding()`, `web_namespace._forward()` | `request_log`: an unregistered code: 404 'unknown' · `forwarding_resolver`: the request log: outcome fallback, the destination's host · `forwarding_resolver`: the resolver of last resort switched off: 404 |

## 8. The levels that apply

A record holds levels: the key's own and those of its qualifiers (variant, batch, serial number…). The levels whose
qualifiers the request names, or fewer of them, **apply**; template levels (`{0}`, `{1}`) take the request's values.
Before anything is chosen, each level's links outside their **validity dates** are set aside
([ADR 0077](adr/0077-link-validity-dates.md)), and a level **switched off** keeps only its safety-critical links
([ADR 0078](adr/0078-records-switched-off-and-recalls.md)). The levels are then ordered most specific first: a serial
number names one unit and outranks a batch or a variant even with fewer qualifiers (Resolver §2.5.9, rule 4).

```mermaid
flowchart TD
    A[The record's levels] --> Q{Does the level's set of qualifiers apply to the request?}
    Q -->|no| X[Ignored]
    Q -->|yes| T[Template values substituted]
    T --> D[Links outside their dates set aside]
    D --> O{Level switched off?}
    O -->|yes| K[Only the safety-critical links kept]
    O -->|no| M[The default link chosen again from the current links]
    K --> M
    M --> S[Ordered: a serial or TPX first, then by number of qualifiers]
    S --> N{Any level applies?}
    N -->|no| U404[404 unknown]
    N -->|yes| C[Choose the answer]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| Which levels apply | a level applies when each of its qualifiers is in the request with the same value (a template's variable takes the request's) | `web_logic._entry_applies()`, `web_logic._replace_linkset_template_variables()` | `resolver`: walk-up /01/09506000999982/22/V1/10/L2 → variant · `resolver`: walk-up /01/09506000999982/10/L1 → product · `resolver`: template record: the batch's value goes into the target |
| Validity dates | a link before its `validFrom` or after its `validUntil` is set aside; the default link is taken again from the current links of the default type | `web_logic.current_item()`, `web_logic.link_state()`, `web_logic.with_default_multi()` | `link_dates`: link_state: no dates → current · `link_dates`: the leaflet's ended version set aside, the current one answers: 307 to v2, exact |
| Switched off | a level switched off keeps only its links of the five safety-critical types | `web_logic.switched_off_item()` | `recalls_resolver`: a plain scan of a key switched off: 404, no Location · `recalls_resolver`: with the links kept for safety |
| The order | the most specific level first: a serial number (or TPX) before a batch or variant, then by number of qualifiers | `web_logic.read_document()` | `resolver`: rule 4: the linkset is the union of 01+21, 01+22+10, 01+10, 01+22 and 01, without 01+235 |

## 9. Choosing the answer

```mermaid
flowchart TD
    A[Levels, most specific first] --> L{Linkset asked?}
    L -->|yes| LS{Any current link at any level?}
    LS -->|yes| A200[200: every level's links, each with its anchor]
    LS -->|no| N404[404 noLink]
    L -->|no| RC{A recall in effect, and no linkType or recallStatus asked?}
    RC -->|yes| NOT[The recall's notice: 307, or 300 among its languages]
    RC -->|no| LV[The next level]
    LV --> T{linkType asked?}
    T -->|no| DF[The default link: defaultLinkMulti decided by the request, else defaultLink]
    T -->|yes| LT[The links of that type]
    DF --> CH[Best match: media type, language, context]
    LT --> CH
    CH -->|one link| ST{Strict mode stops a less specific level?}
    CH -->|several, undecided| ST
    CH -->|none| NX{Another level?}
    NX -->|yes| LV
    NX -->|no| N404b[404 noLink, with dt when set aside]
    ST -->|yes| W404[404 withheld]
    ST -->|no| BR{A browser, a safety-critical type, a language or context not served?}
    BR -->|yes| C300[300: the page of a choice]
    BR -->|no, one link| R307[307]
    BR -->|no, several| M300[300]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| A linkset | every applicable level's links, each under its own anchor; 404 `noLink` when every link of every level is set aside | `web_logic.read_document()`, `web_logic.has_links()` | `resolver`: rule 4: the linkset is the union · `resolver`: linkset valid /01/07898357410015/10/111?linkType=linkset · `recalls_resolver`: its linkset lists the links kept only |
| A recall in effect | a plain scan, or a request for `gs1:recallStatus`, opens the notice of the most specific recall that covers the request, whichever level would have answered; the strict mode never withholds it | `web_logic.recall_since()`, `web_logic.read_document()` | `recalls_resolver`: a product recalled: a plain scan opens the notice, exact · `recalls_resolver`: a batch recalled (its record holding the notice only): a plain scan opens it, exact, rc batch · `recalls_resolver`: any other link type answers as usual |
| Level by level | from the most specific level: the first that holds an answer gives it (the walk-up, Resolver §2.5.10); `Resolution-Anchor` and `Resolution-Match` name it | `web_logic.read_document()`, `web_logic.answering_match()` | `resolver`: Resolution-Anchor and -Match of /01/09506000999982/10/L1: /01/09506000999982 (walk-up) · `resolver`: Resolution-Anchor and -Match of /01/07898357410015/10/123?linkType=gs1:instructions: /01/07898357410015/10/123 (exact) |
| No `linkType`: the default | only `gs1:defaultLinkMulti` and `gs1:defaultLink` compete; a language variant wins only when the request decides it (Resolver §2.6.3, steps 3 and 4) | `web_logic._answer_link_type()` | `resolver`: choosing a link, example 5: no language → the default · `resolver`: choosing a link, example 7: de → the default, not 300 |
| A `linkType` | the links of that type at this level; none → the next level | `web_logic._answer_link_type()`, `web_logic._find_linktype_key()` | `resolver`: 307 /01/07898357410015?linkType=defaultLink · `request_log`: a link type the record does not have: 404 'noLink' |
| The best match | media type, then language (`Accept-Language`, q-values), then `context`; one link → 307; several undecided → 300 (Resolver §2.6.3, step 7) | `web_logic.choose_links()`, `web_logic.language_ranges()` | `resolver`: choosing a link, example 11: pip + vi → 300 · `resolver`: choosing a link, example 13: whatsInTheBox + en + CH → language first |
| A language or context not served | the answer carries `Resolution-Fallback`; a browser asking for a safety-critical type receives the page of a choice (300) instead of the redirect ([ADR 0028](adr/0028-language-fallback.md)) | `web_logic.unserved()`, `web_logic._handle_link_type()` | `language_resolver`: one link in English: the redirect, with Resolution-Fallback: language · `language_resolver`: a browser asking the recall status in pt-BR, English only: the page of a choice (300) |
| The strict mode | a safety-critical link held only by a less specific level is withheld: 404, `Resolution-Match: withheld` | `resolution.may_answer()`, `web_logic.read_document()` | `strict_resolver`: on: a batch without its own recall link is withheld: 404, Resolution-Match: withheld · `strict_resolver`: the batch's own record answers, exact |
| Nothing at any level | 404 `noLink`; `dt` says when a level held the type asked for only outside its dates (`ended`, `scheduled`) or switched off (`off`) | `web_logic.read_document()`, `web_logic._worse()` | `link_dates`: the request log: noLink with dt ended · `recalls_resolver`: another link type of it: 404 noLink, dt off |

## 10. The answer

```mermaid
flowchart TD
    S{Status} -->|307| R["Location: the link + the request's query string, exactly as sent; Link to the linkset"]
    S -->|300| C{Browser?}
    C -->|yes| CP[The page of a choice]
    C -->|no| CJ[The links as a linkset]
    S -->|"200 linkset"| L{Browser?}
    L -->|yes| IP[The item's page, with the linkset and the product as JSON-LD]
    L -->|no| LJ["linkset+json, json or ld+json, as asked"]
    S -->|404| E{Browser?}
    E -->|yes| EP[The page: the links available, ended, switched off or withheld]
    E -->|no| EJ[JSON]
    S -->|400, 503, 500| X[A page or JSON; 503 with Retry-After]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| 307 | `Location` is the link with the request's whole query string appended exactly as sent (Resolver §2.12); `Link` points to the linkset | `web_namespace._process_response()`, `web_namespace._append_query()` | `resolver`: the request's own query string is passed on (and linkType applies) · `gs1_suite`: GTIN + batch: qsPassedOn pass · `resolver`: linkset context header /01/07898357410015/10/123 |
| Headers of the level | `Resolution-Anchor` and `Resolution-Match` on a 307 or 300; none on a linkset or a 404 ([ADR 0022](adr/0022-answering-level.md) §2.2) | `web_namespace._resolution_headers()` | `resolver`: no Resolution headers on a linkset · `resolver`: no Resolution headers on a 404 |
| 300 | the links among which the request could not decide, as a linkset of their level; a browser receives the page of a choice | `web_namespace._process_response()`, `web_pages.render_linkset()` | `resolver`: 300: a valid linkset of the two gs1:pip links, with the anchor of their level · `resolver`: 300 for a browser: an HTML page listing both links |
| 200, a linkset | RFC 9264 valid against GS1's schema, the anchors on the name the request was made on; `application/ld+json` with its context embedded; a browser receives the item's page (§11) | `web_logic.format_linkset_for_external_use()`, `landing.render_page()` | `resolver`: linkset valid /01/07898357410015?linkType=linkset · `resolver`: JSON-LD context: gs1 is https://ref.gs1.org/voc/ · `structured_data`: a GTIN's page: two JSON-LD blocks |
| 404 | for a browser, the page; when a `linkType` was asked, it lists the links available (Resolver §2.6.2); an ended link or a level switched off says so | `web_pages.render_error()` | `resolver`: HTML 404 page lists the same targets without links · `link_dates`: an ended campaign: 404, no Location, never 410 |
| 400, 503, 500 | a page or JSON; 503 with `Retry-After` (a busy toolkit, the records unreadable); 500 with a fixed text, never an exception's | `web_namespace._bad_request()`, `web_namespace._unavailable()`, `web_namespace._records_unavailable()` | `resolver`: error answers: web_db on a database that fails → 500 with a fixed text · `resolver`: records' database down: a registered code → 503 with Retry-After |
| Every answer | CORS exposes `Link`, `Location` and the `Resolution-*` headers; the browser's rules (`Content-Security-Policy` with a nonce per page, `nosniff`, the referrer policy; [ADR 0038](adr/0038-browser-hardening.md)) | `__init__.create_app()`, `web_pages.content_security_policy()` | `resolver`: CORS exposes Link · `landing`: CSP: the item page runs and styles only its own elements |

## 11. The item's page

A record whose default link is its own page (`gs1:defaultLink` to `…?linkType=linkset&view=page`) is redirected there
by a scan; a browser asking for the linkset sees the same page ([ADR 0011](adr/0011-item-page.md)): the brand of the
key's longest prefix, one button per link type in the visitor's best language, the levels, a recall's banner, the
brand owner's published details, and the product as JSON-LD for applications
([ADR 0080](adr/0080-structured-data-web-vocabulary.md)). Its buttons go through `/_click`, which finds the link in the
record again and never redirects to an address taken from the request.

```mermaid
flowchart LR
    S[Scan] -->|307| P[The item's page: outcome page]
    P --> B[A button]
    B --> K{/_click: the link at that level and position, of that type?}
    K -->|yes| R[302 to the link: outcome click]
    K -->|no| N[404 Not a link of this item]
```

| Step | Decision | Code | Checks |
|---|---|---|---|
| The page | brand, buttons, levels, recall banner, brand owner, JSON-LD; logged as a follow-up (`page`) | `landing.render_page()`, `landing.group_links()` | `landing`: a scan of a record whose default is its page: 307 to the page · `landing`: logged as a follow-up: form landing, outcome page · `structured_data`: identified by the request's Digital Link URI |
| A click | the link looked up again in the record by level, position and type; 302 to it, logged as `click`; anything else 404 | `landing.click()`, `landing.page_levels()` | `landing`: logged: form landing, outcome click · `landing`: /_click refuses another type than the link's: 404, nothing logged as a click |
| A logo | the brand's logo uploaded in the portal, served by the resolver | `landing.logo()` | `landing`: its logo, served by the resolver with the logo's version |

## 12. The request log's outcomes

Each request's event carries one outcome, given by `request_log.outcome()` from the answer's status and what the
routes noted ([ADR 0006](adr/0006-resolver-request-log.md)).

| Outcome | When | Checks |
|---|---|---|
| `redirect` | a 307 to a link of a record | `request_log`: a redirect is answered as before |
| `choice` | a 300 | `request_log`: several links, none decided: 300 'choice' |
| `linkset` | a 200: the linkset, or the item's page of a browser asking for it | `request_log`: status and outcome |
| `compressed` | `?compress` answered | `request_log`: ?compress: 'compressed' |
| `unknown` | a 404 with no record that applies (or a domain that does not answer for the key) | `request_log`: an unregistered code: 404 'unknown' |
| `noLink` | a 404: no link of the type asked at any level | `request_log`: a link type the record does not have: 404 'noLink' |
| `withheld` | a 404 of the strict mode | `strict_resolver`: the request log: outcome withheld |
| `invalid` | a 400 | `request_log`: a request the syntax check refuses: 400 'invalid' |
| `error` | a 5xx | `forwarding_resolver`: the request log: outcome error, not unknown nor fallback |
| `page` | the item's page reached as a record's default target | `landing`: logged as a follow-up: form landing, outcome page |
| `click` | a button of the item's page | `landing`: logged: form landing, outcome click |
| `forwarded` | a 307 by a forwarding rule | `forwarding_resolver`: a prefix rule: every key of the prefix sent |
| `fallback` | a 307 to the resolver of last resort | `forwarding_resolver`: the request log: outcome fallback, the destination's host |
