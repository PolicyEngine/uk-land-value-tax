import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import path from "node:path";
import {
  checkContractShape,
  isIllustrative,
  validateAgainstSchema,
} from "../src/lib/constituency/contract.js";
import {
  buildIllustrativeFixture,
  serialiseFixture,
} from "../scripts/make_illustrative_constituency_fixture.js";
import { NUMERIC_FIELDS } from "../src/lib/constituency/measures.js";

const ROOT = path.resolve(import.meta.dir, "..");
const schema = JSON.parse(
  readFileSync(path.join(ROOT, "..", "schemas/constituency_results.v1.json"), "utf8"),
);
const fixtureText = readFileSync(path.join(ROOT, "public/data/constituency_results.json"), "utf8");
const fixture = JSON.parse(fixtureText);
const geojson = JSON.parse(
  readFileSync(path.join(ROOT, "public/data/geo/westminster_2024_buc.geo.json"), "utf8"),
);

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

describe("shipped illustrative fixture", () => {
  test("validates against schemas/constituency_results.v1.json", () => {
    expect(validateAgainstSchema(fixture, schema)).toEqual([]);
  });

  test("passes the page's own shape check", () => {
    expect(checkContractShape(fixture)).toEqual([]);
  });

  test("is marked illustrative and says so in its scenario", () => {
    expect(fixture.illustrative).toBe(true);
    expect(isIllustrative(fixture)).toBe(true);
    expect(fixture.scenario.id).toContain("illustrative");
    expect(fixture.scenario.label).toMatch(/illustrative/i);
    expect(fixture.provenance.microcosm_release).toMatch(/synthetic/);
  });

  test("is exactly what the generator writes", () => {
    expect(serialiseFixture(buildIllustrativeFixture(geojson))).toBe(fixtureText);
  });

  test("has one row for every constituency in the boundary file", () => {
    const geometryCodes = geojson.features.map((feature) => feature.properties.code).sort();
    expect(fixture.rows.map((row) => row.code).sort()).toEqual(geometryCodes);
  });

  test("withheld rows null every figure and give a reason", () => {
    const withheld = fixture.rows.filter((row) => row.withheld);
    expect(withheld.length).toBeGreaterThan(0);
    for (const row of withheld) {
      expect(["floor", "differencing", "partner"]).toContain(row.withheld_reason);
      for (const field of NUMERIC_FIELDS) {
        expect(row[field]).toBeNull();
      }
    }
    for (const row of fixture.rows.filter((r) => !r.withheld)) {
      expect(row.withheld_reason).toBeNull();
    }
  });

  test("spreads each synthetic measure over several values", () => {
    const live = fixture.rows.filter((row) => !row.withheld);
    const distinct = (field) => new Set(live.map((row) => row[field])).size;
    expect(distinct("mean_net_change_gbp")).toBe(19);
    expect(distinct("share_better_off")).toBe(5);
    expect(distinct("share_worse_off")).toBe(5);
    expect(distinct("mean_lvt_gbp")).toBe(9);
    expect(distinct("mean_land_value_gbp")).toBe(9);
    expect(distinct("households")).toBe(9);
  });

  test("uses figures that repeat one digit, so they cannot pass for results", () => {
    const repeatsOneDigit = (value) => /^(\d)\1*$/.test(String(Math.abs(value)));
    for (const row of fixture.rows.filter((r) => !r.withheld)) {
      for (const field of [
        "households",
        "mean_net_change_gbp",
        "mean_lvt_gbp",
        "mean_council_tax_gbp",
        "mean_land_value_gbp",
      ]) {
        expect(Number.isInteger(row[field])).toBe(true);
        expect(repeatsOneDigit(row[field])).toBe(true);
      }
      for (const field of ["share_better_off", "share_worse_off"]) {
        expect(Math.round(row[field] * 100) % 11).toBe(0);
      }
      expect(row.share_better_off + row.share_worse_off).toBeLessThanOrEqual(1);
    }
  });

  test("claims no revenue neutrality", () => {
    expect(fixture.scenario.revenue_neutral).toBe(false);
  });
});

describe("schema validator", () => {
  const cases = [
    ["a bad constituency code", (d) => { d.rows[0].code = "E15000001"; }, /does not match/],
    ["a share above 1", (d) => { d.rows[1].share_better_off = 1.5; }, /above the maximum/],
    ["an unknown row field", (d) => { d.rows[1].secret = 1; }, /unexpected property/],
    ["a missing required field", (d) => { delete d.provenance; }, /missing required "provenance"/],
    ["an unknown withheld reason", (d) => { d.rows[2].withheld_reason = "other"; }, /not one of/],
    ["the wrong geography", (d) => { d.geography = "westminster_2010"; }, /expected "westminster_2024"/],
    ["a string where a number belongs", (d) => { d.rows[0].households = "many"; }, /expected number or null/],
    ["duplicate replaced taxes", (d) => { d.scenario.replaces = ["council_tax", "council_tax"]; }, /not unique/],
    ["no replaced taxes", (d) => { d.scenario.replaces = []; }, /at least 1/],
    ["a non-integer year", (d) => { d.scenario.year = 2026.5; }, /expected integer/],
  ];
  for (const [label, mutate, message] of cases) {
    test(`rejects ${label}`, () => {
      const data = clone(fixture);
      mutate(data);
      const errors = validateAgainstSchema(data, schema);
      expect(errors.length).toBeGreaterThan(0);
      expect(errors.join("\n")).toMatch(message);
    });
  }

  test("throws on a schema keyword it does not implement", () => {
    expect(() => validateAgainstSchema({}, { type: "object", oneOf: [] })).toThrow(/oneOf/);
  });
});

describe("page shape check", () => {
  test("rejects a file that is not a constituency results file", () => {
    expect(checkContractShape([])).not.toEqual([]);
    expect(checkContractShape({ ...fixture, schema_version: "2" }).join()).toMatch(/schema_version/);
    expect(checkContractShape({ ...fixture, rows: [{ code: "x", name: "y" }] }).join()).toMatch(/row 0/);
  });

  test("treats only a literal true as illustrative", () => {
    expect(isIllustrative({ illustrative: false })).toBe(false);
    expect(isIllustrative({ illustrative: "true" })).toBe(false);
    expect(isIllustrative(null)).toBe(false);
  });
});
