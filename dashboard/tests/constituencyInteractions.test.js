import { afterAll, beforeAll, expect, mock, spyOn, test } from "bun:test";
import { createHash } from "node:crypto";
import ConstituencyView from "../src/components/constituency/ConstituencyView";
import ConstituencyMap from "../src/components/constituency/ConstituencyMap";
import ConstituencySearch from "../src/components/constituency/ConstituencySearch";
import ConstituencyTable from "../src/components/constituency/ConstituencyTable";
import ConstituencyTab, { loadConstituencies } from "../src/components/constituency/ConstituencyTab";
import { readResults } from "../src/lib/constituency/contract";
import { prepareMapFeatures, viewBoxForFeature } from "../src/lib/constituency/geometry";
import { searchConstituencies } from "../src/lib/constituency/search";
import { WITHHELD_MESSAGE } from "../src/lib/constituency/measures";
import { illustrativeCsv, illustrativeMeta } from "../scripts/make_illustrative_constituency_fixture";
import SelectedDetails from "../src/components/constituency/SelectedDetails";

// Run the actual event handlers in Bun. Each component instance keeps its
// hook values between renders. Supply measured rectangles in place of a DOM.
const react = { ...await import("react") };
let active;

function instance(Component, onUpdate) {
  const state = [];
  return (props) => {
    active = { state, index: 0, onUpdate };
    return Component(props);
  };
}

function stateHook(initial) {
  const { state, onUpdate } = active;
  const i = active.index++;
  if (!(i in state)) state[i] = typeof initial === "function" ? initial() : initial;
  return [state[i], (next) => {
    state[i] = typeof next === "function" ? next(state[i]) : next;
    onUpdate?.();
  }];
}

beforeAll(() => {
  mock.module("react", () => ({
    ...react,
    useState: stateHook,
    useMemo: (fn) => fn(),
    useId: () => "id",
    useRef: (current) => stateHook({ current })[0],
    useEffect: (fn) => { active.effect = fn; },
    useLayoutEffect: (fn) => { active.layout = fn; },
  }));
});

afterAll(() => mock.module("react", () => react));

function elements(tree) {
  if (Array.isArray(tree)) return tree.flatMap(elements);
  if (!tree?.props) return [];
  return [tree, ...elements(tree.props.children)];
}

function propsOf(tree, type) {
  return elements(tree).find((element) => element.type === type).props;
}

const rows = [
  { code: "E14001063", name: "Synthetic East", average_change: { tier: "withheld" } },
  { code: "S14000060", name: "Synthetic West", average_change: { tier: "reported", value: 11, lo: 10, hi: 12 } },
];
const geojson = {
  features: rows.map(({ code, name }, i) => {
    const n = i * 2000;
    return {
      properties: { code, name },
      geometry: { type: "Polygon", coordinates: [[[n, n], [n + 10, n], [n, n + 10], [n, n]]] },
    };
  }),
};

function releaseMeta(csv) {
  return illustrativeMeta(createHash("sha256").update(csv).digest("hex"));
}

const csv = [...illustrativeCsv(geojson)].join("");
const meta = releaseMeta(csv);
const data = {
  meta,
  outcomes: ["average_change", "relative_change", "share_gaining", "share_losing", "share_no_change"],
  byReform: new Map(meta.scenarios.map(({ reform }, i) => [reform, {
    constituency: new Map(rows.map((row) => [row.code, i ? {
      ...row, share_gaining: { tier: "reported", value: 0.22, lo: 0.11, hi: 0.33 },
    } : row])),
  }])),
};
const preview = {
  microcosm_commit: "abcdef1",
  rows: [{ code: rows[0].code, name: rows[0].name, mean_land_value_gbp: 111111 }],
};

