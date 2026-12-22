import {
  formatCompactCurrency,
  formatCurrency,
  formatSignedCurrency,
} from "../formatters";

function percentage(signed) {
  const format = new Intl.NumberFormat("en-GB", {
    style: "percent",
    maximumFractionDigits: 2,
    signDisplay: signed ? "exceptZero" : "auto",
  });
  return (value) => format.format(value).replace("-", "−");
}

const formatShare = percentage(false);

// Array.map supplies the full set of ticks, so all labels use the same
// precision. A step such as 1.25 needs up to three significant digits.
function tickFormatter({ percent = false, signed = false } = {}) {
  return (value, _index, ticks = [value]) => {
    if (!percent && !signed && Math.abs(value) >= 1000) return formatCompactCurrency(value);
    const step = ticks.length > 1 ? ticks[1] - ticks[0] : Math.abs(value);
    const spacing = percent ? step * 100 : step;
    const decimals = spacing > 0 ? Math.max(0, 2 - Math.floor(Math.log10(spacing))) : 0;
    return value.toLocaleString("en-GB", {
      style: percent ? "percent" : "currency",
      currency: "GBP",
      signDisplay: signed ? "exceptZero" : "auto",
      minimumFractionDigits: 0,
      maximumFractionDigits: Math.min(20, decimals),
    }).replace("-", "−");
  };
}

export const MAP_MEASURES = [
  {
    id: "average_change",
    label: "Average change (£ a year)",
    description: "Average yearly change in household net income",
    scale: "diverging",
    format: formatSignedCurrency,
    formatTick: tickFormatter({ signed: true }),
  },
  {
    id: "relative_change",
    label: "Change as a share of income",
    description: "Change in net income as a share of net income before the reform",
    scale: "diverging",
    format: percentage(true),
    formatTick: tickFormatter({ percent: true, signed: true }),
  },
  {
    id: "share_gaining",
    label: "Share gaining",
    description: "Share of households gaining more than £1 a year",
    scale: "sequential",
    format: formatShare,
    formatTick: tickFormatter({ percent: true }),
  },
  {
    id: "share_losing",
    label: "Share losing",
    description: "Share of households losing more than £1 a year",
    scale: "sequential",
    format: formatShare,
    formatTick: tickFormatter({ percent: true }),
  },
  {
    id: "share_no_change",
    label: "Share with no change",
    description: "Share of households whose net income changes by £1 a year or less",
    scale: "sequential",
    format: formatShare,
    formatTick: tickFormatter({ percent: true }),
  },
];

export const LAND_MEASURE = {
  id: "mean_land_value_gbp",
  label: "Mean land value",
  description: "Mean land value per household, £",
  scale: "sequential",
  format: formatCurrency,
  formatTick: tickFormatter(),
};

export function getMeasure(id) {
  return MAP_MEASURES.find((measure) => measure.id === id) ?? MAP_MEASURES[0];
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
