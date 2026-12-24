import { formatCompactCurrency, formatCurrency } from "../formatters";

// Round half away from zero, so a loss and a gain of the same size match.
function rounder(perUnit, step = 1) {
  return (value) => (Math.sign(value) * Math.round((Math.abs(value) * perUnit) / step) * step) / perUnit || 0;
}

// Show no more detail than the survey supports: £10, a whole percentage point
// for shares of households and a tenth of one for changes in income. The
// download keeps the file's own figures.
const toTenPounds = rounder(1, 10);
const toPercent = rounder(100);
const toTenthOfPercent = rounder(1000);

function formatter(round, options) {
  const format = new Intl.NumberFormat("en-GB", options);
  return (value) => format.format(round(value)).replace("-", "−");
}

const formatShare = formatter(toPercent, { style: "percent" });
const formatShareOfIncome = { style: "percent", maximumFractionDigits: 1 };

// Fixed cut-offs, chosen to be round and easy to read rather than to fit any
// data. Both swaps use the same ones. The last class has no upper limit.
const SHARE_CUTS = [0.1, 0.25, 0.5, 0.75];

export const MAP_MEASURES = [
  {
    id: "average_change",
    label: "Average change (£ a year)",
    description: () => "Average yearly change in household net income",
    palette: "change",
    cuts: [50, 200, 500, 1000],
    round: toTenPounds,
    format: formatter(toTenPounds, {
      style: "currency", currency: "GBP", maximumFractionDigits: 0, signDisplay: "exceptZero",
    }),
    formatCut: formatCurrency,
  },
  {
    id: "relative_change",
    label: "Change as a share of income",
    description: () => "Change in net income as a share of net income before the reform",
    palette: "change",
    cuts: [0.001, 0.005, 0.01, 0.02],
    round: toTenthOfPercent,
    format: formatter(toTenthOfPercent, { ...formatShareOfIncome, signDisplay: "exceptZero" }),
    formatCut: formatter(toTenthOfPercent, formatShareOfIncome),
  },
  {
    id: "share_gaining",
    label: "Share gaining",
    description: (threshold) => `Share of households gaining more than ${threshold} a year`,
    palette: "gaining",
    cuts: SHARE_CUTS,
    round: toPercent,
    format: formatShare,
    formatCut: formatShare,
  },
  {
    id: "share_losing",
    label: "Share losing",
    description: (threshold) => `Share of households losing more than ${threshold} a year`,
    palette: "losing",
    cuts: SHARE_CUTS,
    round: toPercent,
    format: formatShare,
    formatCut: formatShare,
  },
  {
    id: "share_no_change",
    label: "Share with no change",
    description: (threshold) => `Share of households whose net income changes by ${threshold} a year or less`,
    palette: "noChange",
    cuts: SHARE_CUTS,
    round: toPercent,
    format: formatShare,
    formatCut: formatShare,
  },
];

// Only the development preview shows this one.
export const LAND_MEASURE = {
  id: "mean_land_value_gbp",
  label: "Mean land value",
  description: () => "Mean land value per household, £",
  palette: "land",
  cuts: [50000, 100000, 200000, 400000],
  round: rounder(1),
  format: formatCurrency,
  formatCut: formatCompactCurrency,
};

// The change a household must see to count as gaining or losing, from the
// file's metadata. Only the land preview has no metadata.
export function thresholdLabel(meta) {
  return meta?.disclosure.change_tolerance.toLocaleString("en-GB", {
    style: "currency", currency: "GBP", trailingZeroDisplay: "stripIfInteger",
  });
}

// The published file decides which measures the page offers.
export function getMeasure(id, measures = MAP_MEASURES) {
  return measures.find((measure) => measure.id === id) ?? measures[0];
}

export const WITHHELD_MESSAGE = "Figure withheld to protect survey respondents";
export const ZERO_CHANGE_MESSAGE =
  "Zero, because the land value tax raises the same revenue as the taxes it replaces. Gains and losses cancel out.";
export const NOT_MODELLED_MESSAGE = "Not modelled";
export const APPROXIMATE_MESSAGE = "Approximate — few households in the survey";
export const UNCERTAIN_MESSAGE =
  "The interval includes zero, so the survey can’t tell whether households gain or lose on average.";

// Use the same words for the tooltip, the accessible map label and every
// table cell. Local land values have no survey interval or reporting tier.
export function figureParts(figure, measure) {
  if (figure?.tier === "withheld") return [WITHHELD_MESSAGE];
  if (!Number.isFinite(figure?.value)) return ["No data"];
  const parts = [measure.format(figure.value)];
  if (measure === LAND_MEASURE) return parts;
  parts.push(`90% interval from ${measure.format(figure.lo)} to ${measure.format(figure.hi)}`);
  if (figure.tier === "approximate") parts.push(APPROXIMATE_MESSAGE);
  if (figure.direction === "too_close_to_call") parts.push(UNCERTAIN_MESSAGE);
  if (figure.direction === "no_change") parts.push("No change");
  return parts;
}
