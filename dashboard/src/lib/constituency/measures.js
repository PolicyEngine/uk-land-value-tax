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
    description: "Average yearly change in household net income",
    palette: "change",
    cuts: [50, 200, 500, 1000],
    formatCut: formatCurrency,
  },
  {
    id: "relative_change",
    label: "Change as a share of income",
    description: "Change in net income as a share of net income before the reform",
    palette: "change",
    cuts: [0.001, 0.005, 0.01, 0.02],
    formatCut: percentage(1),
  },
  {
    id: "share_gaining",
    label: "Share gaining",
    description: "Share of households gaining more than £1 a year",
    palette: "gaining",
    cuts: SHARE_CUTS,
    formatCut: percentage(0),
  },
  {
    id: "share_losing",
    label: "Share losing",
    description: "Share of households losing more than £1 a year",
    palette: "losing",
    cuts: SHARE_CUTS,
    formatCut: percentage(0),
  },
  {
    id: "share_no_change",
    label: "Share with no change",
    description: "Share of households whose net income changes by £1 a year or less",
    palette: "noChange",
    cuts: SHARE_CUTS,
    formatCut: percentage(0),
  },
];

// Only the development preview shows this one.
export const LAND_MEASURE = {
  id: "mean_land_value_gbp",
  label: "Mean land value",
  description: "Mean land value per household, £",
  palette: "land",
  cuts: [50000, 100000, 200000, 400000],
  format: formatCurrency,
  formatCut: formatCompactCurrency,
};

// The published file decides which measures the page offers.
export function getMeasure(id, measures = MAP_MEASURES) {
  return measures.find((measure) => measure.id === id) ?? measures[0];
}

export const WITHHELD_MESSAGE = "Figure withheld to protect survey respondents";
export const ZERO_CHANGE_MESSAGE =
  "Zero, because the land value tax raises the same revenue as the taxes it replaces. Gains and losses cancel out.";
export const NOT_MODELLED_MESSAGE = "Not modelled";
export const APPROXIMATE_MESSAGE = "Approximate — few households in the survey";
export const UNCERTAIN_MESSAGE = "The survey can’t tell whether households gain or lose on average.";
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
  const parts = [bandFor(figure.value, measure)];
  if (figure.tier === "approximate") parts.push(APPROXIMATE_MESSAGE);
  if (figure.direction === "too_close_to_call") parts.push(UNCERTAIN_MESSAGE);
  return parts;
}
