import {
  formatCompactCurrency,
  formatCurrency,
  formatPct,
  formatSignedCurrency,
} from "../formatters";

export function formatShare(value) {
  return formatPct(Number(value) * 100, 0);
}

function formatCount(value) {
  return Math.round(Number(value)).toLocaleString("en-GB");
}

// Measures the map can colour by. `scale` picks a diverging scale for changes
// (centred on zero) and a sequential one for levels and shares.
export const MAP_MEASURES = [
  {
    id: "mean_net_change_gbp",
    label: "Mean net change",
    description: "Mean change in household net income, £ a year",
    scale: "diverging",
    format: formatSignedCurrency,
    formatTick: (value) => formatSignedCurrency(value),
  },
  {
    id: "share_better_off",
    label: "Share better off",
    description: "Share of households gaining more than £1 a year",
    scale: "sequential",
    format: formatShare,
    formatTick: formatShare,
  },
  {
    id: "share_worse_off",
    label: "Share worse off",
    description: "Share of households losing more than £1 a year",
    scale: "sequential",
    format: formatShare,
    formatTick: formatShare,
  },
  {
    id: "mean_lvt_gbp",
    label: "Mean land value tax",
    description: "Mean land value tax per household, £ a year",
    scale: "sequential",
    format: formatCurrency,
    formatTick: formatCompactCurrency,
  },
  {
    id: "mean_land_value_gbp",
    label: "Mean land value",
    description: "Mean land value per household, £",
    scale: "sequential",
    format: formatCurrency,
    formatTick: formatCompactCurrency,
  },
];

export const DEFAULT_MEASURE_ID = MAP_MEASURES[0].id;

export function getMeasure(id) {
  return MAP_MEASURES.find((measure) => measure.id === id) ?? MAP_MEASURES[0];
}

// Columns of the table view: every published numeric field.
export const TABLE_COLUMNS = [
  { id: "households", label: "Households", format: formatCount },
  ...MAP_MEASURES.slice(0, 4).map(({ id, label, format }) => ({ id, label, format })),
  { id: "mean_council_tax_gbp", label: "Mean council tax", format: formatCurrency },
  { id: "mean_land_value_gbp", label: "Mean land value", format: formatCurrency },
];

export const NUMERIC_FIELDS = TABLE_COLUMNS.map((column) => column.id);

export const WITHHELD_MESSAGE = "Figure withheld to protect survey respondents";
