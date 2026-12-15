"""
The documents kept in step with the software (backlog item 9.11, Documentation/adr/0016-documentation-and-feature-
inventory.md): every feature of Documentation/features.md cites at least one check, each reference names a program of
the inventory and words found in one of its checks (Documentation/test-inventory.json, generated from a run of the
tests by dev-tests/docs/inventory.py); every test program is in the inventory, the developer guide (section 13, with the
inventory's count) and dev-tests/README.md; the API reference is what portal/openapi.json gives; the documentation index
names every manual and record; the map of the resolution flow cites functions that exist and checks of the inventory,
and names every route and outcome; and every relative link of the documents leads to a file that exists.

  python dev-tests/docs/test_docs.py
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
DOCS = os.path.join(REPO, "Documentation")
sys.path.insert(0, os.path.join(REPO, "dev-tests"))

import test_programs  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def read(*parts):
    return open(os.path.join(REPO, *parts), encoding="utf-8").read()


inventory = json.loads(read("Documentation", "test-inventory.json"))["programs"]
programs = {p.name: p for p in test_programs.PROGRAMS} | {"docs": None}

# ------------------------------------------------------------------------------------------------ features and checks
REFERENCE = re.compile(r"`([a-z0-9_]+)`(?::\s*([^·|]+))?")
rows, header = [], None
for line in read("Documentation", "features.md").splitlines():
    if not line.startswith("|"):
        header = None
        continue
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if cells[0] == "Feature":
        header = cells
        continue
    if header and not set(line.replace("|", "").strip()) <= set("-: "):
        rows.append(dict(zip(header, cells)))
check(f"features.md: every table has a Checks column ({len(rows)} features)",
      len(rows) > 150 and all("Checks" in r for r in rows), [r.get("Feature") for r in rows if "Checks" not in r][:5])
without = [r["Feature"] for r in rows if not REFERENCE.search(r.get("Checks", ""))]
check("…every feature cites at least one check", not without, without[:10])
unknown, unmatched, references = [], [], 0
for r in rows:
    for program, words in REFERENCE.findall(r.get("Checks", "")):
        references += 1
        if program not in inventory:
            unknown.append((r["Feature"], program))
            continue
        words = words.strip().lower()
        if words and not any(words in c.lower() for c in inventory[program]["checks"]) \
                and not inventory[program].get("ciOnly"):
            unmatched.append((r["Feature"], program, words))
check(f"…each reference names a program of the inventory ({references} references)", not unknown, unknown[:10])
check("…and words found in one of its checks", not unmatched, unmatched[:10])

# ------------------------------------------------------------------------------------------------ the inventory
missing = sorted(set(programs) - set(inventory))
check(f"every test program is in the inventory ({len(programs)})", not missing, missing)
extra = sorted(set(inventory) - set(programs))
check("…and the inventory holds no program that no longer exists", not extra, extra)
markdown = read("Documentation", "test-inventory.md")
check("…its page lists every program with its count", all(f"<code>{n}</code> — {p['count']} checks" in markdown
                                                          for n, p in inventory.items()))
searches = markdown.split("## Every search and filter", 1)[-1].split("\n## ", 1)[0]
check("…and gathers every search and filter, the search by EPC included", "<code>scan_search</code>" in searches
      and "<code>portal_e2e</code>" in searches and "search by that EPC" in searches, searches[:300])

# ------------------------------------------------------------------------------------------------ developer guide, tests README
guide, readme = read("Documentation", "developer-guide.md"), read("dev-tests", "README.md")
counts = {}
for name, program in programs.items():
    path = program.path if program else "docs/test_docs.py"
    found = re.search(rf"\| `{re.escape(path)}` \| (\d+) \|", guide)
    counts[name] = (path, int(found.group(1)) if found else None)
no_row = sorted(n for n, (_, c) in counts.items() if c is None)
check("developer guide, section 13: a row for every program", not no_row, no_row)
# a file that two programs run (the portal without the engine) is counted by its first program; this program's own
# count is left out (it would depend on itself)
first = {}
for name, (path, _) in counts.items():
    first.setdefault(path, name)
wrong = sorted((n, c, inventory[n]["count"]) for n, (path, c) in counts.items()
               if c is not None and first[path] == n and n in inventory and not inventory[n].get("ciOnly")
               and n != "docs" and c != inventory[n]["count"])
check("…with the inventory's count", not wrong, wrong)
no_line = sorted(n for n, (path, _) in counts.items() if f"`{path}`" not in readme)
check("dev-tests/README.md: a line for every program", not no_line, no_line)

# ------------------------------------------------------------------------------------------------ API reference
run = subprocess.run([sys.executable, os.path.join(REPO, "portal", "tools", "gen_api_reference.py"), "--check"],
                     capture_output=True, text=True)
check("the API reference is what portal/openapi.json gives (gen_api_reference.py --check)", run.returncode == 0,
      run.stderr[-300:])

# ------------------------------------------------------------------------------------------------ the index
index = read("Documentation", "README.md")
manuals = ["portal-user-guide.md", "extensions/README.md", "developer-guide.md", "api-reference.md", "features.md",
           "test-inventory.md", "history.md", "conformance-review.md", "translation-glossary.md",
           "extensions/CHANGELOG.md", "resolution-flow.md"]
absent = [m for m in manuals if f"]({m})" not in index]
check("the documentation index names every manual", not absent, absent)
adrs = sorted(f for f in os.listdir(os.path.join(DOCS, "adr")) if f.endswith(".md"))
absent = [a for a in adrs if f"](adr/{a})" not in index]
check(f"…and every decision record ({len(adrs)})", not absent, absent)

# ------------------------------------------------------------------------------------------------ the resolution flow
# Documentation/resolution-flow.md (ADR 0081): every function it cites exists, every check it cites is in the inventory,
# every route of the resolver and every outcome of its request log is named, and its diagrams are there
flow = read("Documentation", "resolution-flow.md")
SOURCE = os.path.join(REPO, "web_server", "src")
cited = sorted(set(re.findall(r"`(\w+)\.(\w+)\(\)`", flow)))
gone = [f"{m}.{f}()" for m, f in cited if not os.path.exists(os.path.join(SOURCE, m + ".py"))
        or not re.search(rf"^\s*(?:def|class) {re.escape(f)}\b", read("web_server", "src", m + ".py"), re.M)]
check(f"resolution-flow.md: every function it cites exists in its module ({len(cited)} functions)",
      len(cited) > 40 and not gone, gone[:10])
steps, unknown, unmatched = 0, [], []
for line in flow.splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
    if len(cells) < 3 or cells[0] in ("Step", "Route", "Outcome") or set("".join(cells)) <= set("-: "):
        continue
    steps += 1
    for program, words in REFERENCE.findall(cells[-1]):
        if program not in inventory:
            unknown.append((cells[0], program))
        elif words.strip() and not any(words.strip().lower() in c.lower() for c in inventory[program]["checks"]):
            unmatched.append((cells[0], program, words.strip()))
without = [line for line in flow.splitlines() if line.startswith("|") and line.count("|") > 3
           and not REFERENCE.search(line.rsplit("|", 2)[-2]) and not set(line) <= set("|-: ")
           and not line.startswith(("| Step", "| Route", "| Outcome"))]
check(f"…every step cites a check of the inventory, by its program and words ({steps} steps)",
      steps > 50 and not unknown and not unmatched and not without, (unknown + unmatched + without)[:10])
routes = re.findall(r"@web_namespace\.route\('([^']+)'\)", read("web_server", "src", "web_namespace.py"))
missing = [r for r in routes if f"`{r}`" not in flow and f"`{r.split('<')[0]}" not in flow]
check(f"…every route of the resolver ({len(routes)})", len(routes) >= 8 and not missing, missing)
body = read("web_server", "src", "request_log.py").split("def outcome(", 1)[1].split("\n\n\n", 1)[0]
outcomes = sorted(set(re.findall(r'"([a-zA-Z]+)"', body.split('"""', 2)[-1])) - {"outcome", "compress"})
missing = [o for o in outcomes if f"| `{o}` |" not in flow]
check(f"…every outcome of the request log ({len(outcomes)})", len(outcomes) >= 13 and not missing, missing)
sections = {part.split("\n", 1)[0]: part for part in flow.split("\n## ")[1:]}
branching = ["1. The whole flow", "2. The proxy", "5. Reading the request", "6. Before the records", "7. The record",
             "8. The levels that apply", "9. Choosing the answer", "10. The answer", "11. The item's page"]
