import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { buildLocalPreview, loadNames } from "../scripts/local_land_preview.js";
import ConstituencyView from "../src/components/constituency/ConstituencyView";
import { describeRow } from "../src/components/constituency/ConstituencyMap";
import SelectedDetails, { AboutData } from "../src/components/constituency/SelectedDetails";
import { BOUNDARY_ATTRIBUTION } from "../src/lib/constituency/attribution";
import { bandFor, NOT_MODELLED_FILL, WITHHELD_FILL } from "../src/lib/constituency/colorScale";
import { prepareMapFeatures } from "../src/lib/constituency/geometry";
import { ESTIMATES_NOTE, figureParts, getMeasure, MAP_MEASURES, WITHHELD_MESSAGE, ZERO_CHANGE_MESSAGE } from "../src/lib/constituency/measures";
import { first, geojson, losingOnly, meta, results } from "./fixtures/illustrativeResults";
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
      expect(html).not.toMatch(/scenario|reform|replaces|council tax|land value tax|90% interval|invented data/i);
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
    expect(mapHtml).toContain('aria-label="Invented data"');
    expect(tableHtml).toContain("Invented data</p>");
    // Once in the map itself and once in the London inset.
    expect(count(mapHtml, "<tspan>Invented data,</tspan>")).toBe(2);
    const data = { ...results, meta: { ...meta, illustrative: false } };
    expect(render({ data })).not.toMatch(/invented data/i);
  });

  test("draws one labelled path per constituency and one tab stop", () => {
    expect(count(mapHtml, 'class="constituency-path" role="button" aria-label=')).toBe(650);
    expect(count(mapHtml, 'tabindex="0"')).toBe(1);
    expect(mapHtml).toContain('Aldershot. Average change (£ a year). Lose £200 to £500. This estimate is uncertain"');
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

  test("says what each swap covers and that the Methodology tab is about the older run", () => {
    const other = render({ searchParams: new URLSearchParams({ scenario: second.reform }) });
    for (const html of [mapHtml, tableHtml, other]) {
      expect(html).toContain("on main homes only");
      expect(html).toContain("all the land that households in Great Britain own, including their share of company land.");
      expect(html).toContain("The Methodology tab describes an older model run, not these results.");
    }
    expect(mapHtml).not.toContain("only purchases in England count");
    expect(other).toContain("covers England and Northern Ireland");
    expect(other).toContain("only purchases in England count");
    const data = { ...results, meta: { ...meta, company_land_share: 0 } };
    expect(render({ data })).toContain("households in Great Britain own.");
  });

  test("explains how stamp duty is spread when the file says", () => {
    const searchParams = new URLSearchParams({ scenario: second.reform });
    const withMethod = (sdlt_method) => render({ searchParams, data: {
      ...results, meta: { ...meta, scenarios: [scenario, { ...second, sdlt_method }] },
    } });
    expect(withMethod("annualised")).toContain("multiplied by their yearly chance of buying it");
    expect(withMethod("drawn")).toContain("The shares gaining and losing count that saving for those buyers only.");
    expect(withMethod(undefined)).not.toMatch(/yearly chance|this year’s buyers/);
  });

  test("takes the threshold for a gain or loss from the metadata", () => {
    const data = { ...results, meta: { ...meta, disclosure: { ...meta.disclosure, change_tolerance: 2.5 } } };
    const html = render({ data, searchParams: new URLSearchParams({ measure: "share_losing" }) });
    expect(count(html, "losing more than £2.50 a year")).toBe(2);
    expect(html).toContain("a change in net income of more than £2.50 a year");
    expect(html).not.toContain("£1 a year");
  });

  test("links to both files, marked as invented only when they are", () => {
    const files = { csv: "blob:csv", meta: "blob:meta" };
    const html = render({ files });
    expect(html).toContain('href="blob:csv" download="uk-land-value-tax-results-INVENTED-DATA.csv"');
    expect(html).toContain('href="blob:meta" download="uk-land-value-tax-results-INVENTED-DATA.meta.json"');
    const real = render({ files, data: { ...results, meta: { ...meta, illustrative: false } } });
    expect(real).toContain('download="uk-land-value-tax-results.csv"');
  });

  test("offers regions and cities to zoom to", () => {
    expect(mapHtml).toContain('<option value="E12000007">London</option>');
    expect(mapHtml).toContain('<option value="Glasgow">Glasgow</option>');
    expect(count(mapHtml, "<option")).toBe(2 + 12 + 11);
  });

  test("a release with only the share losing drops the other measures", () => {
    const searchParams = (view) => new URLSearchParams({ measure: "average_change", view });
    for (const view of ["map", "table"]) {
      const html = render({ data: losingOnly, searchParams: searchParams(view) });
      expect(html).toContain(">Share losing</button>");
      expect(html).not.toMatch(/Average change|Share gaining|Share with no change|share of income|No data/);
    }
    const html = details({ data: losingOnly, measure: getMeasure("share_losing") });
    expect(count(html.split("Income groups")[0], "<dd>")).toBe(6);
    expect(html).toContain(">Share losing</h4>");
    expect(html).not.toMatch(/No data|Average change/);
  });

  test("says estimates are uncertain and shows no exact figure or interval", () => {
    for (const html of [mapHtml, tableHtml, details()]) {
      // Every amount on the page is one of the cut-offs, or the £1 that counts as a change.
      const amounts = new Set([...html.matchAll(/£(\d+(?:,\d{3})*)/g)].map((match) => match[1]));
      expect([...amounts].filter((amount) => !["1", "50", "200", "500", "1,000"].includes(amount))).toEqual([]);
    }
    for (const html of [mapHtml, tableHtml]) {
      expect(html).toContain(ESTIMATES_NOTE);
      expect(html.split("Download")[0].split("About this data")[0]).not.toContain("90% interval");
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
      expect(html).toContain("whether households gain or lose on average");
      expect(html).not.toMatch(/disclosure_control|thin_support|30\+|10–29|direct|10 to 29 survey households/);
    }
    expect(count(mapHtml, `fill="${WITHHELD_FILL}"`)).toBe(withheld.length);
    expect(count(mapHtml, 'data-status="withheld"')).toBe(withheld.length);
    expect(count(mapHtml, `${WITHHELD_MESSAGE}"`)).toBe(withheld.length);
  });

  test("the table sorts by name or any outcome and shows bands and caveats per cell", () => {
    expect(count(tableHtml, "<tr data-code=")).toBe(650);
    expect(tableHtml).toContain('aria-sort="ascending"');
    expect(count(tableHtml, 'aria-sort="none"')).toBe(5);
    const mixed = tableHtml.split('data-code="E14001068"')[1].split("</tr>")[0];
    expect(mixed).toMatch(/Gain £|Lose £|Change of less than £/);
    expect(count(mixed, WITHHELD_MESSAGE)).toBe(2);
  });

  test("stacked rows start with the seat and selected figure, then no exact figure", () => {
    expect(tableHtml).toContain(`--measure-count:${MAP_MEASURES.length}`);
    const firstCell = tableHtml.split('data-code="E14001063"')[1].split("</td>")[0];
    expect(firstCell).toContain('role="rowheader"');
    expect(firstCell).toContain("Aldershot</button></th><td");
    expect(firstCell).toMatch(/>Lose £200 to £500<\/span>$/);
    const suppressed = tableHtml.split('data-code="E14001070"')[1].split("</td>")[0];
    expect(suppressed).toContain(WITHHELD_MESSAGE);
    expect(suppressed).not.toMatch(/Gain|Lose|Change of/);
  });

  test("the tooltip and accessible path label share band and marker wording", () => {
    const approximate = first.constituency.get("E14001065");
    const text = describeRow(approximate, average);
    expect(text).toContain("Lose £50 to £200. This estimate is uncertain. Approximate — few households in the survey");
    expect(mapHtml).toContain(text);
    expect(describeRow(withheld[0], average)).toBe(WITHHELD_MESSAGE);
    expect(describeRow(first.constituency.get("E14001066"), average)).toMatch(/No change$/);
    expect(describeRow(first.constituency.get("E14001073"), average)).toContain("The survey can’t tell");
  });

  test("a figure whose interval includes zero never contradicts its band", () => {
    const parts = (value) => figureParts({ tier: "reported", value, direction: "too_close_to_call" }, average);
    expect(parts(-120)).toEqual(["Lose £50 to £200",
      "This is the best estimate, but the survey can’t rule out no change or an average gain."]);
    expect(parts(120)[1]).toContain("or an average loss.");
    expect(parts(20)).toEqual(["Change of less than £50",
      "The survey can’t tell whether households gain or lose on average."]);
    // The band comes from the file's figure, not a rounded one.
    expect(parts(49.9)[0]).toBe("Change of less than £50");
    expect(parts(-50)[0]).toBe("Lose £50 to £200");
  });
});

