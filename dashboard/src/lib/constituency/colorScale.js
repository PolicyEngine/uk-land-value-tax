import { colors } from "@policyengine/ui-kit/legacy/tokens/colors";
import { DIVERGING_GRAY_TEAL, interpolateColor } from "@policyengine/ui-kit/charts";

// Losses run to grey and gains to teal, as in PolicyEngine's other maps.
export const DIVERGING_COLORS = DIVERGING_GRAY_TEAL;

// The ui-kit's teal ramp (legacy "primary" holds the same values as the
// theme palette's teal; importing it avoids pulling the whole ui-kit barrel
// into the page bundle).
const teal = colors.primary;
// Legacy "secondary" holds the theme palette's gray values.
const gray = colors.secondary;

export const SEQUENTIAL_COLORS = [teal[100], teal[300], teal[500], teal[700], teal[900]];

// Rows without a figure and withheld rows get textures rather than flat
// colours, because every light grey sits on the diverging scale and would
// read as a small loss. No data is grey dots on white (white is off both
// scales); withheld is a grey diagonal hatch. Sizes are in screen pixels: the
// map scales the patterns with the zoom so they stay visible at every level.
export const NO_DATA_PATTERN_ID = "constituency-no-data-dots";
export const NO_DATA_FILL = `url(#${NO_DATA_PATTERN_ID})`;
export const NO_DATA_DOTS = { background: colors.white, dot: gray[400], tilePx: 5, radiusPx: 1.1 };
export const WITHHELD_PATTERN_ID = "constituency-withheld-hatch";
export const WITHHELD_FILL = `url(#${WITHHELD_PATTERN_ID})`;
export const WITHHELD_HATCH = { background: gray[100], stroke: gray[500], tilePx: 6, strokePx: 2 };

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

// The measure the map opens on: the preferred one, or, when the file has no
// figures for it (a local land value preview, say), the first that has some.
export function initialMeasureId(rows, measures, preferredId) {
  const preferred = measures.find((measure) => measure.id === preferredId) ?? measures[0];
  const hasFigures = (measure) => measureValues(rows, measure.id).length > 0;
  if (hasFigures(preferred)) return preferred.id;
  return (measures.find(hasFigures) ?? preferred).id;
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
  // Keep the interpolation domain, but show only the colour used when
  // every reported figure is the same.
  const constant = values.length > 0 && values.every((value) => value === values[0]);
  const ticks = constant ? [values[0]] : legendTicks(domain, kind);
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
// figure get the no-data dots, and the rest get a colour from the scale.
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
