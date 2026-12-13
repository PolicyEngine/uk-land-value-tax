function compareNames(a, b) {
  return a.name.localeCompare(b.name, "en-GB", { sensitivity: "base" });
}

function hasValue(row, key) {
  return !row.withheld && typeof row[key] === "number" && Number.isFinite(row[key]);
}

// Sort by name or by a numeric field. Rows without a figure (withheld or
// missing) always go last, whichever way the column is sorted, so a reader
// never mistakes them for the top or bottom of the range.
export function sortRows(rows, key = "name", direction = "asc") {
  const sign = direction === "desc" ? -1 : 1;
  return [...rows].sort((a, b) => {
    if (key === "name") {
      return sign * compareNames(a, b);
    }
    const aHas = hasValue(a, key);
    const bHas = hasValue(b, key);
    if (aHas !== bHas) {
      return aHas ? -1 : 1;
    }
    if (aHas && a[key] !== b[key]) {
      return sign * (a[key] - b[key]);
    }
    return compareNames(a, b);
  });
}

export function nextSortState(current, key) {
  if (current.key !== key) {
    return { key, direction: key === "name" ? "asc" : "desc" };
  }
  return { key, direction: current.direction === "asc" ? "desc" : "asc" };
}
