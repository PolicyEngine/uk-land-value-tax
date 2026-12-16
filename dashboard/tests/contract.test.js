import { describe, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { readResults, UK_CODE } from "../src/lib/constituency/contract";
import { readCsv } from "../src/lib/constituency/csv";
import { illustrativeCsv, illustrativeMeta } from "../scripts/make_illustrative_constituency_fixture";
import { csvPath, first, geojson, meta, results } from "./fixtures/illustrativeResults";

describe("CSV records", () => {
  test("handles quotes, commas, empty fields and newlines across chunk boundaries", async () => {
    const rows = [];
    const csv = 'name,blank,end\r\n"North, ""West""",,\r\n"two\nlines",,last';
    await readCsv([...csv], (fields) => rows.push(fields));
    expect(rows).toEqual([
      ["name", "blank", "end"],
      ['North, "West"', "", ""],
      ["two\nlines", "", "last"],
    ]);
  });

  test.each(['a,"unclosed', 'a,b"c', 'a,"b"c'])("rejects malformed quotes in %s", async (csv) => {
    await expect(readCsv([csv], () => {})).rejects.toThrow(/quote/);
  });
});

describe("illustrative v2 files", () => {
  test("the CSV digest matches the metadata and the generator reproduces both files", async () => {
    const actual = createHash("sha256");
    for await (const bytes of createReadStream(csvPath)) actual.update(bytes);
    expect(actual.digest("hex")).toBe(meta.results_sha256);
    const generated = createHash("sha256");
    for (const line of illustrativeCsv(geojson)) generated.update(line);
    expect(illustrativeMeta(generated.digest("hex"))).toEqual(meta);
    expect(meta.illustrative).toBe(true);
    expect(meta.microcosm_release).toMatch(/synthetic/i);
    expect(meta.schema_version).toBe("2");
  });

  test("both scenarios cover all boundaries, regions, components, groups and UK tenths", () => {
    const codes = geojson.features.map((feature) => feature.properties.code).sort();
    expect(codes).toHaveLength(650);
    expect(meta.scenarios).toHaveLength(2);
    for (const { reform, components } of meta.scenarios) {
      const levels = results.byReform.get(reform);
      for (const id of [reform, ...components]) {
        const base = results.byReform.get(id);
        expect([...base.constituency.keys()].sort()).toEqual(codes);
        expect(base.region.size).toBe(12);
        expect(base.national.get(UK_CODE).average_change).toBeDefined();
      }
      for (const kind of ["income", "wealth"]) {
        expect(levels[`constituency_by_${kind}`].size).toBeGreaterThan(1900);
        expect(levels[`region_by_${kind}`].size).toBe(36);
        expect(levels[`national_by_${kind}_group`].size).toBe(3);
        expect(levels[`national_by_${kind}`].size).toBe(10);
      }
    }
  });

  test("uses repeated digits and covers all tiers and directions", () => {
    const figures = [...first.constituency.values()].map((area) => area.average_change);
    expect(new Set(figures.map((f) => f.tier))).toEqual(new Set(["reported", "approximate", "withheld"]));
    const visible = figures.filter((f) => f.tier !== "withheld");
    expect(visible.every((f) => /^(\d)\1*$/.test(String(Math.abs(f.value))))).toBe(true);
    expect(new Set(visible.map((f) => f.direction))).toEqual(new Set(["gain", "loss", "no_change", "too_close_to_call"]));
    expect(figures.find((f) => f.tier === "withheld")).toEqual({ tier: "withheld" });
  });
});

// Use the small, complete single-seat release for mutations. Include the
// regional and national rows, so errors cannot be masked by missing data.
const small = { features: geojson.features.slice(0, 1) };
const lines = [...illustrativeCsv(small)];
const names = lines[0].trim().split(",");
const withheld = lines.findIndex((line) => line.includes(",withheld,"));
function change(values, index = 1) {
  const copy = [...lines];
  const fields = copy[index].trimEnd().split(",");
  for (const [key, value] of Object.entries(values)) fields[names.indexOf(key)] = value;
  copy[index] = fields.join(",") + "\n";
  return copy;
}

describe("published reader", () => {
  test("can omit all group levels and include total change", async () => {
    const main = lines.filter((line) => !line.includes("_by_"));
    main.push(lines[1].replace("average_change", "total_change"));
    const data = await readResults(meta, small, main);
    const levels = data.byReform.get(meta.scenarios[0].reform);
    expect(levels.constituency_by_income).toBeUndefined();
    expect(levels.constituency.get("E14001063").total_change).toBeDefined();
  });

  test.each([
    ["wrong version", { schema_version: 2 }],
    ["non-boolean illustrative", { illustrative: "true" }],
    ["missing provenance", { engine: {} }],
    ["wrong interval", { disclosure: { ...meta.disclosure, interval: 0.95 } }],
    ["duplicate scenario", { scenarios: [meta.scenarios[0], meta.scenarios[0]] }],
    ["unknown replacement", { scenarios: [{ ...meta.scenarios[0], replaces: ["unknown"] }] }],
    ["unknown component", { scenarios: [{ ...meta.scenarios[0], components: ["invalid"] }] }],
  ])("rejects metadata with %s", async (_, fields) => {
    await expect(readResults({ ...meta, ...fields }, small, lines)).rejects.toThrow();
  });

  test.each([
    ["extra column", [lines[0].trim() + ",n_sources\n", ...lines.slice(1)]],
    ["duplicate column", [lines[0].replace("area_name", "value"), ...lines.slice(1)]],
    ["removed column", [lines[0].replace(",tier", ""), ...lines.slice(1)]],
    ["short row", [...lines, "constituency,short\n"]],
    ["duplicate key", [...lines, lines[1]]],
    ["missing core result", [lines[0], ...lines.slice(2)]],
    ["unrecognised seat", change({ area_code: "E14000000" })],
    ["unknown level", change({ level: "nation" })],
    ["unknown reform", change({ reform: "other" })],
    ["wrong year", change({ year: "2027" })],
    ["unknown outcome", change({ outcome: "total" })],
    ["unknown tier", change({ tier: "hidden" })],
    ["unknown reason", change({ reason: "floor" })],
    ["unknown band", change({ support_band: "12" })],
    ["unknown direction", change({ direction: "down" })],
    ["unknown estimator", change({ estimator: "modelled" })],
    ["unknown noise", change({ noise: "none" })],
    ["missing figure", change({ value: "" })],
    ["non-finite figure", change({ value: "Infinity" })],
    ["inverted interval", change({ lo: 999, hi: -999 })],
    ["share above one", change({ hi: "1.1" }, 3)],
    ["shares that do not add to one", change({ value: "0.12" }, 3)],
    ["no-change share with a hidden side", change({
      tier: "withheld", reason: "disclosure_control", support_band: "", value: "", lo: "", hi: "",
    }, 3)],
    ["conflicting labels across scenarios", lines.map((line) => line.includes("council_tax_sdlt_swap")
      ? line.replace("Aldershot", "Elsewhere") : line)],
    ["direction on share", change({ direction: "gain" }, 3)],
    ["unknown group", change({ area_code: "E14001063|top" }, lines.findIndex((line) => line.includes("|lower")))],
  ])("rejects %s", async (_, input) => {
    await expect(readResults(meta, small, input)).rejects.toThrow();
  });

  test("accepts a valid alternate column order and quoted area names", async () => {
    const reordered = lines.map((line) => {
      const fields = line.trimEnd().split(",");
      const name = fields.pop().replace("Aldershot", '"Example, ""East"""');
      return [name, ...fields].join(",") + "\n";
    });
    const { byReform } = await readResults(meta, small, reordered);
    expect(byReform.get("council_tax_swap").constituency.get("E14001063").name).toBe('Example, "East"');
  });

  test.each(["value", "lo", "hi", "direction", "support_band"])("rejects withheld %s even at zero", async (key) => {
    const input = change({ [key]: "0" }, withheld);
    await expect(readResults(meta, small, input)).rejects.toThrow(/withheld/);
  });
});
