// What each swap replaces. The scenarios in the simulation's swap.py define
// them (pull request 29).
const COUNCIL_TAX =
  "This replaces council tax, less council tax reduction, on main homes only. The model has one bill for each household, so it doesn’t count council tax on second or empty homes.";

const COVERAGE = {
  council_tax_swap: COUNCIL_TAX,
  council_tax_sdlt_swap:
    `${COUNCIL_TAX} It also replaces residential stamp duty land tax, which covers England and Northern Ireland. Wales and Scotland keep their own taxes on home purchases, and results leave out Northern Ireland, so only purchases in England count. Stamp duty that companies pay on homes is shared out among the households that own them.`,
};

const SDLT_METHOD_NOTES = {
  annualised:
    "For households’ own purchases, the model charges each owner the stamp duty on their home multiplied by their yearly chance of buying it.",
  drawn:
    "For households’ own purchases, the model picks this year’s buyers and they carry the whole tax. The shares gaining and losing count that saving for those buyers only.",
};

// Both swaps share the land they tax.
const LAND_NOTE =
  "The land value tax covers more than main homes: it applies to all the land that households in Great Britain own";
const COMPANY_LAND_NOTE = ", including their share of company land";

// The paragraphs that describe a scenario.
export function coverageFor({ reform, sdlt_method }, meta) {
  return [
    COVERAGE[reform],
    ...(sdlt_method ? [SDLT_METHOD_NOTES[sdlt_method]] : []),
    `${LAND_NOTE}${meta.company_land_share > 0 ? COMPANY_LAND_NOTE : ""}.`,
    "The Methodology tab describes an older model run, not these results.",
  ];
}
