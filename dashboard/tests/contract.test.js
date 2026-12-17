import { describe, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { readResults } from "../src/lib/constituency/contract";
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

  test("both scenarios cover Great Britain, its seats, regions, components, groups and tenths", () => {
    const codes = geojson.features.map((feature) => feature.properties.code).sort();
    expect(codes).toHaveLength(650);
    const modelled = codes.filter((code) => !code.startsWith("N05"));
    expect(modelled).toHaveLength(632);
    expect(meta.scenarios).toHaveLength(2);
    for (const { reform, components } of meta.scenarios) {
      const levels = results.byReform.get(reform);
      for (const id of [reform, ...components]) {
        const base = results.byReform.get(id);
        expect([...base.constituency.keys()].sort()).toEqual(modelled);
        expect(base.region.size).toBe(11);
        expect(base.region.has("N92000002")).toBe(false);
        expect(base.national.get("K03000001").name).toBe("Great Britain");
      }
      for (const kind of ["income", "wealth"]) {
        expect(levels[`constituency_by_${kind}`].size).toBe(kind === "income" ? 1896 : 1895);
        expect(levels[`region_by_${kind}`].size).toBe(33);
        expect(levels[`national_by_${kind}_group`].size).toBe(3);
        const tenths = levels[`national_by_${kind}`];
        expect(tenths.size).toBe(10);
        for (let i = 1; i <= 10; i++) expect(tenths.get(`K03000001|${i}`).name).toBe("Great Britain");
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
function changedLine(index, values) {
  const fields = lines[index].trimEnd().split(",");
  for (const [key, value] of Object.entries(values)) fields[names.indexOf(key)] = value;
  return fields.join(",") + "\n";
}

function change(values, index = 1) {
  const copy = [...lines];
  copy[index] = changedLine(index, values);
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

  test("rejects transition rows in the static release and names the reform", async () => {
    const reform = "council_tax_swap.phase_in.year_1";
    const region = lines.find((line) => line.startsWith("region,"));
    const extra = region.replace("council_tax_swap", reform);
    await expect(readResults(meta, small, [...lines, extra])).rejects.toThrow(`Unknown reform: ${reform}`);
  });

  for (const { components } of meta.scenarios) {
    test.each(components)("rejects a release missing %s from both files", async (missing) => {
      const scenarios = meta.scenarios.map((scenario) => ({
        ...scenario, components: scenario.components.filter((part) => part !== missing),
      }));
      const csv = lines.filter((line) => !line.includes(`,${missing},`));
      await expect(readResults({ ...meta, scenarios }, small, csv)).rejects.toThrow(/scenario components/);
    });
  }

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
    ["conflicting labels across scenarios", lines.map((line) => line.includes("council_tax_sdlt_swap")
      ? line.replace("Aldershot", "Elsewhere") : line)],
    ["direction on share", change({ direction: "gain" }, 3)],
    ["unknown group", change({ area_code: "E14001063|top" }, lines.findIndex((line) => line.includes("|lower")))],
  ])("rejects %s", async (_, input) => {
    await expect(readResults(meta, small, input)).rejects.toThrow();
  });

  // Gaining, losing and no change respectively. Group rows publish only
  // two share outcomes by design, so this check applies to base levels.
  for (const pattern of ["000", "001", "010", "011", "100", "101", "110", "111"]) {
    test(`checks share visibility ${pattern} at each base level`, async () => {
      const outcomes = ["share_gaining", "share_losing", "share_no_change"];
      const hidden = { tier: "withheld", reason: "disclosure_control", support_band: "", value: "", lo: "", hi: "" };
      for (const level of ["constituency", "region", "national"]) {
        const input = [...lines];
        for (const [i, outcome] of outcomes.entries()) {
          if (pattern[i] === "1") continue;
          const index = lines.findIndex((line) => line.startsWith(level + ",") && line.includes(`,${outcome},`));
          input[index] = changedLine(index, hidden);
        }
        const parsed = readResults(meta, small, input);
        if (["011", "101", "110"].includes(pattern)) await expect(parsed).rejects.toThrow(/withheld share/);
        else await expect(parsed).resolves.toBeDefined();
      }
    });
  }

  test.each([
    ["constituency", "N05000001", "Belfast East"],
    ["constituency_by_income", "N05000001|lower", "Belfast East"],
    ["region", "N92000002", "Northern Ireland"],
    ["region_by_wealth", "N92000002|middle", "Northern Ireland"],
    ["national", "K02000001", "United Kingdom"],
    ["national_by_income", "K02000001|1", "United Kingdom"],
    ["national", "K03000001", "United Kingdom"],
  ])("refuses %s results for %s labelled %s", async (level, area_code, area_name) => {
    const belfast = { properties: { code: "N05000001", name: "Belfast East" } };
    const boundaries = { features: [...small.features, belfast] };
    const extra = changedLine(1, { level, area_code, area_name });
    await expect(readResults(meta, boundaries, [...lines, extra])).rejects.toThrow(/area|national name/);
  });

  test("rejects a consistent CSV rename even when every scenario and group agrees", async () => {
    const renamed = lines.map((line) => line.replace("Aldershot", "Elsewhere"));
    await expect(readResults(meta, small, renamed)).rejects.toThrow(/constituency name/);
  });

  test("uses the boundary name across scenarios and groups after NFC and whitespace normalisation", async () => {
    const properties = { code: "E14001063", name: "Synthetic Môn" };
    const equivalent = lines.map((line, i) => line.replace("Aldershot", i % 2 ? "  Synthetic\t  Mo\u0302n " : properties.name));
    const { byReform } = await readResults(meta, { features: [{ properties }] }, equivalent);
    for (const { reform } of meta.scenarios) {
      const levels = byReform.get(reform);
      expect(levels.constituency.get(properties.code).name).toBe(properties.name);
      expect(levels.constituency_by_income.get(`${properties.code}|lower`).name).toBe(properties.name);
    }
  });

  test("accepts a valid alternate column order and quoted area names", async () => {
    const reordered = lines.map((line) => {
      const fields = line.trimEnd().split(",");
      const name = fields.pop().replace("Aldershot", '"Example, ""East"""');
      return [name, ...fields].join(",") + "\n";
    });
    const properties = { code: "E14001063", name: 'Example, "East"' };
    const { byReform } = await readResults(meta, { features: [{ properties }] }, reordered);
    expect(byReform.get("council_tax_swap").constituency.get("E14001063").name).toBe('Example, "East"');
  });

  test.each(["value", "lo", "hi", "direction", "support_band"])("rejects withheld %s even at zero", async (key) => {
    const input = change({ [key]: "0" }, withheld);
    await expect(readResults(meta, small, input)).rejects.toThrow(/withheld/);
  });
});
