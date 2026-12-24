// What each swap replaces, from the pipeline's scenarios (see "What the swaps
// cover" in the repository README).
const COUNCIL_TAX =
  "This replaces council tax, less council tax reduction, on main homes only. The model has one bill for each household, so it doesn’t count council tax on second or empty homes.";

export const COVERAGE = {
  council_tax_swap: COUNCIL_TAX,
  council_tax_sdlt_swap:
    `${COUNCIL_TAX} It also replaces residential stamp duty land tax, which covers England and Northern Ireland. Wales and Scotland keep their own taxes on home purchases, and results leave out Northern Ireland, so only purchases in England count. Stamp duty that companies pay on homes is shared out among the households that own them.`,
};

// Both swaps share the land they tax.
export const COVERAGE_NOTE =
  "The land value tax covers more than main homes: it applies to all the land that households in Great Britain own";
export const COMPANY_LAND_NOTE = ", including their share of company land";
