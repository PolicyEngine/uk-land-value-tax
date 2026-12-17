import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { buildLocalPreview, loadNames } from "../scripts/local_land_preview.js";
import ConstituencyView from "../src/components/constituency/ConstituencyView";
import { describeRow } from "../src/components/constituency/ConstituencyMap";
import SelectedDetails, { AboutData } from "../src/components/constituency/SelectedDetails";
import { BOUNDARY_ATTRIBUTION } from "../src/lib/constituency/attribution";
import { NOT_MODELLED_FILL, WITHHELD_FILL } from "../src/lib/constituency/colorScale";
import { prepareMapFeatures } from "../src/lib/constituency/geometry";
import { getMeasure, MAP_MEASURES, WITHHELD_MESSAGE } from "../src/lib/constituency/measures";
import { first, geojson, meta, results } from "./fixtures/illustrativeResults";
import households from "./fixtures/synthetic_constituency_households.json";
import landTotals from "./fixtures/synthetic_constituency_land_totals.json";

const map = prepareMapFeatures(geojson);
const average = getMeasure("average_change");
const [scenario, second] = meta.scenarios;

function render(props) {
  return renderToStaticMarkup(<ConstituencyView data={results} map={map} {...props} />);
}

function details(props) {
  return renderToStaticMarkup(
    <SelectedDetails data={results} code="E14001063" scenario={scenario} measure={average} {...props} />,
  );
}

function count(html, needle) {
  return html.split(needle).length - 1;
}

describe("synthetic land preview", () => {
  const preview = buildLocalPreview({
    landTotals,
    households,
    names: loadNames(),
    microcosmCommit: "abcdef1",
  });

  for (const view of ["map", "table"]) {
    test(`the ${view} shows only local land values`, () => {
      const html = render({ data: null, preview, searchParams: new URLSearchParams({ view }) });
      expect(html).toContain("Local preview of land values");
      expect(html).toContain("Mean land value");
      expect(html).toContain("Microcosm commit");
      expect(html).toContain("abcdef1");
      expect(html).not.toMatch(/scenario|reform|replaces|council tax|land value tax|90% interval|Illustrative data/i);
      if (view === "table") {
        expect(count(html, 'scope="col"')).toBe(2);
        expect(html).toContain("--measure-count:1");
        expect(html).not.toContain("figure-interval");
      } else expect(count(html, 'data-status="missing"')).toBe(647);
    });
  }
});

