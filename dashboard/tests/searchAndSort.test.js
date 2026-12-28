import { describe, expect, test } from "bun:test";
import { classOf } from "../src/lib/constituency/colorScale.js";
import { getMeasure } from "../src/lib/constituency/measures.js";
import { first } from "./fixtures/illustrativeResults";
import { normaliseName, searchConstituencies } from "../src/lib/constituency/search.js";
import { nextSortState, sortRows } from "../src/lib/constituency/sortRows.js";

const constituencies = [...first.constituency.values()];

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

  test("reads & as and", () => {
    const named = [{ code: "W07000090", name: "Cardiff South and Penarth" }];
    for (const query of ["cardiff south & penarth", "South&Penarth", "south and pen"]) {
      expect(searchConstituencies(named, query)).toEqual(named);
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
    for (const row of constituencies) {
      expect(searchConstituencies(constituencies, row.name)[0].code).toBe(row.code);
    }
  });
});

describe("sortable table", () => {
  test("sorting by band doesn't reveal the order within a band", () => {
    const seats = [["Bravo", 180], ["Alpha", 60], ["Delta", -300], ["Charlie", 120]]
      .map(([name, value]) => ({ code: name, name, average_change: { tier: "reported", value } }));
    const bandOf = (value) => classOf(value, getMeasure("average_change"));
    const names = (direction) => sortRows(seats, "average_change", direction, bandOf).map(({ name }) => name);
    expect(names("asc")).toEqual(["Delta", "Alpha", "Bravo", "Charlie"]);
    expect(names("desc")).toEqual(["Alpha", "Bravo", "Charlie", "Delta"]);
  });

  const rows = [
    { code: "1", name: "Charlie", average_change: { tier: "reported", value: 300 } },
    { code: "2", name: "alpha", average_change: { tier: "reported", value: 100 } },
    { code: "3", name: "Bravo", average_change: { tier: "withheld" } },
    { code: "4", name: "Delta" },
    { code: "5", name: "Echo", average_change: { tier: "reported", value: 300 } },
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
    expect(sortRows(rows, "average_change", "asc").map((r) => r.name)).toEqual([
      "alpha", "Charlie", "Echo", "Bravo", "Delta",
    ]);
    expect(sortRows(rows, "average_change", "desc").map((r) => r.name)).toEqual([
      "Charlie", "Echo", "alpha", "Bravo", "Delta",
    ]);
  });

  test("keeps seats outside the model below all sorted results", () => {
    const outside = [
      { code: "N05000001", name: "Belfast East", notModelled: true },
      { code: "N05000002", name: "Belfast North", notModelled: true },
    ];
    const mixed = [outside[1], ...rows, outside[0]];
    for (const key of ["name", "average_change"]) {
      for (const direction of ["asc", "desc"]) {
        expect(sortRows(mixed, key, direction)).toEqual([...sortRows(rows, key, direction), ...outside]);
      }
    }
  });

  test("does not change the input", () => {
    const before = rows.map((r) => r.code);
    sortRows(rows, "average_change", "desc");
    expect(rows.map((r) => r.code)).toEqual(before);
  });

  test("a new column sorts names A to Z and figures high to low, then toggles", () => {
    expect(nextSortState({ key: "name", direction: "asc" }, "average_change")).toEqual({
      key: "average_change",
      direction: "desc",
    });
    expect(nextSortState({ key: "average_change", direction: "desc" }, "average_change")).toEqual({
      key: "average_change",
      direction: "asc",
    });
    expect(nextSortState({ key: "average_change", direction: "desc" }, "name")).toEqual({
      key: "name",
      direction: "asc",
    });
  });
});
