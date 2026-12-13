import { describe, expect, test } from "bun:test";
import { palette } from "@policyengine/ui-kit";
import { DIVERGING_GRAY_TEAL } from "@policyengine/ui-kit/charts";
import {
  buildColorScale,
  classifyRow,
  computeDomain,
  DIVERGING_COLORS,
  fillForRow,
  NO_DATA_FILL,
  niceCeiling,
  SEQUENTIAL_COLORS,
  WITHHELD_FILL,
  WITHHELD_HATCH,
} from "../src/lib/constituency/colorScale.js";
import { getMeasure, MAP_MEASURES } from "../src/lib/constituency/measures.js";

const lower = (hex) => hex.toLowerCase();

function row(code, values = {}, withheld = false) {
  return { code, name: code, withheld, ...values };
}

describe("palette", () => {
  test("comes from the ui-kit", () => {
    expect(DIVERGING_COLORS).toEqual(DIVERGING_GRAY_TEAL);
    const teal = Object.values(palette.teal).map(lower);
    for (const color of SEQUENTIAL_COLORS) {
      expect(teal).toContain(lower(color));
    }
    const gray = Object.values(palette.gray).map(lower);
    expect(gray).toContain(lower(NO_DATA_FILL));
    expect(gray).toContain(lower(WITHHELD_HATCH.background));
    expect(gray).toContain(lower(WITHHELD_HATCH.stroke));
  });

  test("the toggle offers the five measures, one diverging", () => {
    expect(MAP_MEASURES.map((m) => m.id)).toEqual([
      "mean_net_change_gbp",
      "share_better_off",
      "share_worse_off",
      "mean_lvt_gbp",
      "mean_land_value_gbp",
    ]);
    expect(MAP_MEASURES.filter((m) => m.scale === "diverging").map((m) => m.id)).toEqual([
      "mean_net_change_gbp",
    ]);
  });
});

describe("domains", () => {
  test("niceCeiling rounds up to 1, 2, 2.5 or 5 times a power of ten", () => {
    expect(niceCeiling(430)).toBe(500);
    expect(niceCeiling(500)).toBe(500);
    expect(niceCeiling(0.45)).toBe(0.5);
    expect(niceCeiling(2100)).toBe(2500);
    expect(niceCeiling(0)).toBe(0);
  });

  test("a diverging domain is symmetric about zero", () => {
    expect(computeDomain([-120, 430], "diverging")).toEqual([-500, 500]);
    expect(computeDomain([-900, 10], "diverging")).toEqual([-1000, 1000]);
    expect(computeDomain([], "diverging")).toEqual([-1, 1]);
  });

  test("a sequential domain starts at zero", () => {
    expect(computeDomain([0.1, 0.45], "sequential")).toEqual([0, 0.5]);
    expect(computeDomain([120000, 340000], "sequential")).toEqual([0, 500000]);
    expect(computeDomain([], "sequential")).toEqual([0, 1]);
  });
});

describe("colour assignment", () => {
  const rows = [
    row("A", { mean_net_change_gbp: -500, mean_land_value_gbp: 0 }),
    row("B", { mean_net_change_gbp: 0, mean_land_value_gbp: 250000 }),
    row("C", { mean_net_change_gbp: 500, mean_land_value_gbp: 500000 }),
    row("D", { mean_net_change_gbp: null, mean_land_value_gbp: null }, true),
  ];

  test("changes use the diverging scale: losses grey, zero neutral, gains teal", () => {
    const scale = buildColorScale(rows, getMeasure("mean_net_change_gbp"));
    expect(scale.kind).toBe("diverging");
    expect(scale.domain).toEqual([-500, 500]);
    expect(scale.ticks).toEqual([-500, -250, 0, 250, 500]);
    expect(lower(scale.colorFor(-500))).toBe(lower(DIVERGING_GRAY_TEAL[0]));
    expect(lower(scale.colorFor(0))).toBe(lower(DIVERGING_GRAY_TEAL[2]));
    expect(lower(scale.colorFor(500))).toBe(lower(DIVERGING_GRAY_TEAL[4]));
  });

  test("levels use the sequential scale from light to dark teal", () => {
    const scale = buildColorScale(rows, getMeasure("mean_land_value_gbp"));
    expect(scale.kind).toBe("sequential");
    expect(scale.domain).toEqual([0, 500000]);
    expect(scale.ticks).toEqual([0, 250000, 500000]);
    expect(lower(scale.colorFor(0))).toBe(lower(SEQUENTIAL_COLORS[0]));
    expect(lower(scale.colorFor(500000))).toBe(lower(SEQUENTIAL_COLORS[4]));
  });

  test("values beyond the domain clamp to the end colours", () => {
    const scale = buildColorScale(rows, getMeasure("mean_net_change_gbp"));
    expect(scale.colorFor(-9999)).toBe(scale.colorFor(-500));
    expect(scale.colorFor(9999)).toBe(scale.colorFor(500));
  });

  test("withheld rows are left out of the domain", () => {
    const withExtreme = [
      ...rows,
      { code: "E", name: "E", withheld: true, mean_net_change_gbp: 100000 },
    ];
    expect(buildColorScale(withExtreme, getMeasure("mean_net_change_gbp")).domain).toEqual([-500, 500]);
  });
});

describe("withheld and missing rows", () => {
  const scale = buildColorScale([row("A", { share_worse_off: 0.2 })], getMeasure("share_worse_off"));

  test("withheld rows get the hatch whatever the measure", () => {
    const withheld = row("W", { share_worse_off: null }, true);
    expect(classifyRow(withheld, "share_worse_off")).toBe("withheld");
    expect(fillForRow(withheld, "share_worse_off", scale)).toBe(WITHHELD_FILL);
    expect(fillForRow(withheld, "mean_lvt_gbp", scale)).toBe(WITHHELD_FILL);
  });

  test("a row with no figure, or no row at all, gets the no-data grey", () => {
    expect(fillForRow(row("N", { share_worse_off: null }), "share_worse_off", scale)).toBe(NO_DATA_FILL);
    expect(fillForRow(undefined, "share_worse_off", scale)).toBe(NO_DATA_FILL);
    expect(classifyRow(row("N", { share_worse_off: Number.NaN }), "share_worse_off")).toBe("missing");
  });

  test("a row with a figure gets a scale colour", () => {
    const fill = fillForRow(row("A", { share_worse_off: 0.2 }), "share_worse_off", scale);
    expect(fill).toMatch(/^#[0-9a-f]{6}$/i);
    expect(fill).not.toBe(NO_DATA_FILL);
  });
});
