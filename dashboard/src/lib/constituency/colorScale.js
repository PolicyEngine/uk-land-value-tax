import { palette } from "@policyengine/ui-kit";
import { DIVERGING_GRAY_TEAL, interpolateColor } from "@policyengine/ui-kit/charts";

// Losses run to grey and gains to teal, as in PolicyEngine's other maps.
export const DIVERGING_COLORS = DIVERGING_GRAY_TEAL;

export const SEQUENTIAL_COLORS = [
  palette.teal[100],
  palette.teal[300],
  palette.teal[500],
  palette.teal[700],
  palette.teal[900],
];

export const NO_DATA_FILL = palette.gray[300];
export const WITHHELD_PATTERN_ID = "constituency-withheld-hatch";
export const WITHHELD_FILL = `url(#${WITHHELD_PATTERN_ID})`;
export const WITHHELD_HATCH = { background: palette.gray[100], stroke: palette.gray[500] };

const NICE_STEPS = [1, 2, 2.5, 5, 10];

// Smallest "nice" number (1, 2, 2.5 or 5 times a power of ten) at or above x.
export function niceCeiling(x) {
  if (!(x > 0)) {
    return 0;
  }
  const magnitude = 10 ** Math.floor(Math.log10(x));
  const step = NICE_STEPS.find((candidate) => candidate * magnitude >= x - 1e-12 * magnitude) ?? 10;
  return Math.round(step * magnitude * 1e12) / 1e12;
}

export function measureValues(rows, measureId) {
  return rows
    .filter((row) => !row.withheld)
    .map((row) => row[measureId])
    .filter((value) => typeof value === "number" && Number.isFinite(value));
}

export function computeDomain(values, kind) {
  if (kind === "diverging") {
    const extent = niceCeiling(Math.max(0, ...values.map(Math.abs)));
    const bound = extent > 0 ? extent : 1;
    return [-bound, bound];
  }
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const lower = low < 0 ? -niceCeiling(-low) : 0;
  const upper = high > 0 ? niceCeiling(high) : 1;
  return [lower, upper];
}

// Evenly spaced legend ticks that always include both ends of the domain
// (and zero on a diverging scale).
export function legendTicks(domain, kind) {
  const [low, high] = domain;
  const steps = kind === "diverging" ? 4 : 2;
  return Array.from({ length: steps + 1 }, (_, i) => low + ((high - low) * i) / steps);
}

export function buildColorScale(rows, measure) {
  const kind = measure.scale === "diverging" ? "diverging" : "sequential";
  const colors = kind === "diverging" ? DIVERGING_COLORS : SEQUENTIAL_COLORS;
  const values = measureValues(rows, measure.id);
  const domain = computeDomain(values, kind);
  const ticks = legendTicks(domain, kind);
  return {
    kind,
    colors,
    domain,
    ticks,
    hasValues: values.length > 0,
    colorFor(value) {
      return interpolateColor(value, domain[0], domain[1], colors);
    },
  };
}

// How a row is drawn for a measure: withheld rows get the hatch, rows with no
// figure get the no-data grey, and the rest get a colour from the scale.
export function classifyRow(row, measureId) {
  if (!row) {
    return "missing";
  }
  if (row.withheld) {
    return "withheld";
  }
  const value = row[measureId];
  return typeof value === "number" && Number.isFinite(value) ? "value" : "missing";
}

export function fillForRow(row, measureId, scale) {
  const status = classifyRow(row, measureId);
  if (status === "withheld") {
    return WITHHELD_FILL;
  }
  if (status === "missing") {
    return NO_DATA_FILL;
  }
  return scale.colorFor(row[measureId]);
}
