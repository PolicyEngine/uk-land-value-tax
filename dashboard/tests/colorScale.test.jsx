import { describe, expect, test } from "bun:test";
import { DIVERGING_GRAY_TEAL } from "@policyengine/ui-kit/charts";
import { renderToStaticMarkup } from "react-dom/server";
import MapLegend from "../src/components/constituency/MapLegend.jsx";
import { LondonInset, MapPatterns } from "../src/components/constituency/ConstituencyMap.jsx";
import {
  classesFor,
  classifyRow,
  classOf,
  colorFor,
  fillForRow,
  NO_DATA_DOTS,
  NO_DATA_FILL,
  NO_DATA_PATTERN_ID,
  NOT_MODELLED_FILL,
  NOT_MODELLED_PATTERN_ID,
  NOT_MODELLED_STRIPES,
  PALETTES,
  WITHHELD_FILL,
  WITHHELD_HATCH,
  WITHHELD_PATTERN_ID,
} from "../src/lib/constituency/colorScale.js";
import { FALLBACK_MAP_HEIGHT_PX, unitsPerPixel } from "../src/lib/constituency/geometry.js";
import { getMeasure, LAND_MEASURE, MAP_MEASURES } from "../src/lib/constituency/measures.js";
import { closestPair, colorDistance, VISIONS } from "./colorDistance.js";

const average = getMeasure("average_change");
const losing = getMeasure("share_losing");

function row(code, values = {}, withheld = false) {
  const area = { code, name: code };
  for (const [key, value] of Object.entries(values)) {
    area[key] = { value, tier: withheld ? "withheld" : "reported" };
  }
  return area;
}

// Whether a colour has more red than blue, or the other way round.
function warmth(hex) {
  return parseInt(hex.slice(1, 3), 16) - parseInt(hex.slice(5, 7), 16);
}

describe("colours", () => {
  test("orange always means losing and blue always means gaining", () => {
    for (const color of [...PALETTES.change.slice(0, 4), ...PALETTES.losing]) expect(warmth(color)).toBeGreaterThan(30);
    for (const color of [...PALETTES.change.slice(5), ...PALETTES.gaining]) expect(warmth(color)).toBeLessThan(-30);
    for (const color of [PALETTES.change[4], ...PALETTES.noChange]) expect(warmth(color)).toBe(0);
    expect(MAP_MEASURES.map((m) => [m.id, m.palette])).toEqual([
      ["average_change", "change"],
      ["relative_change", "change"],
      ["share_gaining", "gaining"],
      ["share_losing", "losing"],
      ["share_no_change", "noChange"],
    ]);
  });

  test.each(VISIONS)("every pair in a legend can be told apart with %s vision", (vision) => {
    for (const colors of Object.values(PALETTES)) {
      expect(closestPair(colors, vision)).toBeGreaterThan(9);
    }
  });

  test("the grey and teal scale this replaced could not be told apart by everyone", () => {
    expect(closestPair(DIVERGING_GRAY_TEAL, "protan")).toBeLessThan(6);
  });

  test("the smallest class still shows against the white map background", () => {
    for (const colors of Object.values(PALETTES)) {
      for (const color of colors) expect(colorDistance(color, "#FFFFFF", "normal")).toBeGreaterThan(7);
    }
  });
});

describe("classes", () => {
  test("changes are neutral around zero and symmetric, with open ends", () => {
    const { change } = PALETTES;
    for (const [value, index] of [
      [-99999, 0], [-1000, 0], [-994, 1], [-500, 1], [-200, 2], [-50, 3], [-44, 4],
      [0, 4], [44, 4], [50, 5], [200, 6], [500, 7], [994, 7], [1000, 8], [99999, 8],
    ]) {
      expect(classOf(value, average)).toBe(index);
      expect(colorFor(value, average)).toBe(change[index]);
    }
  });

  test("the colour follows the rounded figure on screen", () => {
    expect(average.format(-46)).toBe("−£50");
    expect(classesFor(average)[classOf(-46, average)].label).toBe("Lose £50 to £200");
    expect(losing.format(0.248)).toBe("25%");
    expect(classesFor(losing)[classOf(0.248, losing)].label).toBe("25% to 50%");
  });

  test("shares run from pale to dark", () => {
    expect([0, 0.09, 0.1, 0.25, 0.5, 0.75, 1].map((value) => classOf(value, losing))).toEqual([0, 0, 1, 2, 3, 4, 4]);
  });

  test("cut-offs don't depend on the figures, so both swaps share them", () => {
    expect(average.cuts).toEqual([50, 200, 500, 1000]);
    expect(losing.cuts).toEqual(getMeasure("share_gaining").cuts);
    expect(classesFor(average).map(({ label }) => label)).toEqual([
      "Lose £1,000 or more", "Lose £500 to £1,000", "Lose £200 to £500", "Lose £50 to £200",
      "Change of less than £50",
      "Gain £50 to £200", "Gain £200 to £500", "Gain £500 to £1,000", "Gain £1,000 or more",
    ]);
    expect(classesFor(getMeasure("relative_change")).map(({ label }) => label).slice(4)).toEqual([
      "Change of less than 0.1%", "Gain 0.1% to 0.5%", "Gain 0.5% to 1%", "Gain 1% to 2%", "Gain 2% or more",
    ]);
    expect(classesFor(losing).map(({ label }) => label)).toEqual([
      "Under 10%", "10% to 25%", "25% to 50%", "50% to 75%", "75% or more",
    ]);
  });

  test.each([...MAP_MEASURES, LAND_MEASURE])("$id has a colour for every class", (measure) => {
    expect(PALETTES[measure.palette]).toHaveLength(measure.cuts.length * (measure.palette === "change" ? 2 : 1) + 1);
    // Every cut-off survives the rounding, so its label is exact.
    for (const cut of measure.cuts) expect(measure.round(cut)).toBe(cut);
  });
});

