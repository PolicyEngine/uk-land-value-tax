import { afterAll, beforeAll, expect, mock, test } from "bun:test";
import ConstituencyView from "../src/components/constituency/ConstituencyView";
import ConstituencyMap from "../src/components/constituency/ConstituencyMap";
import ConstituencySearch from "../src/components/constituency/ConstituencySearch";
import ConstituencyTable from "../src/components/constituency/ConstituencyTable";
import ConstituencyTab, { loadConstituencies } from "../src/components/constituency/ConstituencyTab";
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
const meta = illustrativeMeta("0".repeat(64));
const data = {
  meta,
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
  const view = () => renderView({
    data: local ? null : data,
    preview: local,
    map: prepared,
    searchParams,
    onNavigate: (url) => { searchParams = new URL(url, "https://example.com").searchParams; },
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
  return { view, search, choose, toggle, map, svg, focus, expectFrame, params: () => searchParams };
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
  const { choose, toggle, view, svg, expectFrame } = start();
  choose(rows[0]);
  svg().onClick({ target: { getAttribute: () => rows[1].code } });
  toggle("Table");
  const table = propsOf(view(), ConstituencyTable);
  expect(table.rows).toEqual(rows);
  expect(table.selectedCode).toBe(rows[1].code);
  table.onShowOnMap(rows[0].code);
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
    tab: "constituencies", scenario: "council_tax_sdlt_swap", measure: "share_gaining",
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
  toggle(meta.scenarios[0].label);
  expect(propsOf(view(), ConstituencyTable).selectedCode).toBe(rows[1].code);
  toggle("Map");
  expectFrame(rows[1]);
});

test("old or missing URL choices are replaced together and valid links reopen", () => {
  const { view, params } = start(null, "tab=constituencies&scenario=old&measure=missing&keep=yes");
  view();
  active.effect();
  expect(Object.fromEntries(params())).toEqual({
    tab: "constituencies", scenario: "council_tax_swap", measure: "average_change", keep: "yes",
  });
  const linked = start(null, "tab=constituencies&scenario=council_tax_sdlt_swap&measure=share_gaining");
  const map = propsOf(linked.view(), ConstituencyMap);
  expect(map.measure.id).toBe("share_gaining");
  expect(map.rowsByCode.get(rows[0].code).share_gaining.value).toBe(0.22);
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

test("loads the v2 pair and boundaries and rejects a late invalid result without drawing a partial map", async () => {
  const original = globalThis.fetch;
  const files = [];
  let csv = [...illustrativeCsv(geojson)].join("");
  globalThis.fetch = async (url) => {
    files.push(url.split("/data/")[1]);
    if (url.endsWith(".csv")) return new Response(csv);
    return Response.json(url.endsWith(".meta.json") ? meta : geojson);
  };
  try {
    const loaded = await loadConstituencies();
    expect(loaded.data.byReform.get("council_tax_swap").constituency.size).toBe(2);
    expect(files.sort()).toEqual([
      "constituency/results.csv", "constituency/results.meta.json", "geo/westminster_2024_buc.geo.json",
    ]);
    csv += "constituency,E14001063,council_tax_swap,2026,total_change,3,,,,withheld,disclosure_control,,False,direct,Synthetic East\n";
    const { promise, resolve } = Promise.withResolvers();
    const tab = instance(ConstituencyTab, resolve);
    tab();
    const cleanup = active.effect();
    await promise;
    const failed = tab();
    expect(failed.props.role).toBe("alert");
    expect(failed.props.children).toContain("Could not show constituency results");
    expect(elements(failed)).toHaveLength(1);
    cleanup();
  } finally {
    globalThis.fetch = original;
  }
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
