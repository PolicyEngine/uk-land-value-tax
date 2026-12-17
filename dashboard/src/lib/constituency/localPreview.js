// Only the development file picker reads this format. A missing household
// count leaves a null mean, which the map shows as no data.
export function checkMicrocosmCommit(commit) {
  if (typeof commit !== "string" || !/^[0-9a-f]{7,40}(\+dirty)?$/.test(commit)) {
    throw new Error("The Microcosm commit is not a git sha");
  }
}

export function readLocalPreview(parsed, geojson) {
  if (!Array.isArray(parsed?.rows) || parsed.rows.length === 0 || Object.keys(parsed).length !== 2) {
    throw new Error("Expected a local land preview with a Microcosm commit and constituency rows");
  }
  checkMicrocosmCommit(parsed.microcosm_commit);
  const names = new Map(geojson.features.map(({ properties }) => [properties.code, properties.name]));
  const seen = new Set();
  for (const row of parsed.rows) {
    if (!row || Object.keys(row).length !== 3 || !names.has(row.code) || names.get(row.code) !== row.name) {
      throw new Error("Expected a July 2024 constituency code and name and a mean land value");
    }
    if (seen.has(row.code)) throw new Error("Duplicate constituency in local preview");
    seen.add(row.code);
    const mean = row.mean_land_value_gbp;
    if (mean !== null && (!Number.isFinite(mean) || mean < 0)) {
      throw new Error("Expected a non-negative mean land value or null");
    }
  }
  return parsed;
}