describe("published map and table", () => {
  const mapHtml = render();
  const tableHtml = render({ searchParams: new URLSearchParams({ view: "table" }) });
  const withheld = [...first.constituency.values()].filter((row) => row.average_change.tier === "withheld");

  test("labels both views illustrative only when the metadata says so", () => {
    expect(mapHtml).toContain('aria-label="Illustrative data"');
    expect(tableHtml).toContain("Illustrative data</p>");
    const data = { ...results, meta: { ...meta, illustrative: false } };
    expect(render({ data })).not.toContain("Illustrative data");
  });

  test("draws one labelled path per constituency and one tab stop", () => {
    expect(count(mapHtml, 'class="constituency-path" role="button" aria-label=')).toBe(650);
    expect(count(mapHtml, 'tabindex="0"')).toBe(1);
    expect(mapHtml).toContain("Aldershot. Average change (£ a year). −£333. 90% interval from −£355 to −£311");
  });

  test("the 18 Northern Ireland seats have their own fill, legend, labels and table text", () => {
    expect(count(mapHtml, 'data-status="not-modelled"')).toBe(18);
    expect(count(mapHtml, `fill="${NOT_MODELLED_FILL}"`)).toBe(18);
    expect(mapHtml).toContain('aria-label="Belfast East. Not modelled"');
    expect(mapHtml).toContain("</span>Not modelled</li>");
    expect(count(tableHtml, "Not modelled")).toBe(18 * MAP_MEASURES.length);
    const belfast = tableHtml.split('data-code="N05000001"')[1].split("</tr>")[0];
    expect(belfast).toContain("Belfast East");
    expect(belfast).toContain("Not modelled");
    expect(belfast).not.toMatch(/withheld|No data|interval|£|%/);
  });

  test("offers both scenarios and all five published measures in each view", () => {
    for (const html of [mapHtml, tableHtml]) {
      for (const option of [...meta.scenarios, ...MAP_MEASURES]) {
        expect(html).toContain(`>${option.label}</button>`);
      }
      expect(html).toContain('aria-pressed="true">Average change (£ a year)</button>');
      expect(html).not.toContain("Mean land value");
    }
  });

  test("keeps attribution and the disclosure explanations visible without relying on colour", () => {
    const readme = readFileSync(new URL("../public/data/geo/README.md", import.meta.url), "utf8");
    for (const line of BOUNDARY_ATTRIBUTION) {
      expect(mapHtml).toContain(line);
      expect(readme).toContain(line);
    }
    for (const html of [mapHtml, tableHtml]) {
      expect(html).toContain(WITHHELD_MESSAGE);
      expect(html).toContain("few households in the survey");
      expect(html).toContain("The interval crosses zero");
      expect(html).toContain("whether households gain or lose on average");
      expect(html).not.toMatch(/disclosure_control|thin_support|30\+|10–29|direct|10 to 29 survey households/);
    }
    expect(count(mapHtml, `fill="${WITHHELD_FILL}"`)).toBe(withheld.length);
    expect(count(mapHtml, 'data-status="withheld"')).toBe(withheld.length);
    expect(count(mapHtml, `${WITHHELD_MESSAGE}"`)).toBe(withheld.length);
  });

  test("the table sorts by name or any outcome and shows intervals and caveats per cell", () => {
    expect(count(tableHtml, "<tr data-code=")).toBe(650);
    expect(tableHtml).toContain('aria-sort="ascending"');
    expect(count(tableHtml, 'aria-sort="none"')).toBe(5);
    expect(tableHtml).toContain("90% interval from −3.55% to −3.11%");
    const mixed = tableHtml.split('data-code="E14001068"')[1].split("</tr>")[0];
    expect(mixed).toContain("90% interval");
    expect(count(mixed, WITHHELD_MESSAGE)).toBe(2);
  });

  test("stacked rows start with the seat and selected figure, then a separate small interval", () => {
    expect(tableHtml).toContain(`--measure-count:${MAP_MEASURES.length}`);
    const firstCell = tableHtml.split('data-code="E14001063"')[1].split("</td>")[0];
    expect(firstCell).toContain('role="rowheader"');
    expect(firstCell).toContain("Aldershot</button></th><td");
    expect(firstCell).toMatch(/>−£333<span class="figure-interval [^"]*block text-xs[^"]*">90% interval from −£355 to −£311/);
    const suppressed = tableHtml.split('data-code="E14001070"')[1].split("</td>")[0];
    expect(suppressed).toContain(WITHHELD_MESSAGE);
    expect(suppressed).not.toContain("figure-interval");
  });

  test("the tooltip and accessible path label share interval and marker wording", () => {
    const approximate = first.constituency.get("E14001065");
    const text = describeRow(approximate, average);
    expect(text).toContain("−£111. 90% interval from −£133 to −£89");
    expect(text).toContain("Approximate — few households in the survey");
    expect(mapHtml).toContain(text);
    expect(describeRow(withheld[0], average)).toBe(WITHHELD_MESSAGE);
    expect(describeRow(first.constituency.get("E14001066"), average)).toContain("No change");
    expect(describeRow(first.constituency.get("E14001073"), average)).toContain("interval crosses zero");
  });
});

