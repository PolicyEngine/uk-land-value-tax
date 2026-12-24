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
const TENURES = ["owner_outright", "owner_mortgage", "private_rent", "social_rent"];
const AGES = ["under_35", "35_to_49", "50_to_64", "65_to_74", "75_and_over"];
const SCENARIOS = ["council_tax_swap", "council_tax_sdlt_swap"].map((reform, i) => ({
  reform,
  label: `Land value tax replaces council tax${i ? " and residential stamp duty land tax" : ""}`,
  lvt_rate: i ? 0.022 : 0.011,
  replaces: i ? ["council_tax", "stamp_duty_land_tax"] : ["council_tax"],
  revenue_neutral: true,
  year: 2026,
}));

export function illustrativeMeta(results_sha256) {
  return {
    schema_version: "3",
    illustrative: true,
    notice: "Invented data. These figures are made up and are not estimates for any place.",
    results_sha256,
    built_at: "2026-12-15T00:00:00Z",
    microcosm_release: SYNTHETIC,
    engine: { policyengine: SYNTHETIC, policyengine_uk: SYNTHETIC },
    land_dataset_commit: SYNTHETIC,
    northern_ireland: "exclude",
    land_variable: SYNTHETIC,
    home_land_factor: 1,
    company_land_share: 0.11,
    supplied_home_land_share: 0.55,
    disclosure: { min_sources: 10, max_top_share: 0.5, min_rest_share: 0.1, noise: false, interval: 0.9, change_tolerance: 1 },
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
  const width = Math.min(11, percent, 100 - percent);
  return [percent / 100, (percent - width) / 100, (percent + width) / 100, ""];
}

// Each step moves the average change by £111 and the share gaining by 11
// percentage points. The three shares always sum to one.
function* rows(level, code, name, scenario, step, options = {}) {
  const { tier = "reported", averages = tier, losing = tier, exactZero = false } = options;
  const { reform, year } = scenario;

  function row(outcome, figures, status) {
    const band = status === "approximate" ? "10–29" : exactZero && !figures[0] ? "<10" : "30+";
    const fields = status === "withheld"
      ? ["", "", "", "", status, "disclosure_control", ""]
      : [...figures, status, status === "approximate" ? "thin_support" : "", band];
    return [level, code, reform, year, outcome, ...fields, "False", "direct", quote(name)].join(",") + "\n";
  }

  const gaining = 11 * (4 + step);
  yield row("average_change", change(111 * step, 1, exactZero), averages);
  yield row("relative_change", change(111 * step, 10000, exactZero), averages);
  yield row("share_gaining", share(exactZero ? 0 : gaining), tier);
  yield row("share_losing", share(exactZero ? 0 : 99 - gaining), losing);
  yield row("share_no_change", share(exactZero ? 100 : 1), losing);
}

function* constituency(code, name, index) {
  for (const [i, scenario] of SCENARIOS.entries()) {
    const seed = index + i * 3;
    const step = (seed % 7) - 3;
    const tier = seed % 41 === 7 ? "withheld" : seed % 11 === 2 ? "approximate" : "reported";
    yield* rows("constituency", code, name, scenario, step, {
      tier,
      // Allow one share to remain visible when the other and its complement
      // are withheld.
      losing: seed % 37 === 5 ? "withheld" : tier,
      exactZero: step === 0 && seed % 2 === 1,
    });
  }
}

// Groups run evenly either side of their region's value.
function* region(code, name, index) {
  for (const [i, scenario] of SCENARIOS.entries()) {
    const step = ((index + i * 3) % 7) - 3;
    yield* rows("region", code, name, scenario, step);
    for (const [metric, sign] of [["income", 1], ["wealth", -1]]) {
      for (const [j, { name: group }] of GROUPS.entries()) {
        // Withhold two groups in two regions, so no total gives one away.
        const hidden = ["E12000001", "W92000004"].includes(code) && group !== "upper";
        yield* rows(`region_by_${metric}`, `${code}|${group}`, name, scenario, step + sign * (j - 1), {
          tier: hidden ? "withheld" : "reported",
        });
      }
    }
  }
}

// Great Britain's average change is zero by design, and the publisher always
// withholds it. The groups run evenly either side of zero.
function* national() {
  for (const scenario of SCENARIOS) {
    yield* rows("national", GB_CODE, GB_NAME, scenario, 0, { averages: "withheld" });
    for (const [metric, sign] of [["income", 1], ["wealth", -1]]) {
      const level = `national_by_${metric}`;
      for (const [i, { name: group, tenths }] of GROUPS.entries()) {
        const step = sign * (i - 1);
        yield* rows(`${level}_group`, `${GB_CODE}|${group}`, GB_NAME, scenario, step);
        // Each tenth has its group's figures in this illustration.
        for (const tenth of tenths) yield* rows(level, `${GB_CODE}|${tenth}`, GB_NAME, scenario, step);
      }
    }
    for (const [i, tenure] of TENURES.entries()) {
      yield* rows("national_by_tenure", `${GB_CODE}|${tenure}`, GB_NAME, scenario, [-1, 0, 0, 1][i]);
    }
    for (const [i, age] of AGES.entries()) {
      yield* rows("national_by_age", `${GB_CODE}|${age}`, GB_NAME, scenario, 2 - i);
    }
  }
}

export function* illustrativeCsv(geojson) {
  yield "level,area_code,reform,year,outcome,value,lo,hi,direction,tier,reason,support_band,noise,estimator,area_name\n";
  const seats = geojson.features.map(({ properties }) => properties).sort((a, b) => a.code.localeCompare(b.code));
  // Keep each place's original index so the examples stay stable.
  for (const [i, { code, name }] of seats.entries()) {
    if (!isNorthernIreland(code)) yield* constituency(code, name, i);
  }
  for (const [i, [code, name]] of Object.entries(REGION_NAMES).entries()) {
    if (!isNorthernIreland(code)) yield* region(code, name, i);
  }
  yield* national();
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
