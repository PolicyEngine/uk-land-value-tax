import { afterAll, beforeAll, expect, mock, test } from "bun:test";
import ConstituencyView from "../src/components/constituency/ConstituencyView";
import ConstituencyMap from "../src/components/constituency/ConstituencyMap";
import ConstituencySearch from "../src/components/constituency/ConstituencySearch";
import ConstituencyTable from "../src/components/constituency/ConstituencyTable";
import ConstituencyTab from "../src/components/constituency/ConstituencyTab";
import { viewBoxForFeature } from "../src/lib/constituency/geometry";
import { searchConstituencies } from "../src/lib/constituency/search";
import { WITHHELD_MESSAGE } from "../src/lib/constituency/measures";

// Run the actual event handlers in Bun. Each component instance keeps its
// hook values between renders. Supply measured rectangles in place of a DOM.
const react = { ...await import("react") };
let active;

function instance(Component) {
  const state = [];
  return (props) => {
    active = { state, index: 0 };
    return Component(props);
  };
}

function stateHook(initial) {
  const { state } = active;
  const i = active.index++;
  if (!(i in state)) state[i] = typeof initial === "function" ? initial() : initial;
  return [state[i], (next) => {
    state[i] = typeof next === "function" ? next(state[i]) : next;
  }];
}

beforeAll(() => {
  mock.module("react", () => ({
    ...react,
    useState: stateHook,
    useMemo: (fn) => fn(),
    useRef: (current) => stateHook({ current })[0],
    useEffect: () => {},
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
  { code: "E14000001", name: "Synthetic East", withheld: true },
  { code: "S14000001", name: "Synthetic West", withheld: false, mean_net_change_gbp: 11 },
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
const data = { schema_version: "1", geography: "westminster_2024", illustrative: true, rows };

function start(results = data) {
  const renderView = instance(ConstituencyView);
  const renderMap = instance(ConstituencyMap);
  const view = () => renderView({ data: results, geojson });
  const search = () => propsOf(view(), ConstituencySearch);
  const choose = (row) => {
    const { items, onQueryChange, onSelect } = search();
    const match = searchConstituencies(items, row.name)[0];
    onQueryChange(match.name);
    onSelect(match.code);
  };
  const toggle = (label) => elements(view()).find((e) => e.props.children === label).props.onClick();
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
  return { view, search, choose, toggle, map, svg, focus, expectFrame };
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

test("a partial file only suggests constituencies the table can display", () => {
  const { view, toggle, search, choose } = start({ ...data, rows: [rows[0]] });
  toggle("Table");
  expect(searchConstituencies(search().items, rows[1].name)).toEqual([]);
  choose(rows[0]);
  expect(propsOf(view(), ConstituencyTable).rows).toEqual([rows[0]]);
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
    const file = { name: "synthetic.json", text: async () => JSON.stringify(data) };
    await propsOf(renderPicker(picker.props), "input").onChange({ target: { files: [file] } });
    const [nextPicker, local] = tab().props.children;
    expect(local.key).not.toBe(published.key);
    expect(nextPicker.type).toBe(picker.type);
    expect(nextPicker.key).toBe(picker.key);
    const status = elements(renderPicker(nextPicker.props)).find((e) => e.props.role === "status");
    expect(status.props.children).toContain("Showing synthetic.json");
  } finally {
    if (previous === undefined) delete process.env.NODE_ENV;
    else process.env.NODE_ENV = previous;
  }
});