describe("selected constituency", () => {
  test("a Northern Ireland selection explains domestic rates without comparisons", () => {
    const html = details({ code: "N05000001" });
    expect(html).toContain("Not modelled");
    expect(html).toContain("We do not model domestic rates in Northern Ireland.");
    expect(html).not.toMatch(/withheld|No data|interval|£|%|groups/);
  });

  test("compares both scenarios beside the region and Great Britain with a withheld component and visible total", () => {
    const html = details();
    expect(html).toContain(scenario.label);
    expect(html).toContain(second.label);
    expect(html).toContain("Aldershot");
    expect(html).toContain("South East");
    expect(html).toContain(">Great Britain<");
    expect(html).toContain("−£333");
    expect(html).toContain("Land value tax");
    expect(html).not.toContain("Council tax removed");
    expect(html).not.toContain("Other changes");
    expect(html).toContain("Some parts are withheld to protect survey respondents. The parts shown may not add up to the total because of withholding or rounding.");
    expect(html).not.toContain("£555");
  });

  test("omits the second sentence when the visible parts add up despite withholding", () => {
    // Only land value tax is shown for this seat. Make the displayed totals
    // equal that part at each geography, keeping the other parts withheld.
    const data = { ...results, byReform: new Map(results.byReform) };
    const land = data.byReform.get("council_tax_swap.land_value_tax");
    data.byReform.set(scenario.reform, land);
    const html = details({ data });
    expect(html).toContain("Some parts are withheld to protect survey respondents.");
    expect(html).not.toMatch(/add up|rounding/);
  });

  test("includes stamp duty only in the second scenario and explains a rounding difference", () => {
    const html = details({ scenario: second, measure: getMeasure("relative_change") });
    expect(html).toContain("Change as a share of income");
    for (const part of ["Council tax removed", "Residential stamp duty land tax removed", "Land value tax", "Other changes"]) {
      expect(html).toContain(part);
    }
    expect(details({ code: "E14001067" })).toContain("because of rounding");
    expect(details()).not.toContain("Residential stamp duty land tax removed");
  });

  test("explains income and wealth groups and points a withheld or missing group to its region", () => {
    const html = details({ measure: getMeasure("share_gaining") });
    const income = html.split("Income groups")[1].split("Wealth groups")[0];
    expect(income).toContain("Share gaining");
    expect(income).toContain("UK-wide tenths 1 to 3, 4 to 7 and 8 to 10, ranked before the reform");
    for (const label of ["Lower", "Middle", "Upper"]) expect(income).toContain(label);
    const lower = income.split("Lower")[1].split("Middle")[0];
    expect(lower).toContain(WITHHELD_MESSAGE);
    expect(lower).toContain("South East");
    expect(lower).toContain("Use this regional figure");
    expect(lower).toContain(">Great Britain<");
    const wealth = details({ code: "E14001064" }).split("Wealth groups")[1].split("Upper")[1];
    expect(wealth).toContain("No data");
    expect(wealth).toContain("West Midlands");
    expect(wealth).toContain("Use this regional figure");
  });

  test("region and Great Britain groups survive an absent constituency level, and absent breakdowns disappear", () => {
    const data = { ...results, byReform: new Map(results.byReform) };
    const { constituency, region, national, region_by_income, national_by_income } = first;
    const core = { constituency, region, national };
    data.byReform.set(scenario.reform, { ...core, region_by_income, national_by_income });
    const partial = details({ data });
    expect(partial).toContain("Income groups");
    expect(count(partial, "Use this regional figure")).toBe(3);
    expect(partial).not.toContain("Wealth groups");
    expect(partial).toContain("Tenth 10");
    expect(partial).toContain(">Great Britain<");
    const tenth = national_by_income.get("K03000001|10").average_change;
    expect(partial.split("Tenth 10")[1]).toContain(average.format(tenth.value));
    data.byReform.set(scenario.reform, core);
    const plain = details({ data });
    expect(plain).not.toMatch(/Income groups|Wealth groups|Tenth|regional figure/);
    expect(partial.startsWith(plain)).toBe(true);
  });

  test("explains the selected range, noise and direct estimation only under About this data", () => {
    const figure = first.constituency.get("E14001065").average_change;
    const html = renderToStaticMarkup(<AboutData meta={meta} scenario={scenario} figure={figure} />);
    expect(html).toContain("About this data");
    expect(html).toContain("survey households from the area itself");
    expect(html).toContain("No random adjustments");
    expect(html).toContain("10 to 29 survey households");
    const noisy = { ...meta, disclosure: { ...meta.disclosure, noise: true } };
    const hidden = renderToStaticMarkup(<AboutData meta={noisy} scenario={scenario} figure={{ tier: "withheld" }} />);
    expect(hidden).toContain("Small random adjustments");
    expect(hidden).not.toContain("selected figure is based on");
  });
});
