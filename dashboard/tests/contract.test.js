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

describe("illustrative v3 files", () => {
  test("the CSV digest matches the metadata and the generator reproduces both files", async () => {
    const actual = createHash("sha256");
    for await (const bytes of createReadStream(csvPath)) actual.update(bytes);
    expect(actual.digest("hex")).toBe(meta.results_sha256);
    const generated = createHash("sha256");
    for (const line of illustrativeCsv(geojson)) generated.update(line);
    expect(illustrativeMeta(generated.digest("hex"))).toEqual(meta);
    expect(meta.illustrative).toBe(true);
    expect(meta.microcosm_release).toMatch(/synthetic/i);
    expect(meta.schema_version).toBe("3");
  });

  test("both scenarios cover every level the publisher writes", () => {
    const codes = geojson.features.map((feature) => feature.properties.code).sort();
    expect(codes).toHaveLength(650);
    const modelled = codes.filter((code) => !code.startsWith("N05"));
    expect(modelled).toHaveLength(632);
    expect([...results.byReform.keys()]).toEqual(meta.scenarios.map(({ reform }) => reform));
    for (const levels of results.byReform.values()) {
      expect([...levels.constituency.keys()].sort()).toEqual(modelled);
      expect(levels.region.has("N92000002")).toBe(false);
      expect(Object.fromEntries(Object.entries(levels).map(([level, areas]) => [level, areas.size]))).toEqual({
        constituency: 632, region: 11, region_by_income: 33, region_by_wealth: 33, national: 1,
        national_by_income: 10, national_by_income_group: 3, national_by_wealth: 10, national_by_wealth_group: 3,
        national_by_tenure: 4, national_by_age: 5,
      });
      expect(levels.national_by_tenure.has("K03000001|owner_outright")).toBe(true);
      expect(levels.national_by_age.has("K03000001|under_35")).toBe(true);
      const { name, average_change, relative_change } = levels.national.get("K03000001");
      expect(name).toBe("Great Britain");
      expect([average_change, relative_change]).toEqual([{ tier: "withheld" }, { tier: "withheld" }]);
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
  test.each([
    "region_by_income", "region_by_wealth", "national_by_income", "national_by_income_group",
    "national_by_wealth", "national_by_wealth_group", "national_by_tenure", "national_by_age",
  ])("rejects a release without %s, or without one of its groups or outcomes", async (level) => {
    const has = (line) => line.startsWith(`${level},`);
    const group = lines.find(has).split(",")[1];
    const whole = lines.filter((line) => !has(line));
    const partial = lines.filter((line) => !(has(line) && line.includes(`,${group},`)));
    const outcome = lines.filter((line, i) => i !== lines.findIndex(has));
    for (const input of [whole, partial, outcome]) {
      await expect(readResults(meta, small, input)).rejects.toThrow("Incomplete results");
    }
  });

  test("rejects a table cut short at any line", async () => {
    for (let end = 1; end < lines.length; end++) {
      await expect(readResults(meta, small, lines.slice(0, end))).rejects.toThrow(/Incomplete results|Recoverable withheld share/);
    }
  }, 30000); // Reads the table once per line, so it is slow on a busy machine.

  const only = (...outcomes) => lines.filter((line, i) => !i || outcomes.some((outcome) => line.includes(`,${outcome},`)));

  test("follows a release that leaves whole measures out", async () => {
    expect((await readResults(meta, small, lines)).outcomes).toHaveLength(5);
    const losing = await readResults(meta, small, only("share_losing"));
    expect(losing.outcomes).toEqual(["share_losing"]);
    expect(Object.keys(losing.byReform.get("council_tax_swap").constituency.get("E14001063"))).toEqual(["code", "name", "share_losing"]);
    const both = await readResults(meta, small, only("average_change", "share_losing"));
    expect(both.outcomes).toEqual(["average_change", "share_losing"]);
  });

  test("still needs every remaining measure everywhere, and won't let one be worked out", async () => {
    const losing = only("share_losing");
    for (let end = 1; end < losing.length; end++) {
      await expect(readResults(meta, small, losing.slice(0, end))).rejects.toThrow("Incomplete results");
    }
    // One stray row makes that measure incomplete, so nothing is drawn.
    await expect(readResults(meta, small, [...losing, lines[1]])).rejects.toThrow("Incomplete results");
    await expect(readResults(meta, small, only("share_losing", "share_gaining"))).rejects.toThrow(/withheld share/);
    await expect(readResults(meta, small, only("relative_change", "share_losing"))).rejects.toThrow(/withheld average/);
  });

  test("accepts households whose tenure is not recorded as one of the main four", async () => {
    const other = lines.filter((line) => line.includes("|social_rent,"))
      .map((line) => line.replace("social_rent", "other"));
    const { byReform } = await readResults(meta, small, [...lines, ...other]);
    expect(byReform.get("council_tax_swap").national_by_tenure.has("K03000001|other")).toBe(true);
    await expect(readResults(meta, small, [...lines, other[0]])).rejects.toThrow("Incomplete results");
  });

  test.each(["council_tax", "stamp_duty", "land_value_tax", "other"])("rejects rows for the %s part of a change", async (part) => {
    const reform = `council_tax_sdlt_swap.${part}`;
    await expect(readResults(meta, small, [...lines, changedLine(1, { reform })])).rejects.toThrow(`Unknown reform: ${reform}`);
  });

  test.each(["constituency_by_income", "constituency_by_wealth"])("rejects %s rows", async (level) => {
    const extra = changedLine(1, { level, area_code: "E14001063|lower" });
    await expect(readResults(meta, small, [...lines, extra])).rejects.toThrow(`Unknown level: ${level}`);
  });

  test("rejects transition rows in the static release and names the reform", async () => {
    const reform = "council_tax_swap.phase_in.year_1";
    const region = lines.find((line) => line.startsWith("region,"));
    const extra = region.replace("council_tax_swap", reform);
    await expect(readResults(meta, small, [...lines, extra])).rejects.toThrow(`Unknown reform: ${reform}`);
  });

  test.each([
    ["the previous version", { schema_version: "2" }],
    ["a numeric version", { schema_version: 3 }],
    ["non-boolean illustrative", { illustrative: "true" }],
    ["missing provenance", { engine: {} }],
    ["wrong interval", { disclosure: { ...meta.disclosure, interval: 0.95 } }],
    ["duplicate scenario", { scenarios: [meta.scenarios[0], meta.scenarios[0]] }],
    ["unknown replacement", { scenarios: [{ ...meta.scenarios[0], replaces: ["unknown"] }] }],
    ["the parts of each change", { scenarios: [{ ...meta.scenarios[0], components: ["council_tax_swap.other"] }] }],
    ["the wrong taxes replaced", { scenarios: [{ ...meta.scenarios[0], replaces: ["council_tax", "stamp_duty_land_tax"] }] }],
    ["no revenue-neutral flag", { scenarios: [{ ...meta.scenarios[0], revenue_neutral: undefined }] }],
    ["Northern Ireland included", { northern_ireland: "replace_domestic_rates" }],
    ["no home land factor", { home_land_factor: undefined }],
    ["an impossible company land share", { company_land_share: 1.1 }],
    ["no supplied home land share", { supplied_home_land_share: undefined }],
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
    ["total change", [...lines, changedLine(1, { outcome: "total_change" })]],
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
    ["a group on a constituency", change({ area_code: "E14001063|lower" })],
    ["unknown group", change({ area_code: "E12000001|top" }, lines.findIndex((line) => line.includes("|lower")))],
    ["unknown tenure", [...lines, changedLine(1, { level: "national_by_tenure", area_code: "K03000001|squatter", area_name: "Great Britain" })]],
    ["tenure within a region", [...lines, changedLine(1, { level: "region_by_tenure", area_code: "E12000001|social_rent", area_name: "North East" })]],
  ])("rejects %s", async (_, input) => {
    await expect(readResults(meta, small, input)).rejects.toThrow();
  });

  // Gaining, losing and no change respectively.
  for (const pattern of ["000", "001", "010", "011", "100", "101", "110", "111"]) {
    test(`checks share visibility ${pattern} at each kind of level`, async () => {
      const outcomes = ["share_gaining", "share_losing", "share_no_change"];
      const hidden = { tier: "withheld", reason: "disclosure_control", support_band: "", value: "", lo: "", hi: "" };
      for (const start of ["constituency,", "region,", "national,", "region_by_income,E12000002|", "national_by_age,"]) {
        const input = [...lines];
        for (const [i, outcome] of outcomes.entries()) {
          if (pattern[i] === "1") continue;
          const index = lines.findIndex((line) => line.startsWith(start) && line.includes(`,${outcome},`));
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
    ["region", "N92000002", "Northern Ireland"],
    ["region_by_wealth", "N92000002|middle", "Northern Ireland"],
    ["national", "K02000001", "United Kingdom"],
    ["national_by_income", "K02000001|1", "United Kingdom"],
    ["national", "K03000001", "United Kingdom"],
  ])("refuses %s results for %s labelled %s", async (level, area_code, area_name) => {
    const belfast = { properties: { code: "N05000001", name: "Belfast East" } };
    const boundaries = { features: [...small.features, belfast] };
    const extra = changedLine(1, { level, area_code, area_name });
    await expect(readResults(meta, boundaries, [...lines, extra])).rejects.toThrow(/Unknown area|national name/);
  });

  test("rejects a consistent CSV rename even when both scenarios agree", async () => {
    const renamed = lines.map((line) => line.replace("Aldershot", "Elsewhere"));
    await expect(readResults(meta, small, renamed)).rejects.toThrow(/constituency name/);
  });

  test("rejects another region's name, but accepts a different case", async () => {
    const rename = (name) => lines.map((line) => line.startsWith("region,E12000007,") ? line.replace("London", name) : line);
    expect(rename("Wales")).not.toEqual(lines);
    await expect(readResults(meta, small, rename("Wales"))).rejects.toThrow(/region name/);
    await expect(readResults(meta, small, rename("LONDON"))).resolves.toBeDefined();
  });

  test("rejects a relative change beside a withheld average, but not the reverse", async () => {
    const hidden = { tier: "withheld", reason: "disclosure_control", support_band: "", value: "", lo: "", hi: "", direction: "" };
    const hide = (outcome) => lines.map((line, i) =>
      line.startsWith("region,E12000007,") && line.includes(`,${outcome},`) ? changedLine(i, hidden) : line);
    await expect(readResults(meta, small, hide("average_change"))).rejects.toThrow(/withheld average/);
    await expect(readResults(meta, small, hide("relative_change"))).resolves.toBeDefined();
  });

  test("uses the boundary name across scenarios after NFC and whitespace normalisation", async () => {
    const properties = { code: "E14001063", name: "Synthetic Môn" };
    const equivalent = lines.map((line, i) => line.replace("Aldershot", i % 2 ? "  Synthetic\t  Mo\u0302n " : properties.name));
    const { byReform } = await readResults(meta, { features: [{ properties }] }, equivalent);
    for (const { reform } of meta.scenarios) {
      const levels = byReform.get(reform);
      expect(levels.constituency.get(properties.code).name).toBe(properties.name);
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
