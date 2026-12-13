import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { normaliseName, searchConstituencies } from "../src/lib/constituency/search.js";
import { nextSortState, sortRows } from "../src/lib/constituency/sortRows.js";

const fixture = JSON.parse(
  readFileSync(path.resolve(import.meta.dir, "../public/data/constituency_results.json"), "utf8"),
);

const items = [
  { code: "E14000010", name: "Bath" },
  { code: "E14000011", name: "North East Bath" },
  { code: "E14000012", name: "Bathgate Synthetic" },
  { code: "E14000013", name: "Weston-super-Mare" },
  { code: "W07000112", name: "Ynys Môn" },
  { code: "E14000014", name: "Sheffield Hallam" },
];

describe("search by constituency name", () => {
  test("folds case, accents and punctuation", () => {
    expect(normaliseName("Ynys Môn")).toBe("ynys mon");
    expect(normaliseName("Weston-super-Mare")).toBe("weston super mare");
    expect(searchConstituencies(items, "ynys mon").map((i) => i.name)).toEqual(["Ynys Môn"]);
    expect(searchConstituencies(items, "WESTON SUPER").map((i) => i.name)).toEqual(["Weston-super-Mare"]);
  });

  test("drops apostrophes instead of splitting words at them", () => {
    const named = [{ code: "E14001435", name: "Queen's Park and Maida Vale" }];
    expect(normaliseName("Queen's Park")).toBe("queens park");
    expect(normaliseName("Queen’s Park")).toBe("queens park");
    for (const query of ["Queens Park and Maida Vale", "queen's park", "Queen’s", "queens"]) {
      expect(searchConstituencies(named, query).map((i) => i.name)).toEqual([
        "Queen's Park and Maida Vale",
      ]);
    }
  });

  test("ranks exact, then prefix, then word prefix, then substring", () => {
    expect(searchConstituencies(items, "bath").map((i) => i.name)).toEqual([
      "Bath",
      "Bathgate Synthetic",
      "North East Bath",
    ]);
    expect(searchConstituencies(items, "allam").map((i) => i.name)).toEqual(["Sheffield Hallam"]);
  });

  test("finds a constituency by its code", () => {
    expect(searchConstituencies(items, "w07000112").map((i) => i.name)).toEqual(["Ynys Môn"]);
  });

  test("returns nothing for an empty query and respects the limit", () => {
    expect(searchConstituencies(items, "  ")).toEqual([]);
    expect(searchConstituencies(items, "a", 2)).toHaveLength(2);
    expect(searchConstituencies(items, "a", null).length).toBeGreaterThan(2);
  });

  test("finds every fixture constituency by its own name", () => {
    for (const row of fixture.rows) {
      expect(searchConstituencies(fixture.rows, row.name)[0].code).toBe(row.code);
    }
  });
});

describe("sortable table", () => {
  const rows = [
    { code: "1", name: "Charlie", withheld: false, mean_lvt_gbp: 300 },
    { code: "2", name: "alpha", withheld: false, mean_lvt_gbp: 100 },
    { code: "3", name: "Bravo", withheld: true, mean_lvt_gbp: null },
    { code: "4", name: "Delta", withheld: false, mean_lvt_gbp: null },
    { code: "5", name: "Echo", withheld: false, mean_lvt_gbp: 300 },
  ];

  test("sorts names case-insensitively in both directions", () => {
    expect(sortRows(rows, "name", "asc").map((r) => r.name)).toEqual([
      "alpha", "Bravo", "Charlie", "Delta", "Echo",
    ]);
    expect(sortRows(rows, "name", "desc").map((r) => r.name)).toEqual([
      "Echo", "Delta", "Charlie", "Bravo", "alpha",
    ]);
  });

  test("puts rows without a figure last in either direction", () => {
    expect(sortRows(rows, "mean_lvt_gbp", "asc").map((r) => r.name)).toEqual([
      "alpha", "Charlie", "Echo", "Bravo", "Delta",
    ]);
    expect(sortRows(rows, "mean_lvt_gbp", "desc").map((r) => r.name)).toEqual([
      "Charlie", "Echo", "alpha", "Bravo", "Delta",
    ]);
  });

  test("does not change the input", () => {
    const before = rows.map((r) => r.code);
    sortRows(rows, "mean_lvt_gbp", "desc");
    expect(rows.map((r) => r.code)).toEqual(before);
  });

  test("a new column sorts names A to Z and figures high to low, then toggles", () => {
    expect(nextSortState({ key: "name", direction: "asc" }, "mean_lvt_gbp")).toEqual({
      key: "mean_lvt_gbp",
      direction: "desc",
    });
    expect(nextSortState({ key: "mean_lvt_gbp", direction: "desc" }, "mean_lvt_gbp")).toEqual({
      key: "mean_lvt_gbp",
      direction: "asc",
    });
    expect(nextSortState({ key: "mean_lvt_gbp", direction: "desc" }, "name")).toEqual({
      key: "name",
      direction: "asc",
    });
  });
});
