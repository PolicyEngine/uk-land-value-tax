function compareNames(a, b) {
  return a.name.localeCompare(b.name, "en-GB", { sensitivity: "base" });
}

function hasValue(row, key) {
  return row[key]?.tier !== "withheld" && Number.isFinite(row[key]?.value);
}

// Sort by name or by a numeric field. Rows without a figure (withheld or
// missing) always go last, whichever way the column is sorted, so a reader
// never mistakes them for the top or bottom of the range. Pass `bandOf` to sort
// by band and then name, so the order says nothing more than the band does.
export function sortRows(rows, key = "name", direction = "asc", bandOf = (value) => value) {
  const sign = direction === "desc" ? -1 : 1;
  return [...rows].sort((a, b) => {
    // Keep seats outside the model together below the sorted results.
    if (a.notModelled || b.notModelled) {
      if (a.notModelled && b.notModelled) return compareNames(a, b);
      return a.notModelled ? 1 : -1;
    }
    if (key === "name") {
      return sign * compareNames(a, b);
    }
    const aHas = hasValue(a, key);
    const bHas = hasValue(b, key);
    if (aHas !== bHas) {
      return aHas ? -1 : 1;
    }
    const difference = aHas ? bandOf(a[key].value) - bandOf(b[key].value) : 0;
    if (difference) return sign * difference;
    return compareNames(a, b);
  });
}

export function nextSortState(current, key) {
  if (current.key !== key) {
    return { key, direction: key === "name" ? "asc" : "desc" };
  }
  return { key, direction: current.direction === "asc" ? "desc" : "asc" };
}