function start(local, params = "tab=constituencies") {
  const renderView = instance(ConstituencyView);
  const renderMap = instance(ConstituencyMap);
  const prepared = prepareMapFeatures(geojson);
  let searchParams = new URLSearchParams(params);
  // The browser's history, so tests can go back.
  const past = [];
  const view = () => renderView({
    data: local ? null : data,
    preview: local,
    map: prepared,
    searchParams,
    onNavigate: (url, { replace = false } = {}) => {
      if (!replace) past.push(searchParams);
      searchParams = new URL(url, "https://example.com").searchParams;
    },
  });
  const search = () => propsOf(view(), ConstituencySearch);
  const choose = (row) => {
    const { items, onQueryChange, onSelect } = search();
    const match = searchConstituencies(items, row.name)[0];
    onQueryChange(match.name);
    onSelect(match.code);
  };
  function toggle(label) {
    const controls = elements(view()).find((e) => e.props.choices?.some((choice) => choice.label === label));
    elements(controls.type(controls.props)).find((e) => e.props.children === label).props.onClick();
  }
  const map = () => renderMap(propsOf(view(), ConstituencyMap));
  const svg = () => propsOf(map(), "svg");
  const tabStop = () => elements(map()).find((e) => e.props.tabbableCode).props.tabbableCode;
  function focus() {
    const code = tabStop();
    svg().onFocus({ target: { getAttribute: () => code } });
  }
  function expectFrame(row) {
    const { features, fullViewBox } = propsOf(view(), ConstituencyMap);
    const feature = features.find((f) => f.code === row.code);
    expect(svg().viewBox).toBe(viewBoxForFeature(feature, fullViewBox).join(" "));
    expect(tabStop()).toBe(row.code);
  }
  return { view, search, choose, toggle, map, svg, focus, expectFrame, params: () => searchParams,
    steps: () => past.length,
    back() {
      searchParams = past.pop();
      view(); // React renders again as soon as the view follows the link.
    },
  };
}

test("a table search replaces the previous map selection, frame and tab stop", () => {
  const { view, choose, toggle, expectFrame } = start();
  choose(rows[0]);
  expectFrame(rows[0]);
  toggle("Table");
  choose(rows[1]);
  expect(propsOf(view(), ConstituencyTable).selectedCode).toBe(rows[1].code);
  toggle("Map");
  expectFrame(rows[1]);
});

test("tabbing back after a search keeps the new selection in view", () => {
  const { choose, focus, svg, expectFrame } = start();
  choose(rows[0]);
  focus();
  svg().ref.current = { contains: () => false };
  svg().onBlur({ relatedTarget: null });
  choose(rows[1]);
  focus();
  expectFrame(rows[1]);
});

test("repeating a search frames the selection again after a manual zoom", () => {
  const { choose, map, svg, expectFrame } = start();
  choose(rows[1]);
  const before = svg().viewBox;
  elements(map()).find((e) => e.props["aria-label"] === "Zoom in").props.onClick();
  expect(svg().viewBox).not.toBe(before);
  choose(rows[1]);
  expectFrame(rows[1]);
});

test("a map click clears a stale table filter and a table row frames its constituency", () => {
  const { choose, toggle, view, svg, expectFrame, params } = start();
  choose(rows[0]);
  svg().onClick({ target: { getAttribute: () => rows[1].code } });
  toggle("Table");
  const table = propsOf(view(), ConstituencyTable);
  expect(table.rows).toEqual(rows);
  expect(table.selectedCode).toBe(rows[1].code);
  table.onShowOnMap(rows[0].code);
  expect(params().get("view")).toBe("map");
  expectFrame(rows[0]);
});

test("a partial local preview only suggests constituencies the table can display", () => {
  const { view, toggle, search, choose } = start(preview);
  toggle("Table");
  expect(searchConstituencies(search().items, rows[1].name)).toEqual([]);
  choose(rows[0]);
  expect(propsOf(view(), ConstituencyTable).rows.map((row) => row.code)).toEqual([rows[0].code]);
});