describe("selected constituency", () => {
  test("a Northern Ireland selection explains domestic rates without comparisons", () => {
    const html = details({ code: "N05000001" });
    expect(html).toContain("Not modelled");
    expect(html).toContain("We do not model domestic rates in Northern Ireland.");
    expect(html).not.toMatch(/withheld|No data|interval|£|%|groups/);
  });

  test("compares both scenarios beside the region and Great Britain, without the parts of each change", () => {
    const html = details();
    for (const text of [scenario.label, second.label, "Aldershot", "South East", ">Great Britain<", "Lose £200 to £500"]) {
      expect(html).toContain(text);
    }
    expect(html).not.toMatch(/Council tax removed|Other changes|parts/);
  });

  test("adds the selected measure for the selected scenario", () => {
    const html = details({ scenario: second, measure: getMeasure("relative_change") });
    expect(html).toContain(">Change as a share of income</h5>");
    expect(details()).not.toContain("Change as a share of income");
  });

  test("says Great Britain's average is zero when the swap raises the same revenue", () => {
    // Read the overall figures only. Groups can still be withheld.
    const overall = (props) => details(props).split("Income groups")[0];
    expect(count(overall(), ZERO_CHANGE_MESSAGE)).toBe(2);
    expect(overall()).not.toContain(WITHHELD_MESSAGE);
    expect(count(overall({ measure: getMeasure("relative_change") }), ZERO_CHANGE_MESSAGE)).toBe(3);
    const shares = overall({ measure: getMeasure("share_losing") }).split("Share losing")[1];
    expect(shares).not.toContain(ZERO_CHANGE_MESSAGE);
    expect(shares.match(/% to |% or more|Under \d/g)).toHaveLength(3);
  });

  test("keeps the usual message for a region's withheld groups, a withheld seat and a published national figure", () => {
    const wales = details({ code: "W07000081" }).split("Income groups")[1].split("Wealth groups")[0];
    expect(count(wales, WITHHELD_MESSAGE)).toBe(2);
    expect(wales).not.toContain(ZERO_CHANGE_MESSAGE);
    expect(details({ code: "E14001070" })).toContain(WITHHELD_MESSAGE);
    const byReform = new Map(results.byReform);
    const national = new Map([["K03000001", { ...first.national.get("K03000001"), average_change: first.region.get("E12000008").average_change }]]);
    byReform.set(scenario.reform, { ...first, national });
    expect(count(details({ data: { ...results, byReform } }), ZERO_CHANGE_MESSAGE)).toBe(1);
  });

  test("shows the region's groups beside Great Britain's and says they aren't the constituency's", () => {
    const html = details({ measure: getMeasure("share_gaining") });
    const [, income, wealth] = html.split(/(?:Income|Wealth) groups in the region: South East/);
    for (const section of [income, wealth]) {
      expect(section).toContain("These figures cover the whole region, not Aldershot on its own.");
      expect(section).toContain("UK-wide tenths 1 to 3, 4 to 7 and 8 to 10, ranked before the reform");
      expect(section).toContain(`${scenario.label}: Share gaining`);
      for (const label of ["Lower", "Middle", "Upper"]) expect(section).toContain(`>${label}</h5>`);
      expect(count(section, ">South East</dt>")).toBe(3);
      expect(count(section, ">Great Britain</dt>")).toBe(3);
      expect(section).not.toContain(">Aldershot</dt>");
    }
    expect(income).toContain("by net income adjusted for household size");
    expect(wealth).toContain("by household wealth");
  });

  test.each(meta.scenarios)("shows each group's own figures for $label", (selected) => {
    const measure = getMeasure("share_gaining");
    const levels = results.byReform.get(selected.reform);
    const [, ...sections] = details({ measure, scenario: selected }).split(/(?:Income|Wealth) groups in the region: South East/);
    for (const [i, kind] of ["income", "wealth"].entries()) {
      const shown = [...sections[i].matchAll(/block text-sm text-slate-800[^>]*>([^<]+)</g)].map((match) => match[1]);
      expect(shown).toEqual(["lower", "middle", "upper"].flatMap((group) => [
        levels[`region_by_${kind}`].get(`E12000008|${group}`),
        levels[`national_by_${kind}_group`].get(`K03000001|${group}`),
      ]).map((figures) => bandFor(figures.share_gaining.value, measure)));
    }
  });

  test("explains the selected range, noise and direct estimation only under About this data", () => {
    const figure = first.constituency.get("E14001065").average_change;
    const html = renderToStaticMarkup(<AboutData meta={meta} scenario={scenario} figure={figure} />);
    expect(html).toContain("About this data");
    expect(html).toContain("survey households assigned to that area");
    expect(html).toContain("No random adjustments");
    expect(html).toContain("10 to 29 survey households");
    const noisy = { ...meta, disclosure: { ...meta.disclosure, noise: true } };
    const hidden = renderToStaticMarkup(<AboutData meta={noisy} scenario={scenario} figure={{ tier: "withheld" }} />);
    expect(hidden).toContain("Small random adjustments");
    expect(hidden).not.toContain("selected band is based on");
  });
});
