import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import ConstituencyView from "../src/components/constituency/ConstituencyView.jsx";
import { BOUNDARY_ATTRIBUTION } from "../src/lib/constituency/attribution.js";
import { WITHHELD_FILL } from "../src/lib/constituency/colorScale.js";
import { WITHHELD_MESSAGE } from "../src/lib/constituency/measures.js";

const ROOT = path.resolve(import.meta.dir, "..");
const fixture = JSON.parse(readFileSync(path.join(ROOT, "public/data/constituency_results.json"), "utf8"));
const geojson = JSON.parse(
  readFileSync(path.join(ROOT, "public/data/geo/westminster_2024_buc.geo.json"), "utf8"),
);
const geoReadme = readFileSync(path.join(ROOT, "public/data/geo/README.md"), "utf8");

function render(props) {
  return renderToStaticMarkup(<ConstituencyView data={fixture} geojson={geojson} {...props} />);
}

function count(html, needle) {
  return html.split(needle).length - 1;
}

describe("illustrative banner", () => {
  test("shows on illustrative data", () => {
    const html = render();
    expect(html).toContain('aria-label="Illustrative data"');
    expect(html).toContain("Illustrative data</p>");
  });

  test("does not show when illustrative is false", () => {
    const html = render({ data: { ...fixture, illustrative: false } });
    expect(html).not.toContain("Illustrative data");
  });

  test("shows in the table view too", () => {
    expect(render({ initialView: "table" })).toContain('aria-label="Illustrative data"');
  });
});

describe("map", () => {
  const html = render();
  const withheldRows = fixture.rows.filter((row) => row.withheld).length;

  test("draws one focusable path per constituency, one in the tab order", () => {
    expect(count(html, 'class="constituency-path"')).toBe(650);
    expect(count(html, 'tabindex="0"')).toBeGreaterThanOrEqual(1);
    expect(count(html, 'class="constituency-path" role="button" aria-label=')).toBe(650);
  });

  test("hatches withheld constituencies and says why", () => {
    expect(count(html, 'data-status="withheld"')).toBe(withheldRows);
    expect(count(html, `fill="${WITHHELD_FILL}"`)).toBe(withheldRows);
    expect(count(html, `${WITHHELD_MESSAGE}"`)).toBe(withheldRows);
    expect(html).toContain(WITHHELD_MESSAGE);
  });

  test("offers the five measures, starting with the mean net change", () => {
    for (const label of [
      "Mean net change",
      "Share better off",
      "Share worse off",
      "Mean land value tax",
      "Mean land value",
    ]) {
      expect(html).toContain(`>${label}</button>`);
    }
    expect(html).toContain('aria-pressed="true">Mean net change</button>');
  });

  test("labels paths with the measure for screen readers", () => {
    expect(html).toContain('aria-label="Aldershot. Mean net change: −£999"');
  });

  test("shows the boundary attribution in the footer, matching the README", () => {
    for (const line of BOUNDARY_ATTRIBUTION) {
      expect(html).toContain(line);
      expect(geoReadme).toContain(line);
    }
  });

  test("opens a land-values-only file on the mean land value", () => {
    const landOnly = {
      ...fixture,
      illustrative: false,
      rows: fixture.rows.map((row) => ({
        ...row,
        mean_net_change_gbp: null,
        share_better_off: null,
        share_worse_off: null,
        mean_lvt_gbp: null,
      })),
    };
    const landHtml = render({ data: landOnly });
    expect(landHtml).toContain('aria-pressed="true">Mean land value</button>');
    expect(landHtml).not.toContain("no figures for this measure");
  });

  test("colours constituencies without a row as no data", () => {
    const partial = { ...fixture, rows: fixture.rows.slice(0, 10) };
    const partialHtml = render({ data: partial });
    expect(count(partialHtml, 'data-status="missing"')).toBe(640);
    expect(partialHtml).toContain("No data");
  });
});

describe("table view", () => {
  const html = render({ initialView: "table" });

  test("lists every row with sortable headers", () => {
    expect(count(html, "<tr data-code=")).toBe(650);
    expect(html).toContain('aria-sort="ascending"');
    expect(count(html, 'aria-sort="none"')).toBe(7);
  });

  test("marks withheld rows", () => {
    const withheldRows = fixture.rows.filter((row) => row.withheld).length;
    expect(count(html, 'data-withheld="true"')).toBe(withheldRows);
    expect(count(html, ">Withheld</span>")).toBeGreaterThanOrEqual(withheldRows);
  });
});