for (const [viewport, width] of [[320, 232], [375, 287], [1280, 800]]) {
  test(`the withheld tooltip stays in the map at ${viewport}px`, () => {
    const { choose, focus, map, svg } = start();
    const height = 630;
    choose(rows[0]);
    map().props.ref.current = { getBoundingClientRect: () => ({ width, height, left: 0, top: 0 }) };
    focus();
    function checkTooltip(w, h) {
      const tip = elements(map()).find((e) => e.props.role === "presentation");
      expect(tip.props.children[1].props.children).toBe(WITHHELD_MESSAGE);
      const style = {};
      tip.props.ref.current = { getBoundingClientRect: () => ({ width: w, height: h }), style };
      active.layout();
      expect(parseFloat(style.left)).toBeGreaterThanOrEqual(0);
      expect(parseFloat(style.left) + w).toBeLessThanOrEqual(width);
      expect(parseFloat(style.top)).toBeGreaterThanOrEqual(0);
      expect(parseFloat(style.top) + h).toBeLessThanOrEqual(height);
    }
    checkTooltip(220, 96);
    for (const clientX of [0, width / 2, width]) {
      for (const clientY of [0, height]) {
        svg().onPointerMove({ clientX, clientY, target: { getAttribute: () => rows[0].code } });
        checkTooltip(198, 112);
      }
    }
  });
}

test("a finger moving up or down leaves a zoomed map still, and moving sideways drags it", () => {
  const { choose, map, svg } = start();
  choose(rows[0]);
  map();
  svg().ref.current = { getBoundingClientRect: () => ({ width: 300, height: 600 }) };
  const before = svg().viewBox;
  expect(svg().style.touchAction).toBe("pan-y");
  const touch = (clientX, clientY) => ({ clientX, clientY, pointerType: "touch", pointerId: 1, button: 0 });
  svg().onPointerDown(touch(100, 100));
  svg().onPointerMove(touch(102, 140));
  expect(svg().viewBox).toBe(before);
  svg().onPointerCancel();
  svg().onPointerDown(touch(100, 100));
  svg().onPointerMove(touch(140, 102));
  expect(svg().viewBox).not.toBe(before);
});

test("loading a local file remounts the results and preserves the picker confirmation", async () => {
  const previous = process.env.NODE_ENV;
  process.env.NODE_ENV = "development";
  try {
    const tab = instance(ConstituencyTab);
    tab();
    // Stand in for the completed results and boundary fetches.
    active.state[0] = { status: "ready", data, geojson };
    const [picker, published] = tab().props.children;
    const renderPicker = instance(picker.type);
    const file = { name: "synthetic.json", text: async () => JSON.stringify(preview) };
    await propsOf(renderPicker(picker.props), "input").onChange({ target: { files: [file] } });
    const [nextPicker, local] = tab().props.children;
    expect(local.key).not.toBe(published.key);
    expect(local.props.data).toBeNull();
    expect(local.props.preview).toEqual(preview);
    expect(nextPicker.type).toBe(picker.type);
    expect(nextPicker.key).toBe(picker.key);
    const status = elements(renderPicker(nextPicker.props)).find((e) => e.props.role === "status");
    expect(status.props.children).toContain("Showing synthetic.json");
  } finally {
    if (previous === undefined) delete process.env.NODE_ENV;
    else process.env.NODE_ENV = previous;
  }
});

test("scenario and measure links keep the search, selection, frame and tab stop", () => {
  const { view, choose, toggle, expectFrame, params, search } = start();
  choose(rows[1]);
  toggle(meta.scenarios[1].label);
  toggle("Share gaining");
  expectFrame(rows[1]);
  expect(search().query).toBe(rows[1].name);
  expect(Object.fromEntries(params())).toEqual({
    tab: "constituencies", scenario: "council_tax_sdlt_swap", measure: "share_gaining", view: "map",
    constituency: rows[1].code,
  });
  const details = propsOf(view(), SelectedDetails);
  expect(details.code).toBe(rows[1].code);
  expect(details.scenario).toBe(meta.scenarios[1]);
  expect(details.measure.id).toBe("share_gaining");
  toggle("Table");
  const table = propsOf(view(), ConstituencyTable);
  expect(table.selectedCode).toBe(rows[1].code);
  expect(table.rows[0].share_gaining.value).toBe(0.22);
  expect(table.columns[0].id).toBe("share_gaining");
  expect(params().get("view")).toBe("table");
  const reopened = start(null, params().toString());
  const linkedTable = propsOf(reopened.view(), ConstituencyTable);
  expect(linkedTable.columns[0].id).toBe("share_gaining");
  expect(linkedTable.rows[0].share_gaining.value).toBe(0.22);
  // The link opens on the same constituency, and the map frames it.
  expect(linkedTable.selectedCode).toBe(rows[1].code);
  expect(propsOf(reopened.view(), SelectedDetails).code).toBe(rows[1].code);
  reopened.toggle("Map");
  reopened.expectFrame(rows[1]);
  toggle(meta.scenarios[0].label);
  expect(params().get("view")).toBe("table");
  toggle("Share losing");
  expect(params().get("view")).toBe("table");
  expect(propsOf(view(), ConstituencyTable).selectedCode).toBe(rows[1].code);
  toggle("Map");
  expect(params().get("view")).toBe("map");
  expectFrame(rows[1]);
});

