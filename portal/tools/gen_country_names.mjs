// The names of the ISO 3166-1 alpha-2 countries in the twelve languages of the interface, for the block "About the
// brand owner" of the resolver's item's page (Documentation/adr/0079-organisation-details.md §5): the codes of
// portal/static/iso3166.json, the names from the Unicode CLDR through Node.js's Intl.DisplayNames.
//
//   node portal/tools/gen_country_names.mjs        writes web_server/src/country_names.json
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const REPO = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const LANGUAGES = ["pt-BR", "en-GB", "es", "fr", "de", "it", "tr", "zh-Hans", "ja", "ko", "hi", "ar"];
const codes = Object.keys(JSON.parse(readFileSync(join(REPO, "portal", "static", "iso3166.json"), "utf8"))).sort();
const names = {};
for (const language of LANGUAGES) {
  const display = new Intl.DisplayNames([language], { type: "region", fallback: "code" });
  names[language] = Object.fromEntries(codes.map(code => [code, display.of(code)]));
}
writeFileSync(join(REPO, "web_server", "src", "country_names.json"), JSON.stringify(names, null, 1) + "\n");
console.log(`${codes.length} countries in ${LANGUAGES.length} languages`);
