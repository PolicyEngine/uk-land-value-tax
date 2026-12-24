import { viewBoxForFeatures } from "./geometry";
import { regionFor, REGION_NAMES } from "./regions";

export const LONDON = "E12000007";

// Cities whose seats all start with the city's name. London is a region.
const CITIES = [
  "Birmingham", "Bristol", "Cardiff", "Edinburgh", "Glasgow", "Leeds", "Liverpool",
  "Manchester", "Newcastle upon Tyne", "Nottingham", "Sheffield",
];

export function londonFeatures(features) {
  return features.filter((feature) => regionFor(feature.code) === LONDON);
}

// The regions and cities a reader can zoom to, each with its viewBox.
export function zoomPlaces(features) {
  function places(entries, contains) {
    return entries.flatMap(([id, name]) => {
      const inside = features.filter((feature) => contains(feature, id));
      return inside.length ? [{ id, name, viewBox: viewBoxForFeatures(inside) }] : [];
    });
  }
  return {
    regions: places(Object.entries(REGION_NAMES), ({ code }, id) => regionFor(code) === id),
    cities: places(CITIES.map((city) => [city, city]), ({ name }, city) => name.startsWith(`${city} `)),
  };
}