test("old or missing URL choices are replaced together and valid links reopen", () => {
  const { view, params } = start(null, "tab=constituencies&scenario=old&measure=missing&view=chart&constituency=E14000000&keep=yes");
  view();
  active.effect();
  expect(Object.fromEntries(params())).toEqual({
    tab: "constituencies", scenario: "council_tax_swap", measure: "average_change", view: "map", keep: "yes",
  });
  const linked = start(null, "tab=constituencies&scenario=council_tax_sdlt_swap&measure=share_gaining");
  const map = propsOf(linked.view(), ConstituencyMap);
  expect(map.measure.id).toBe("share_gaining");
  expect(map.rowsByCode.get(rows[0].code).share_gaining.value).toBe(0.22);
  linked.view();
  active.effect();
  expect(linked.params().get("view")).toBe("map");
});

test("zooming to a region changes the view, not the selection, until the next choice", () => {
  const { choose, view, map, svg, expectFrame } = start();
  choose(rows[0]);
  function picker() {
    const element = elements(map()).find((e) => e.props.onPick);
    return element.props;
  }
  expect(picker().value).toBe("other");
  const [region] = picker().places.regions.filter(({ name }) => name === "Scotland");
  picker().onPick(region.id);
  expect(svg().viewBox).toBe(region.viewBox.join(" "));
  expect(picker().value).toBe(region.id);
  expect(propsOf(view(), SelectedDetails).code).toBe(rows[0].code);
  picker().onPick("");
  expect(svg().viewBox).toBe(propsOf(view(), ConstituencyMap).fullViewBox.join(" "));
  expect(picker().value).toBe("");
  choose(rows[1]);
  expectFrame(rows[1]);
});

test("Back undoes one choice at a time and the page follows it", () => {
  const { choose, toggle, view, params, steps, back, expectFrame, search } = start();
  view();
  active.effect(); // Filling in the first link isn't a step.
  expect(steps()).toBe(0);
  choose(rows[0]);
  choose(rows[1]);
  toggle(meta.scenarios[1].label);
  toggle("Share losing");
  toggle("Table");
  expect(steps()).toBe(5);
  toggle("Table"); // Nothing changed.
  expect(steps()).toBe(5);
  back();
  expect(propsOf(view(), ConstituencyMap).measure.id).toBe("share_losing");
  back();
  expect(propsOf(view(), ConstituencyMap).measure.id).toBe("average_change");
  back();
  expect(propsOf(view(), SelectedDetails).scenario).toBe(meta.scenarios[0]);
  expectFrame(rows[1]);
  back();
  expect(propsOf(view(), SelectedDetails).code).toBe(rows[0].code);
  expect(search().query).toBe("");
  expectFrame(rows[0]);
  back();
  expect(elements(view()).some((e) => e.type === SelectedDetails)).toBe(false);
  expect(params().has("constituency")).toBe(false);
});

test("clearing the selection removes it from the link and moves focus to the search box", () => {
  const { choose, view, params, search } = start();
  choose(rows[0]);
  const focus = mock();
  search().inputRef.current = { focus };
  expect(params().get("constituency")).toBe(rows[0].code);
  elements(view()).find((e) => e.props.children === "Clear").props.onClick();
  expect(params().has("constituency")).toBe(false);
  expect(focus).toHaveBeenCalledTimes(1);
});

