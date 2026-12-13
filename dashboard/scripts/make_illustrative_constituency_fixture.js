// Write the illustrative constituency results file the map ships with.
//
// Usage:
//   bun scripts/make_illustrative_constituency_fixture.js
//
// Every figure is synthetic: a fixed sawtooth pattern over the constituencies
// in code order, with no link to any model, survey or administrative source.
// Each figure repeats one digit (11,111 households, £1,111, £111,111, 22%) so
// a screenshot or the raw JSON cannot pass for results. The file sets
// "illustrative": true, so the page shows an "Illustrative data" banner over
// it, and the scenario claims no revenue neutrality.

import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SYNTHETIC = "none: synthetic illustrative fixture";
export const FIXTURE_BUILT_AT = "2026-12-13T00:00:00Z";
const WITHHELD_REASONS = ["floor", "differencing", "partner"];

export function isSyntheticWithheld(index) {
  return index % 41 === 7;
}

export function syntheticRow(index, { code, name }) {
  if (isSyntheticWithheld(index)) {
    const reason = WITHHELD_REASONS[Math.floor(index / 41) % WITHHELD_REASONS.length];
    return {
      code,
      name,
      households: null,
      mean_net_change_gbp: null,
      share_better_off: null,
      share_worse_off: null,
      mean_lvt_gbp: null,
      mean_council_tax_gbp: null,
      mean_land_value_gbp: null,
      withheld: true,
      withheld_reason: reason,
    };
  }
  return {
    code,
    name,
    households: 11111 * (1 + (index % 9)),
    mean_net_change_gbp: 111 * (((index * 8) % 19) - 9),
    share_better_off: (11 * ((index * 3) % 5)) / 100,
    share_worse_off: (11 * ((index * 2 + 4) % 5)) / 100,
    mean_lvt_gbp: 1111 * (1 + ((index * 4) % 9)),
    mean_council_tax_gbp: 1111 * (1 + ((index * 5 + 2) % 9)),
    mean_land_value_gbp: 111111 * (1 + ((index * 2) % 9)),
    withheld: false,
    withheld_reason: null,
  };
}

export function buildIllustrativeFixture(geojson) {
  const constituencies = geojson.features
    .map((feature) => ({ code: feature.properties.code, name: feature.properties.name }))
    .sort((a, b) => a.code.localeCompare(b.code));
  const rows = constituencies.map((constituency, index) => syntheticRow(index, constituency));
  const withheldByReason = Object.fromEntries(
    WITHHELD_REASONS.map((reason) => [
      reason,
      rows.filter((row) => row.withheld_reason === reason).length,
    ]),
  );

  return {
    schema_version: "1",
    illustrative: true,
    provenance: {
      microcosm_release: SYNTHETIC,
      engine: { policyengine: SYNTHETIC, policyengine_uk: SYNTHETIC },
      land_dataset_commit: SYNTHETIC,
      built_at: FIXTURE_BUILT_AT,
      generator: "dashboard/scripts/make_illustrative_constituency_fixture.js",
      disclosure: {
        rule_version: "illustrative",
        withheld_by_reason: withheldByReason,
      },
    },
    scenario: {
      id: "illustrative-synthetic-fixture",
      label: "Illustrative synthetic data, not model results",
      lvt_rate: 0.01,
      revenue_neutral: false,
      replaces: ["council_tax"],
      year: 2026,
    },
    geography: "westminster_2024",
    rows,
  };
}

export function serialiseFixture(fixture) {
  return `${JSON.stringify(fixture, null, 2)}\n`;
}

function main() {
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  const dataDir = path.join(scriptDir, "..", "public", "data");
  const geojson = JSON.parse(
    readFileSync(path.join(dataDir, "geo", "westminster_2024_buc.geo.json"), "utf8"),
  );
  const fixture = buildIllustrativeFixture(geojson);
  const target = path.join(dataDir, "constituency_results.json");
  writeFileSync(target, serialiseFixture(fixture));
  const withheld = fixture.rows.filter((row) => row.withheld).length;
  console.log(`Wrote ${fixture.rows.length} illustrative rows (${withheld} withheld) to ${target}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
