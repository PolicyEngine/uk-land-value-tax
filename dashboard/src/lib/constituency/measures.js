import { formatCompactCurrency, formatCurrency } from "../formatters";
import { bandFor } from "./colorScale";

function percentage(maximumFractionDigits) {
  const format = new Intl.NumberFormat("en-GB", { style: "percent", maximumFractionDigits });
  return (value) => format.format(value);
}

// Fixed cut-offs, chosen to be round and easy to read rather than to fit any
// data. Both swaps use the same ones. The last band has no upper limit. The
// page shows an area's band and never its figure.
const SHARE_CUTS = [0.1, 0.25, 0.5, 0.75];

export const MAP_MEASURES = [
  {
    id: "average_change",
    label: "Average change (£ a year)",
    description: () => "Average yearly change in household net income",
    palette: "change",
    cuts: [50, 200, 500, 1000],
    formatCut: formatCurrency,
  },
  {
    id: "relative_change",
    label: "Change as a share of income",
    description: () => "Change in net income as a share of net income before the reform",
    palette: "change",
    cuts: [0.001, 0.005, 0.01, 0.02],
    formatCut: percentage(1),
  },
  {
    id: "share_gaining",
    label: "Share gaining",
    description: (threshold) => `Share of households gaining more than ${threshold} a year`,
    palette: "gaining",
    cuts: SHARE_CUTS,
    formatCut: percentage(0),
  },
  {
    id: "share_losing",
    label: "Share losing",
    description: (threshold) => `Share of households losing more than ${threshold} a year`,
    palette: "losing",
    cuts: SHARE_CUTS,
    formatCut: percentage(0),
  },
  {
    id: "share_no_change",
    label: "Share with no change",
    description: (threshold) => `Share of households whose net income changes by ${threshold} a year or less`,
    palette: "noChange",
    cuts: SHARE_CUTS,
    formatCut: percentage(0),
  },
];

// Only the development preview shows this one.
export const LAND_MEASURE = {
  id: "mean_land_value_gbp",
  label: "Mean land value",
  description: () => "Mean land value per household, £",
  palette: "land",
  cuts: [50000, 100000, 200000, 400000],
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

// For an interval that includes zero. The band shows the estimate, so the note
// says what else the survey allows, not that the estimate is wrong.
function uncertainMessage(value, { cuts }) {
  if (Math.abs(value) < cuts[0]) return "The survey can’t tell whether households gain or lose on average.";
  return `This is the best estimate, but the survey can’t rule out no change or an average ${value < 0 ? "gain" : "loss"}.`;
}
export const ESTIMATE_MESSAGE = "This estimate is uncertain.";
export const ESTIMATES_NOTE =
  "These estimates are uncertain. They come from a survey, so the true figure for an area could fall in a different band.";

// Use the same words for the tooltip, the accessible map label and every
// table cell. An area with no figure to show never gets a band. Local land
// values have no survey uncertainty or reporting tier.
export function figureParts(figure, measure) {
  if (figure?.tier === "withheld") return [WITHHELD_MESSAGE];
  if (!Number.isFinite(figure?.value)) return ["No data"];
  if (measure === LAND_MEASURE) return [measure.format(figure.value)];
  // An exact zero for everyone is known, so don't blur it into a band.
  const parts = [figure.direction === "no_change" ? "No change" : bandFor(figure.value, measure)];
  if (figure.tier === "approximate") parts.push(APPROXIMATE_MESSAGE);
  if (figure.direction === "too_close_to_call") parts.push(uncertainMessage(figure.value, measure));
  return parts;
}
