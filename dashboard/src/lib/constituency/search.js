export const NO_MATCH_MESSAGE = "No constituency matches that search.";

// Fold accents, case and punctuation so "ynys mon" finds "Ynys Môn",
// "weston super" finds "Weston-super-Mare" and "queens park" finds
// "Queen's Park and Maida Vale". Apostrophes are dropped rather than turned
// into spaces, and "&" reads as "and".
export function normaliseName(text) {
  return String(text ?? "")
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/['‘’`]/g, "")
    .replace(/&/g, " and ")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function matchRank(item, query) {
  const name = normaliseName(item.name);
  if (item.code && item.code.toLowerCase() === query.replace(/ /g, "")) {
    return 0;
  }
  if (name === query) {
    return 0;
  }
  if (name.startsWith(query)) {
    return 1;
  }
  if (` ${name}`.includes(` ${query}`)) {
    return 2;
  }
  if (name.includes(query)) {
    return 3;
  }
  return null;
}

// Items are {code, name}. Returns matches ranked exact or code match first,
// then name prefix, then word prefix, then any substring; ties sort by name.
export function searchConstituencies(items, query, limit = 8) {
  const normalisedQuery = normaliseName(query);
  if (!normalisedQuery) {
    return [];
  }
  const matches = [];
  for (const item of items) {
    const rank = matchRank(item, normalisedQuery);
    if (rank !== null) {
      matches.push({ item, rank });
    }
  }
  matches.sort(
    (a, b) => a.rank - b.rank || a.item.name.localeCompare(b.item.name, "en-GB"),
  );
  const ranked = matches.map((match) => match.item);
  return limit == null ? ranked : ranked.slice(0, limit);
}
