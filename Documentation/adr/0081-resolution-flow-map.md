# ADR 0081 — A map of the resolution flow

| | |
|---|---|
| Status | **Delivered** (14 December 2026): decided, and the one delivery of §7 made on the same day (`9b7d7d7`); no screen, so no mock-ups |
| Backlog item | 12.4, *A map of the resolution flow*; 12.5 (a graphic map of a record's answers in the portal) builds on it |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) **one document**, `Documentation/resolution-flow.md`, in English, follows every kind of request through the resolver — from the proxy to the answer — stage by stage; (2) its **diagrams are Mermaid** flowcharts written in the Markdown, which GitHub draws, kept as text beside the prose they illustrate; (3) **each step is a table row** that says what is decided, the code that decides it (`module.function()`) and the checks that prove it, in the grammar of `features.md` (`` `program`: words of a check ``); (4) the document is **kept in step by the development tests**: `dev-tests/docs/test_docs.py` fails when a cited function no longer exists in its module, a cited check is not in the inventory, a route of the resolver or an outcome of the request log is missing from the document, or a stage that branches has lost its diagram; (5) its scope is the **public resolver** (GET, HEAD, OPTIONS through the proxy); the portal and the data entry API appear only where the proxy sends their paths away; (6) the developer guide's section 4 points to it rather than repeating it. No screen, so no mock-ups. Not taken: pictures (PNG or SVG) of the diagrams (§5); a diagram generated from the code (§5); a page per stage (§5) |
| Related | [ADR 0016](0016-documentation-and-feature-inventory.md) (features and the inventory of checks), [ADR 0022](0022-answering-level.md) (the answering level and the strict mode), [ADR 0028](0028-language-fallback.md) (language and context), [ADR 0077](0077-link-validity-dates.md) (validity dates), [ADR 0078](0078-records-switched-off-and-recalls.md) (switched off, recalls), [ADR 0018](0018-forwarding.md) (forwarding), [ADR 0009](0009-tenant-domains.md) (organisations' domains), [ADR 0006](0006-resolver-request-log.md) (the request log) |

## 1. Context

A request to the resolver passes through the proxy, three pieces of middleware, one of eight routes, up to three
readings of its form (a path, a compressed link, an EPC binary string), the forwarding rules, the organisations'
domains, the strict mode, the record and its levels, validity dates, switched-off records, recalls, the default link,
language, media type and context — and ends in one of a dozen answers (307, 300, 200 as a linkset or the item's page,
400, 404 in four kinds, 503, 500), each logged with its outcome. The decisions are spread over `web_namespace.py`,
`web_logic.py`, `resolution.py`, `domains.py`, `forwarding.py`, `landing.py` and nginx's configuration, and recorded
in more than twenty ADRs. Someone who asks *why did this scan end in a 404?* has no single place that follows the
request; 12.5's map in the portal needs that place first.

## 2. The document

1. **`Documentation/resolution-flow.md`**: a lead, an overview diagram of the whole flow, then one section per stage —
   the proxy, before the routes, the routes, reading the request, before the records, the record, the levels that
   apply, choosing the answer, the answer, the item's page — and a table of the request log's outcomes.
2. **Each stage**: a Mermaid flowchart of its decisions where they branch, and a table with one row per step:
   *Step* (what happens), *Decision* (what it decides and how), *Code* (`` `module.function()` `` of
   `web_server/src/`, or the proxy's file), *Checks* (`` `program`: words of a check ``, as `features.md`).
3. **Every kind of request** the backlog names: any key, with or without batch, serial or other qualifiers, the
   compressed and EPC forms, `linkType`, language, `context`, `Accept`, an organisation's domain, forwarding, the strict
   mode — each reaches a row that says what decides it.
4. **Linked** from the documentation index, the README's documents and the developer guide's section 4.

## 3. Diagrams

Mermaid flowcharts in fenced `mermaid` blocks: GitHub draws them in the page, they change in the same commit as the
text, and a review shows their difference as text. Labels are short; a branch names the answer it leads to (`307`,
`404 unknown`).

## 4. Kept in step

`dev-tests/docs/test_docs.py` gains a section for the document:

1. every `` `module.function()` `` cited exists as a `def` or `class` of `web_server/src/<module>.py` (a renamed or
   removed function fails the program);
2. every check cited names a program of the inventory and words found in one of its checks (as for `features.md`);
3. every route of `web_namespace.py` and every outcome that `request_log.outcome()` can give is named in the document;
4. each stage that branches (nine of the twelve sections) holds its diagram.

A change to the resolver that adds a route, an outcome or renames a function therefore changes the map in the same
delivery.

## 5. Not taken

- **Pictures of the diagrams** (PNG, SVG): they must be regenerated by hand and drift from the text unseen.
- **A diagram generated from the code**: the decisions are conditions inside functions, not a structure a tool can
  read; a generated graph of calls would show who calls whom, not why a request ends where it does.
- **A page per stage**: the flow is read from top to bottom; one page keeps it whole and searchable.

## 6. Languages

The document is technical, in British English, as the developer guide.

## 7. Delivery

One delivery: the ADR, `Documentation/resolution-flow.md`, the docs test's new section and its mutations, the links
from the index, the README and the developer guide, the CHANGELOG, `features.md` (a row for the map), the history and
the inventory.

## 8. Consequences

- *Why did this request end here?* is answered by following one page, which names the code and the checks of each
  step.
- 12.5 can draw a record's answers in the portal from the stages and outcomes the map names.
- A change to the flow that forgets the map fails the development tests.

## 9. Residuals

- The tests check that what the map cites exists, not that its prose describes the code rightly: a condition changed
  inside a function the map cites passes unseen until someone reads the map again; the checks it cites prove the
  behaviour it describes, and fail when the behaviour changes.
- The tests do not parse the diagrams: a Mermaid syntax error shows as an error box on GitHub. The nine diagrams were
  drawn with Mermaid 11.4.1 in Chromium when they were written; a label with `/`, `;` or brackets is quoted.
