import { describe, expect, test } from "bun:test";
import { palette } from "@policyengine/ui-kit";
import { DIVERGING_GRAY_TEAL, interpolateColor } from "@policyengine/ui-kit/charts";
import { colors } from "@policyengine/ui-kit/legacy/tokens/colors";
import { renderToStaticMarkup } from "react-dom/server";
import MapLegend from "../src/components/constituency/MapLegend.jsx";
import { MapPatterns } from "../src/components/constituency/ConstituencyMap.jsx";
import {
  buildColorScale,
  classifyRow,
  computeDomain,
  DIVERGING_COLORS,
  fillForRow,
  initialMeasureId,
  NO_DATA_DOTS,
  NO_DATA_FILL,
  NO_DATA_PATTERN_ID,
  niceCeiling,
  SEQUENTIAL_COLORS,
  WITHHELD_FILL,
  WITHHELD_HATCH,
  WITHHELD_PATTERN_ID,
} from "../src/lib/constituency/colorScale.js";
import { FALLBACK_MAP_HEIGHT_PX, unitsPerPixel } from "../src/lib/constituency/geometry.js";
import { getMeasure, MAP_MEASURES } from "../src/lib/constituency/measures.js";

const lower = (hex) => hex.toLowerCase();

function rgb(hex) {
  const h = hex.replace("#", "");
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
}

function distance(a, b) {
  const [x, y] = [rgb(a), rgb(b)];
  return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
}

// 1,001 colours along each map scale.
function scaleSamples(stops) {
  return Array.from({ length: 1001 }, (_, i) => interpolateColor(i / 1000, 0, 1, stops));
}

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
    expect(lower(NO_DATA_DOTS.background)).toBe(lower(colors.white));
    expect(gray).toContain(lower(NO_DATA_DOTS.dot));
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