test("a search with no match says so beside the map", () => {
  const { search } = start();
  const render = instance(ConstituencySearch);
  const status = (props) => elements(render({ ...search(), ...props })).find((e) => e.props.role === "status");
  expect(elements(status({ query: "zzz" })).at(-1).props.children).toBe("No constituency matches that search.");
  for (const query of ["", "synthetic"]) expect(elements(status({ query }))).toHaveLength(1);
  // The table has its own message.
  const { toggle, search: tableSearch } = start();
  toggle("Table");
  expect(tableSearch().showNoMatch).toBe(false);
});

test("keyboard selection follows focus, with Home, End, arrows and Escape", () => {
  const { choose, svg, map, focus, expectFrame } = start();
  choose(rows[0]);
  focus();
  const focused = [];
  svg().ref.current = { querySelector: (selector) => ({ focus: () => focused.push(selector) }) };
  function press(key, code) {
    svg().onKeyDown({ key, target: { getAttribute: () => code }, preventDefault() {} });
  }
  press("End", rows[0].code);
  press("Home", rows[1].code);
  press("ArrowRight", rows[0].code);
  expect(focused).toEqual([rows[1], rows[0], rows[1]].map((row) => `[data-code="${row.code}"]`));
  svg().onFocus({ target: { getAttribute: () => rows[1].code } });
  press("Enter", rows[1].code);
  expectFrame(rows[1]);
  press("Escape", rows[1].code);
  expect(elements(map()).some((e) => e.props.role === "presentation")).toBe(false);
  press(" ", rows[1].code);
  expectFrame(rows[1]);
});

async function withRelease(run) {
  const original = globalThis.fetch;
  const files = [];
  const release = { csv, meta, geojson };
  globalThis.fetch = async (url) => {
    files.push(url.split("/data/")[1]);
    if (url.endsWith(".csv")) return new Response(release.csv);
    return Response.json(url.endsWith(".meta.json") ? release.meta : release.geojson);
  };
  try {
    await run(release, files);
  } finally {
    globalThis.fetch = original;
  }
}

async function expectOnlyLoadError(reason) {
  const log = spyOn(console, "error").mockImplementation(() => {});
  const { promise, resolve } = Promise.withResolvers();
  const tab = instance(ConstituencyTab, resolve);
  tab();
  const cleanup = active.effect();
  await promise;
  const failed = tab();
  expect(failed.props.role).toBe("alert");
  expect(failed.props.children).toBe(`Could not show constituency results. ${reason}.`);
  expect(log).toHaveBeenCalledTimes(1);
  log.mockRestore();
  expect(elements(failed)).toHaveLength(1);
  cleanup();
}

test("loads the v3 pair and boundaries and rejects a late invalid result without drawing a partial map", async () => {
  await withRelease(async (release, files) => {
    const loaded = await loadConstituencies();
    expect(loaded.data.byReform.get("council_tax_swap").constituency.size).toBe(2);
    // The download is the file that passed the checksum, byte for byte.
    expect(await loaded.files.csv.text()).toBe(csv);
    expect(JSON.parse(await loaded.files.meta.text())).toEqual(meta);
    expect(files.sort()).toEqual([
      "constituency/results.csv", "constituency/results.meta.json", "geo/westminster_2024_buc.geo.json",
    ]);
    release.csv += csv.split("\n")[1] + "\n";
    release.meta = releaseMeta(release.csv);
    await expect(loadConstituencies()).rejects.toThrow(/Duplicate/);
    await expectOnlyLoadError("Duplicate result");
  });
});