undrawn = [title for title in branching if "```mermaid" not in sections.get(title, "")]
check(f"…and a diagram in each stage that branches ({len(branching)})", not undrawn, undrawn)

# ------------------------------------------------------------------------------------------------ the README's badges
# The GS1 Barcode Syntax Engine's release pinned for every service (docker-compose.yml) and the GS1 Barcode Syntax
# Dictionary and Tests it carries (portal/gs1_dictionary.json, generated from that release): the README's badges and its
# sentence name the same, so that an update of the engine cannot leave them behind.
engine = re.search(r'x-gs1-syntax-engine: &gs1-syntax-engine "([^"]+)"', read("docker-compose.yml")).group(1)
dictionary = json.loads(read("portal", "gs1_dictionary.json"))
readme_text = read("README.md")
shield = lambda text: text.replace("-", "--").replace(" ", "%20")       # noqa: E731
badges = {f"GS1 Barcode Syntax Engine {engine}": f"badge/{shield('GS1 Barcode Syntax Engine')}-{shield(engine)}-",
          f"GS1 Barcode Syntax Dictionary {dictionary['dictionary']}":
              f"badge/{shield('GS1 Barcode Syntax Dictionary')}-{shield(dictionary['dictionary'])}-",
          f"GS1 Barcode Syntax Tests {dictionary['dictionary']}":
              f"badge/{shield('GS1 Barcode Syntax Tests')}-{shield(dictionary['dictionary'])}-"}
wrong = [alt for alt, url in badges.items() if f"![{alt}](https://img.shields.io/{url}" not in readme_text]
check(f"README: the badges of the GS1 Barcode Syntax Engine {engine} and its Dictionary and Tests "
      f"{dictionary['dictionary']}, as pinned", dictionary["release"] == engine and not wrong, wrong)
check("README: …and its sentence names the same releases", f"release **{engine}**" in readme_text
      and f"release **{dictionary['dictionary']}**" in readme_text)

# ------------------------------------------------------------------------------------------------ links
LINK = re.compile(r"\]\(([^)\s]+)\)")
broken = []
files = [os.path.join(REPO, "README.md"), os.path.join(REPO, "dev-tests", "README.md")]
for folder, _, names in os.walk(DOCS):
    files += [os.path.join(folder, n) for n in names if n.endswith(".md")]
for path in files:
    text = re.sub(r"```.*?```", "", open(path, encoding="utf-8").read(), flags=re.S)
    for target in LINK.findall(text):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue
        local = target.split("#", 1)[0]
        if local and not os.path.exists(os.path.normpath(os.path.join(os.path.dirname(path), local))):
            broken.append((os.path.relpath(path, REPO), target))
check(f"every relative link of the documents leads to a file ({len(files)} documents)", not broken, broken[:10])

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
