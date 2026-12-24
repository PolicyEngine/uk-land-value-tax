import { colors } from "@policyengine/ui-kit/legacy/tokens/colors";

// Blue always means gaining and orange always means losing. Both are easy to
// tell apart with red-green colour blindness (tests/colorScale.test.jsx).
// The ui-kit has a blue ramp but no orange one. The oranges, plain greys and
// darkest blue are Tailwind's, except three oranges chosen for even steps.
const { blue, primary: teal, secondary: gray } = colors;
const DARKEST_BLUE = "#082F49";
const NEUTRAL = "#E5E5E5";

// Diverging colours run from the largest loss to the largest gain. The others
// run from the smallest share or amount to the largest.
export const PALETTES = {
  change: [
    "#7C2D12", "#C2410C", "#F97316", "#FDBA74",
    NEUTRAL,
    blue[300], blue[500], blue[700], DARKEST_BLUE,
  ],
  losing: ["#FED7AA", "#FB923C", "#E8590C", "#AE3A0B", "#6B2410"],
  gaining: [blue[200], blue[400], blue[600], blue[800], DARKEST_BLUE],
  noChange: [NEUTRAL, "#A3A3A3", "#737373", "#404040", "#171717"],
  land: [teal[100], teal[300], teal[500], teal[700], teal[900]],
};

// Light grey would look like a small change on the diverging scale. Use dots
// for missing data, a diagonal hatch for withheld figures and horizontal
// stripes for seats outside the model. Keep tile sizes fixed in screen pixels.
export const NO_DATA_PATTERN_ID = "constituency-no-data-dots";
export const NO_DATA_FILL = `url(#${NO_DATA_PATTERN_ID})`;
export const NO_DATA_DOTS = { background: colors.white, dot: gray[400], tilePx: 5, radiusPx: 1.1 };
export const WITHHELD_PATTERN_ID = "constituency-withheld-hatch";
export const WITHHELD_FILL = `url(#${WITHHELD_PATTERN_ID})`;
export const WITHHELD_HATCH = { background: gray[100], stroke: gray[500], tilePx: 6, strokePx: 2 };
export const NOT_MODELLED_PATTERN_ID = "constituency-not-modelled-stripes";
export const NOT_MODELLED_FILL = `url(#${NOT_MODELLED_PATTERN_ID})`;
export const NOT_MODELLED_STRIPES = { background: colors.white, stroke: gray[500], tilePx: 5, strokePx: 1.5 };

// Which band a figure falls in, counting from the first colour. Bands use
// the file's own figure, so the page and the download agree. A figure on a
// cut-off joins the band further from zero.
export function classOf(value, { cuts, palette }) {
  const passed = cuts.filter((cut) => Math.abs(value) >= cut).length;
  return palette === "change" ? cuts.length + Math.sign(value) * passed : passed;
}

// Every measure's classes are fixed, whatever the file holds, so a colour
// means the same amount in both swaps and one extreme seat can't change it.
export function classesFor({ cuts, palette, formatCut }) {
  const labels = cuts.map(formatCut);
  const range = (i) => (i === cuts.length - 1 ? `${labels[i]} or more` : `${labels[i]} to ${labels[i + 1]}`);
  const names = palette === "change"
    ? [
        ...cuts.map((_, i) => `Lose ${range(i)}`).reverse(),
        `Change of less than ${labels[0]}`,
        ...cuts.map((_, i) => `Gain ${range(i)}`),
      ]
    : [`Under ${labels[0]}`, ...cuts.map((_, i) => range(i))];
  return names.map((label, i) => ({ label, color: PALETTES[palette][i] }));
}

export function bandFor(value, measure) {
  return classesFor(measure)[classOf(value, measure)].label;
}

export function colorFor(value, measure) {
  return PALETTES[measure.palette][classOf(value, measure)];
}

export function classifyRow(row, measureId) {
  if (row?.notModelled) return "not-modelled";
  const figure = row?.[measureId];
  if (figure?.tier === "withheld") return "withheld";
  return Number.isFinite(figure?.value) ? "value" : "missing";
}

export function fillForRow(row, measure) {
  const status = classifyRow(row, measure.id);
  if (status === "not-modelled") return NOT_MODELLED_FILL;
  if (status === "withheld") return WITHHELD_FILL;
  if (status === "missing") return NO_DATA_FILL;
  return colorFor(row[measure.id].value, measure);
}