describe("rounding on screen", () => {
  test.each([
    ["average_change", [-333, "−£330"], [355, "+£360"], [-355, "−£360"], [4, "£0"], [-4, "£0"], [12345, "+£12,350"]],
    ["relative_change", [-0.0355, "−3.6%"], [0.0333, "+3.3%"], [-0.0004, "0%"]],
    ["share_losing", [0.554, "55%"], [0.005, "1%"], [1, "100%"]],
  ])("%s", (id, ...cases) => {
    for (const [value, text] of cases) expect(getMeasure(id).format(value)).toBe(text);
  });
});

describe("no data and withheld fills", () => {
  test("are patterns, not flat colours, and differ from each other", () => {
    expect(NO_DATA_FILL).toBe(`url(#${NO_DATA_PATTERN_ID})`);
    expect(WITHHELD_FILL).toBe(`url(#${WITHHELD_PATTERN_ID})`);
    expect(new Set([NO_DATA_FILL, WITHHELD_FILL, NOT_MODELLED_FILL]).size).toBe(3);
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
      expect(width(NOT_MODELLED_PATTERN_ID) / pixel).toBeCloseTo(NOT_MODELLED_STRIPES.tilePx, 9);
    }
    expect(unitsPerPixel(full, [500, 800])).toBe(15);
    expect(unitsPerPixel(zoomed, [500, 800])).toBe(1.5);
    expect(unitsPerPixel(full, null)).toBe(12000 / FALLBACK_MAP_HEIGHT_PX);
  });

  test("the London inset uses its own patterns and the map's colours", () => {
    const features = ["A", "B"].map((code, i) => ({ code, name: code, d: "M0 0Z", bbox: [i, 0, i + 1, 1] }));
    const fills = new Map([["A", WITHHELD_FILL], ["B", "#0EA5E9"]]);
    const html = renderToStaticMarkup(<LondonInset features={features} fills={fills} illustrative />);
    expect(html).toContain(`fill="url(#${WITHHELD_PATTERN_ID}-london)"`);
    expect(html).toContain(`<pattern id="${WITHHELD_PATTERN_ID}-london"`);
    expect(html).toContain('fill="#0EA5E9"');
    expect(html).toContain("Invented data,");
  });
});

describe("withheld and missing rows", () => {
  test("withholding applies to just the affected measure", () => {
    const gaining = getMeasure("share_gaining");
    const withheld = row("W", { share_losing: null }, true);
    expect(classifyRow(withheld, "share_losing")).toBe("withheld");
    expect(fillForRow(withheld, losing)).toBe(WITHHELD_FILL);
    expect(fillForRow(withheld, gaining)).toBe(NO_DATA_FILL);
    withheld.share_gaining = { tier: "reported", value: 0.2 };
    expect(fillForRow(withheld, gaining)).toBe(PALETTES.gaining[1]);
  });

  test("a row with no figure, or no row at all, gets the no-data dots", () => {
    expect(fillForRow(row("N", { share_losing: null }), losing)).toBe(NO_DATA_FILL);
    expect(fillForRow(undefined, losing)).toBe(NO_DATA_FILL);
    expect(classifyRow(row("N", { share_losing: Number.NaN }), "share_losing")).toBe("missing");
  });

  test("areas outside the model have their own pattern", () => {
    expect(fillForRow({ ...row("N", { average_change: 99999 }), notModelled: true }, average)).toBe(NOT_MODELLED_FILL);
  });
});

describe("legend", () => {
  test("names every class beside its colour and explains the open ends", () => {
    const html = renderToStaticMarkup(<MapLegend measure={average} hasValues showWithheld />);
    for (const { label, color } of classesFor(average)) {
      expect(html).toContain(`background-color:${color}"></span>${label}</li>`);
    }
    expect(html).toContain("everything beyond the scale");
    expect(html).toContain("A colour means the same in both swaps.");
    expect(html).toContain("An amount on an edge, such as £200, counts in the larger band.");
    expect(html).not.toContain("No data");
    expect(renderToStaticMarkup(<MapLegend measure={losing} hasValues />)).not.toContain("beyond the scale");
  });

  test("says when a measure has no figures", () => {
    const html = renderToStaticMarkup(<MapLegend measure={average} hasValues={false} showMissing />);
    expect(html).toContain("This file has no figures for this measure.");
    expect(html).toContain("No data");
    expect(html).not.toContain("£50");
  });
});