describe("no data and withheld fills", () => {
  test("are patterns, not flat colours, and differ from each other", () => {
    expect(NO_DATA_FILL).toBe(`url(#${NO_DATA_PATTERN_ID})`);
    expect(WITHHELD_FILL).toBe(`url(#${WITHHELD_PATTERN_ID})`);
    expect(NO_DATA_FILL).not.toBe(WITHHELD_FILL);
  });

  test("the no-data background sits well off both colour scales", () => {
    // White is about 40 from the diverging scale's light grey midpoint; the
    // old flat grey (#CBD5E1) was 1 away from a small loss.
    for (const stops of [DIVERGING_COLORS, SEQUENTIAL_COLORS]) {
      const nearest = Math.min(...scaleSamples(stops).map((c) => distance(c, NO_DATA_DOTS.background)));
      expect(nearest).toBeGreaterThan(35);
    }
    expect(Math.min(...scaleSamples(DIVERGING_COLORS).map((c) => distance(c, "#CBD5E1")))).toBeLessThan(2);
  });

  test("patterns keep the same size on screen at every zoom", () => {
    const full = [0, 0, 7000, 12000];
    const zoomed = [1000, 1000, 700, 1200];
    for (const viewBox of [full, zoomed]) {
      const pixel = unitsPerPixel(viewBox, [500, 800]);
      const html = renderToStaticMarkup(
        <svg>
          <MapPatterns pixel={pixel} />
        </svg>,
      );
      const width = (id) => Number(html.match(new RegExp(`id="${id}" width="([0-9.e+-]+)"`))[1]);
      expect(width(WITHHELD_PATTERN_ID) / pixel).toBeCloseTo(WITHHELD_HATCH.tilePx, 9);
      expect(width(NO_DATA_PATTERN_ID) / pixel).toBeCloseTo(NO_DATA_DOTS.tilePx, 9);
    }
    expect(unitsPerPixel(full, [500, 800])).toBe(15);
    expect(unitsPerPixel(zoomed, [500, 800])).toBe(1.5);
    expect(unitsPerPixel(full, null)).toBe(12000 / FALLBACK_MAP_HEIGHT_PX);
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

  test("a row with no figure, or no row at all, gets the no-data dots", () => {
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

describe("legend precision", () => {
  test("small shares have distinct labels and matching screen-reader limits", () => {
    const measure = getMeasure("share_better_off");
    const rows = [0, 0.001].map((value, i) => row(String(i), { share_better_off: value }));
    const scale = buildColorScale(rows, measure);
    const html = renderToStaticMarkup(<MapLegend measure={measure} scale={scale} />);
    expect(scale.ticks.map(measure.formatTick)).toEqual(["0%", "0.05%", "0.1%"]);
    expect(html).toContain(">0.05%</span>");
    expect(html).toContain("Colours run from 0% to 0.1%.");
  });

  test("sub-pound steps retain their signs and precision", () => {
    const measure = getMeasure("mean_net_change_gbp");
    const rows = [0, 0.25].map((value, i) => row(String(i), { mean_net_change_gbp: value }));
    const scale = buildColorScale(rows, measure);
    expect(scale.ticks.map(measure.formatTick)).toEqual(["−£0.25", "−£0.125", "£0", "+£0.125", "+£0.25"]);
    const level = getMeasure("mean_land_value_gbp");
    const land = [0, 0.01].map((value, i) => row(String(i), { mean_land_value_gbp: value }));
    expect(buildColorScale(land, level).ticks.map(level.formatTick)).toEqual(["£0", "£0.005", "£0.01"]);
  });

  test.each([
    ["mean_net_change_gbp", 0, "£0"],
    ["share_better_off", 0.001, "0.1%"],
  ])("constant %s has one tick in the map colour", (id, value, label) => {
    const measure = getMeasure(id);
    const rows = [row("A", { [id]: value }), row("B", { [id]: value }), row("C"), row("D", { [id]: 1 }, true)];
    const scale = buildColorScale(rows, measure);
    const html = renderToStaticMarkup(<MapLegend measure={measure} scale={scale} />);
    expect(scale.ticks).toEqual([value]);
    expect(html).toContain(`background-color:${scale.colorFor(value)}`);
    expect(html.split(label)).toHaveLength(2);
    expect(html).not.toContain("Colours run from");
    expect(html).not.toContain("linear-gradient");
  });
});

describe("measures without figures", () => {
  const landOnly = [
    row("A", { mean_net_change_gbp: null, mean_land_value_gbp: 120000 }),
    row("B", { mean_net_change_gbp: null, mean_land_value_gbp: null }),
  ];
  const ids = ["mean_net_change_gbp", "share_better_off", "mean_land_value_gbp"].map(getMeasure);

  test("the map opens on the first measure with figures", () => {
    expect(initialMeasureId(landOnly, ids, "mean_net_change_gbp")).toBe("mean_land_value_gbp");
    expect(initialMeasureId([row("C", { share_better_off: 0.1 })], ids, "share_better_off")).toBe(
      "share_better_off",
    );
    expect(initialMeasureId([], ids, "share_better_off")).toBe("share_better_off");
  });

  test("the legend says so instead of drawing a ramp from -£1 to +£1", () => {
    const measure = getMeasure("mean_net_change_gbp");
    const scale = buildColorScale(landOnly, measure);
    expect(scale.hasValues).toBe(false);
    const html = renderToStaticMarkup(
      <MapLegend measure={measure} scale={scale} showWithheld={false} showMissing />,
    );
    expect(html).toContain("This file has no figures for this measure.");
    expect(html).not.toContain("Colours run from");
    expect(html).not.toContain("£1");
    expect(html).toContain("No data");
  });

  test("the legend draws the ramp when figures vary", () => {
    const measure = getMeasure("mean_land_value_gbp");
    const rows = [...landOnly, row("C", { mean_land_value_gbp: 100000 })];
    const html = renderToStaticMarkup(
      <MapLegend measure={measure} scale={buildColorScale(rows, measure)} showWithheld showMissing />,
    );
    expect(html).toContain("Colours run from");
    expect(html).not.toContain("no figures");
  });
});
