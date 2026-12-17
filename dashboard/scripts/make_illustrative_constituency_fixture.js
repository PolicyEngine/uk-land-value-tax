// Run bun scripts/make_illustrative_constituency_fixture.js from dashboard/.
// All figures, intervals and publication decisions are synthetic. The digit
// patterns depend only on the position of a place in a sorted list.

import { createHash } from "node:crypto";
import { createWriteStream, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { GB_CODE, GB_NAME, isNorthernIreland, REGION_NAMES } from "../src/lib/constituency/regions.js";

const SYNTHETIC = "Synthetic illustrative fixture";
const GROUPS = [
  { name: "lower", tenths: [1, 2, 3] },
  { name: "middle", tenths: [4, 5, 6, 7] },
  { name: "upper", tenths: [8, 9, 10] },
];
const SCENARIOS = ["council_tax_swap", "council_tax_sdlt_swap"].map((reform, i) => {
  const replaces = i ? ["council_tax", "stamp_duty"] : ["council_tax"];
  return {
    reform,
    label: i ? "Replace council tax and residential stamp duty land tax" : "Replace council tax",
    lvt_rate: i ? 0.022 : 0.011,
    replaces,
    year: 2026,
    components: [...replaces, "land_value_tax", "other"].map((part) => `${reform}.${part}`),
  };
});

export function illustrativeMeta(results_sha256) {
  return {
    schema_version: "2",
    illustrative: true,
    results_sha256,
    built_at: "2026-12-15T00:00:00Z",
    microcosm_release: SYNTHETIC,
    engine: { policyengine: SYNTHETIC, policyengine_uk: SYNTHETIC },
    land_dataset_commit: SYNTHETIC,
    disclosure: { min_sources: 10, max_top_share: 0.5, min_rest_share: 0.1, noise: false, interval: 0.9 },
    scenarios: SCENARIOS,
  };
}

function quote(text) {
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

function change(value, divisor = 1, exactZero = false) {
  if (exactZero) return [0, 0, 0, "no_change"];
  const direction = value > 0 ? "gain" : value < 0 ? "loss" : "too_close_to_call";
  return [value / divisor, (value - 22) / divisor, (value + 22) / divisor, direction];
}

function share(percent) {
  const width = percent === 0 || percent === 100 ? 0 : percent === 1 ? 1 : 11;
  return [percent / 100, (percent - width) / 100, (percent + width) / 100, ""];
}

function* figures(level, code, name, index, scenarioIndex, grouped = false) {
  const { reform, year, components } = SCENARIOS[scenarioIndex];
  const seat = level.startsWith("constituency");
  const seed = index + scenarioIndex * 3;
  const step = (seed % 7) - 3;
  const exactZero = step === 0 && seed % 2 === 1;
  const tier = seat && seed % (grouped ? 5 : 41) === (grouped ? 0 : 7)
    ? "withheld"
    : seat && seed % (grouped ? 3 : 11) === 2 ? "approximate" : "reported";

  function row(outcome, figures, status = tier, part = reform) {
    const band = status === "approximate" ? "10–29" : exactZero && !figures[0] ? "<10" : "30+";
    const fields = status === "withheld"
      ? ["", "", "", "", status, "disclosure_control", ""]
      : [...figures, status, status === "approximate" ? "thin_support" : "", band];
    return [level, code, part, year, outcome, ...fields, "False", "direct", quote(name)].join(",") + "\n";
  }

  yield row("average_change", change(111 * step, 1, exactZero));
  if (!grouped) yield row("relative_change", change(111 * step, 10000, exactZero));

  // Allow one share to remain visible when the other and its complement
  // are withheld. In every full set the three shares sum to one.
  const shares = seat && seed % 37 === 5 ? "withheld" : tier;
  const gaining = 11 * (4 + step);
  yield row("share_gaining", share(exactZero ? 0 : gaining));
  yield row("share_losing", share(exactZero ? 0 : 99 - gaining), shares);
  if (grouped) return;
  yield row("share_no_change", share(exactZero ? 100 : 1), shares);

  // Some published totals have two missing parts. Elsewhere, independent
  // rounding of the last part leaves a small difference from the total.
  const hideParts = seat && seed % 29 === 0;
  const parts = {
    council_tax: 444,
    stamp_duty: 111,
    land_value_tax: -111 * (5 + scenarioIndex - step),
    other: seed % 13 === 4 ? 110 : 111,
  };
  for (const part of components) {
    const key = part.split(".")[1];
    const hidden = hideParts && (key === "council_tax" || key === "other");
    yield row("average_change", change(parts[key]), hidden ? "withheld" : tier, part);
  }
}

function* area(level, code, name, index) {
  for (const scenario of SCENARIOS.keys()) {
    yield* figures(level, code, name, index, scenario);
    for (const [offset, metric] of ["income", "wealth"].entries()) {
      const groupLevel = `${level}_by_${metric}`;
      const national = level === "national";
      for (const [i, { name: group, tenths }] of GROUPS.entries()) {
        // Exercise the fallback for an absent cell as well as a withheld one.
        if (level === "constituency" && index === 1 && metric === "wealth" && group === "upper") continue;
        const grouped = national ? `${groupLevel}_group` : groupLevel;
        // Keep the national groups symmetric about the Great Britain value. Each
        // constituent tenth has its group's figures in this illustration.
        const seed = national ? index + (offset ? 1 - i : i - 1) : index + i + offset;
        yield* figures(grouped, `${code}|${group}`, name, seed, scenario, true);
        if (national) {
          for (const tenth of tenths) {
            yield* figures(groupLevel, `${code}|${tenth}`, name, seed, scenario, true);
          }
        }
      }
    }
  }
}

export function* illustrativeCsv(geojson) {
  yield "level,area_code,reform,year,outcome,value,lo,hi,direction,tier,reason,support_band,noise,estimator,area_name\n";
  const seats = geojson.features.map(({ properties }) => properties).sort((a, b) => a.code.localeCompare(b.code));
  // Keep each place's original index so the examples stay stable.
  for (const [i, { code, name }] of seats.entries()) {
    if (!isNorthernIreland(code)) yield* area("constituency", code, name, i);
  }
  for (const [i, [code, name]] of Object.entries(REGION_NAMES).entries()) {
    if (!isNorthernIreland(code)) yield* area("region", code, name, i);
  }
  yield* area("national", GB_CODE, GB_NAME, 5);
}

async function main() {
  const data = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "public", "data");
  const geojson = JSON.parse(readFileSync(path.join(data, "geo", "westminster_2024_buc.geo.json"), "utf8"));
  const target = path.join(data, "constituency");
  mkdirSync(target, { recursive: true });
  const hash = createHash("sha256");
  const csv = Readable.from(illustrativeCsv(geojson));
  csv.on("data", (line) => hash.update(line));
  await pipeline(csv, createWriteStream(path.join(target, "results.csv")));
  const meta = illustrativeMeta(hash.digest("hex"));
  writeFileSync(path.join(target, "results.meta.json"), JSON.stringify(meta, null, 2) + "\n");
}

if (import.meta.main) await main();
