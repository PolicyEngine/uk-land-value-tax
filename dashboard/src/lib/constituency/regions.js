import regions from "./westminster_2024_regions.json";

// Region codes used by policyengine.disclosure, including country codes
// for Wales, Scotland and Northern Ireland.
export const REGION_NAMES = {
  E12000001: "North East",
  E12000002: "North West",
  E12000003: "Yorkshire and the Humber",
  E12000004: "East Midlands",
  E12000005: "West Midlands",
  E12000006: "East of England",
  E12000007: "London",
  E12000008: "South East",
  E12000009: "South West",
  W92000004: "Wales",
  S92000003: "Scotland",
  N92000002: "Northern Ireland",
};

export function regionFor(code) {
  return Object.hasOwn(regions, code) ? regions[code] : undefined;
}
