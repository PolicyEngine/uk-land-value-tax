import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { REGION_NAMES, regionFor } from "../src/lib/constituency/regions.js";
import regions from "../src/lib/constituency/westminster_2024_regions.json";

test("every July 2024 boundary has a lookup entry and the lookup covers all 12 regions", () => {
  const geometry = new URL("../public/data/geo/westminster_2024_buc.geo.json", import.meta.url);
  const codes = JSON.parse(readFileSync(geometry, "utf8")).features.map((f) => f.properties.code);
  expect(Object.keys(regions).sort()).toEqual(codes.sort());
  expect(Object.keys(REGION_NAMES)).toHaveLength(12);
  expect(new Set(codes.map(regionFor))).toEqual(new Set(Object.keys(REGION_NAMES)));
});

test("the region lookup uses the disclosure layer’s GSS codes", () => {
  expect(regionFor("E14001063")).toBe("E12000008"); // Aldershot
  expect(regionFor("E14001077")).toBe("E12000006"); // Basildon and Billericay
  expect(regionFor("N05000001")).toBe("N92000002"); // Belfast East
  expect(regionFor("S14000021")).toBe("S92000003"); // East Renfrewshire
  expect(regionFor("W07000081")).toBe("W92000004"); // Aberafan Maesteg
  expect(regionFor("E14000000")).toBeUndefined();
});