test("a stale CSV cannot reveal figures withheld in the current release", async () => {
  await withRelease(async (release) => {
    async function average() {
      const { data } = await loadConstituencies();
      return data.byReform.get("council_tax_swap").constituency.get(rows[0].code).average_change;
    }
    expect((await average()).tier).toBe("reported");
    release.csv = csv.replace(
      /^(constituency,E14001063,council_tax_swap,2026,(?:average_change|relative_change),).+?,False,direct,/gm,
      "$1,,,,withheld,disclosure_control,,False,direct,",
    );
    release.meta = releaseMeta(release.csv);
    expect(await average()).toEqual({ tier: "withheld" });

    release.csv = csv;
    await expect(loadConstituencies()).rejects.toThrow(/checksum/);
    await expectOnlyLoadError("The results don’t match the checksum in their metadata");
  });
});

test("transition rows have a specific loader error and one general page error", async () => {
  await withRelease(async (release) => {
    const reform = "council_tax_swap.deferral";
    const region = csv.split("\n").find((line) => line.startsWith("region,"));
    release.csv += region.replace("council_tax_swap", reform) + "\n";
    release.meta = releaseMeta(release.csv);
    await expect(loadConstituencies()).rejects.toThrow(`Unknown reform: ${reform}`);
    await expectOnlyLoadError(`Unknown reform: ${reform}`);
  });
});

test("search, table and selection use the boundary names, including seats outside the model", async () => {
  await withRelease(async (release) => {
    const belfast = { code: "N05000001", name: "Belfast East" };
    release.geojson = { features: [...geojson.features, { ...geojson.features[0], properties: belfast }] };
    release.csv = csv.replaceAll("Synthetic East", "  Synthetic   East ");
    release.meta = releaseMeta(release.csv);
    const loaded = await loadConstituencies();
    const render = instance(ConstituencyView);
    const view = () => render({ ...loaded, searchParams: new URLSearchParams("view=table"), onNavigate() {} });
    const search = propsOf(view(), ConstituencySearch);
    const table = propsOf(view(), ConstituencyTable);
    expect(search.items.map(({ name }) => name)).toEqual(loaded.map.features.map(({ name }) => name));
    expect(table.rows).toEqual(search.items);
    const [match] = searchConstituencies(search.items, "belfast");
    expect(match).toEqual({ ...belfast, notModelled: true });
    search.onSelect(match.code);
    expect(propsOf(view(), "h3").children).toBe(belfast.name);
    expect(propsOf(view(), SelectedDetails).code).toBe(belfast.code);
    expect(propsOf(view(), ConstituencyTable).selectedCode).toBe(belfast.code);
  });
});

test("one leading BOM can span chunks and is part of the checksum", async () => {
  await withRelease(async (release) => {
    const name = 'Synthetic, "East"';
    const properties = { code: rows[0].code, name };
    release.geojson = { features: [{ ...geojson.features[0], properties }] };
    const text = [...illustrativeCsv(release.geojson)].join("").replaceAll("\n", "\r\n");
    release.csv = "\uFEFF" + text;
    release.meta = releaseMeta(release.csv);

    const bytes = new TextEncoder().encode(release.csv);
    const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
    const chunks = [
      decoder.decode(bytes.slice(0, 1), { stream: true }),
      decoder.decode(bytes.slice(1, 2), { stream: true }),
      decoder.decode(bytes.slice(2, 3), { stream: true }),
      decoder.decode(bytes.slice(3)),
    ];
    const parsed = await readResults(release.meta, release.geojson, chunks);
    expect(parsed.byReform.get("council_tax_swap").constituency.get(properties.code).name).toBe(name);
    await expect(readResults(release.meta, release.geojson, ["\uFEFF", release.csv])).rejects.toThrow(/columns/);

    const loaded = await loadConstituencies();
    expect(loaded.data.byReform.get("council_tax_swap").constituency.get(properties.code).name).toBe(name);
    release.csv = text;
    await expect(loadConstituencies()).rejects.toThrow(/checksum/);
  });
});

test("the local picker is absent in production", () => {
  const previous = process.env.NODE_ENV;
  process.env.NODE_ENV = "production";
  try {
    const tab = instance(ConstituencyTab);
    tab();
    active.state[0] = { status: "ready", data, geojson };
    expect(tab().props.children[0]).toBeNull();
  } finally {
    if (previous === undefined) delete process.env.NODE_ENV;
    else process.env.NODE_ENV = previous;
  }
});
