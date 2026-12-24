import { readCsv } from "./csv";
import { GB_CODE, GB_NAME, isNorthernIreland, regionFor, REGION_NAMES } from "./regions";

// PublicRow from policyengine.disclosure plus the public area label.
const COLUMNS = [
  "level", "area_code", "reform", "year", "outcome", "value", "lo", "hi",
  "direction", "tier", "reason", "support_band", "noise", "estimator", "area_name",
];
const SHARES = ["share_gaining", "share_losing", "share_no_change"];
const OUTCOMES = ["average_change", "relative_change", ...SHARES];
export const GROUPS = ["lower", "middle", "upper"];
const TENTHS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"];
// Every level the publisher writes: the areas it covers and, for a breakdown,
// the groups in each area. Constituencies have overall results only.
const LEVELS = {
  constituency: { base: "constituency" },
  region: { base: "region" },
  region_by_income: { base: "region", groups: GROUPS },
  region_by_wealth: { base: "region", groups: GROUPS },
  national: { base: "national" },
  national_by_income: { base: "national", groups: TENTHS },
  national_by_income_group: { base: "national", groups: GROUPS },
  national_by_wealth: { base: "national", groups: TENTHS },
  national_by_wealth_group: { base: "national", groups: GROUPS },
  national_by_tenure: {
    base: "national",
    groups: ["owner_outright", "owner_mortgage", "private_rent", "social_rent"],
    optional: ["other"],
  },
  national_by_age: {
    base: "national",
    groups: ["under_35", "35_to_49", "50_to_64", "65_to_74", "75_and_over"],
  },
};
const REPLACES = {
  council_tax_swap: ["council_tax"],
  council_tax_sdlt_swap: ["council_tax", "stamp_duty_land_tax"],
};

function check(condition, message) {
  if (!condition) throw new Error(message);
}

function isText(value) {
  return typeof value === "string" && value.trim() !== "";
}

function isShare(value) {
  return Number.isFinite(value) && value >= 0 && value <= 1;
}

function readMetadata(meta) {
  check(meta?.schema_version === "3", "Expected schema version 3");
  check(typeof meta.illustrative === "boolean", "Missing illustrative flag");
  check(typeof meta.results_sha256 === "string" && /^[a-f0-9]{64}$/.test(meta.results_sha256), "Invalid checksum field");
  check([meta.built_at, meta.microcosm_release, meta.engine?.policyengine,
    meta.engine?.policyengine_uk, meta.land_dataset_commit].every(isText), "Missing source information");
  check(meta.northern_ireland === "exclude", "Results must leave out Northern Ireland");
  check(isText(meta.land_variable) && Number.isFinite(meta.home_land_factor) && meta.home_land_factor > 0 &&
    isShare(meta.company_land_share) && isShare(meta.supplied_home_land_share), "Invalid land information");
  const settings = meta.disclosure;
  check(settings?.interval === 0.9 && typeof settings.noise === "boolean" &&
    Number.isInteger(settings.min_sources) && Number.isFinite(settings.max_top_share) &&
    Number.isFinite(settings.min_rest_share), "Invalid disclosure settings");

  check(Array.isArray(meta.scenarios) && meta.scenarios.length > 0, "Missing scenarios");
  const years = new Map();
  for (const scenario of meta.scenarios) {
    const { reform, label, year, lvt_rate, replaces, revenue_neutral } = scenario ?? {};
    check(Object.hasOwn(REPLACES, reform) && !years.has(reform) && isText(label) &&
      Number.isInteger(year) && Number.isFinite(lvt_rate) && typeof revenue_neutral === "boolean" &&
      !("components" in scenario), "Invalid scenario");
    const expected = REPLACES[reform];
    check(Array.isArray(replaces) && replaces.length === expected.length &&
      expected.every((tax) => replaces.includes(tax)), "Invalid replaced tax");
    years.set(reform, String(year));
  }
  return years;
}

function modelledAreas(geojson) {
  const seats = new Map(geojson.features.map(({ properties }) => [properties.code, properties.name]));
  check(seats.size && seats.size === geojson.features.length, "Invalid boundaries");
  for (const [code, name] of seats) {
    check(regionFor(code) && isText(name), "Unknown constituency");
    if (isNorthernIreland(code)) seats.delete(code);
  }
  return {
    constituency: seats,
    region: new Map(Object.entries(REGION_NAMES).filter(([code]) => !isNorthernIreland(code))),
    national: new Map([[GB_CODE, GB_NAME]]),
  };
}

function normaliseLabel(name) {
  return name.normalize("NFC").trim().replace(/\s+/g, " ");
}

function areaName({ level, area_code, area_name, outcome }, places) {
  check(Object.hasOwn(LEVELS, level), `Unknown level: ${level}`);
  const { base, groups, optional = [] } = LEVELS[level];
  const [code, ...suffix] = area_code.split("|");
  check(places[base].has(code) && isText(area_name), "Unknown area");
  check(groups ? suffix.length === 1 && [...groups, ...optional].includes(suffix[0]) : !suffix.length,
    "Invalid household group");
  check(OUTCOMES.includes(outcome), "Unknown outcome");
  const name = places[base].get(code);
  if (base === "region") {
    check(normaliseLabel(name).toLowerCase() === normaliseLabel(area_name).toLowerCase(), "Inconsistent region name");
    return area_name;
  }
  check(name === area_name || normaliseLabel(name) === normaliseLabel(area_name), `Inconsistent ${base} name`);
  return name;
}

function directionFor(value, lo, hi) {
  if (lo > 0) return "gain";
  if (hi < 0) return "loss";
  if (lo === 0 && value === 0 && hi === 0) return "no_change";
  return "too_close_to_call";
}

function readFigure(row, noise) {
  const { tier, reason, support_band, direction } = row;
  check(row.estimator === "direct" && row.noise === (noise ? "True" : "False"), "Invalid estimation method");
  if (tier === "withheld") {
    check(
      reason === "disclosure_control" && [row.value, row.lo, row.hi, direction, support_band].every((field) => field === ""),
      "Invalid withheld figure",
    );
    return { tier };
  }

  check((tier === "reported" && reason === "") || (tier === "approximate" && reason === "thin_support"),
    "Invalid reporting tier or reason");
  const [value, lo, hi] = [row.value, row.lo, row.hi].map((field) => {
    check(/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(field) &&
      Number.isFinite(Number(field)), "Expected a number");
    return Number(field);
  });
  check(lo <= value && value <= hi, "Figure outside its interval");
  check(["10–29", "30+"].includes(support_band) || (support_band === "<10" && value === 0),
    "Invalid survey household range");
  if (row.outcome.startsWith("share_")) {
    check(direction === "" && lo >= 0 && hi <= 1, "Invalid share");
  } else {
    check(direction === directionFor(value, lo, hi), "Invalid direction");
  }
  return { tier, value, lo, hi, direction, support_band };
}

// Each metadata reform fixes one year. Index by reform, level and area, then
// by outcome so withholding stays per figure.
// Transition designs live in transitions.csv, separate from these static results.
export async function readResults(meta, geojson, chunks) {
  const years = readMetadata(meta);
  const places = modelledAreas(geojson);
  const byReform = new Map();
  const found = new Set();
  let header;
  await readCsv(chunks, (fields) => {
    if (!header) {
      check(fields.length === COLUMNS.length && COLUMNS.every((key) => fields.includes(key)), "Invalid columns");
      header = fields;
      return;
    }
    check(fields.length === header.length, "Incomplete CSV record");
    const row = {};
    header.forEach((key, i) => { row[key] = fields[i]; });
    const { reform, level, area_code: code, outcome } = row;
    check(years.has(reform), `Unknown reform: ${reform}`);
    check(years.get(reform) === row.year, `Invalid year for ${reform}`);
    const name = areaName(row, places);
    if (!byReform.has(reform)) byReform.set(reform, {});
    const levels = byReform.get(reform);
    levels[level] ??= new Map();
    const areas = levels[level];
    if (!areas.has(code)) areas.set(code, { code, name });
    const area = areas.get(code);
    check(!area[outcome] && area.name === name, "Duplicate result or inconsistent area name");
    area[outcome] = readFigure(row, meta.disclosure.noise);
    found.add(outcome);
  });

  // A release can leave a measure out, but then it must do so everywhere. The
  // publisher writes every level in full, with withheld figures marked. A
  // truncated table must never look like a valid map with blank areas.
  const outcomes = OUTCOMES.filter((outcome) => found.has(outcome));
  for (const reform of years.keys()) {
    for (const [level, { base, groups }] of Object.entries(LEVELS)) {
      const areas = byReform.get(reform)?.[level];
      const codes = [...places[base].keys()].flatMap((code) => groups?.map((group) => `${code}|${group}`) ?? code);
      check(areas && codes.every((code) => areas.has(code)), "Incomplete results");
      for (const area of areas.values()) {
        check(outcomes.every((outcome) => area[outcome]), "Incomplete results");
        // The relative change has the same numerator, so it would give away
        // the average. Without a positive income only the average is shown.
        const average = area.average_change?.tier ?? "withheld";
        const relative = area.relative_change?.tier ?? "withheld";
        check(average !== "withheld" || relative === "withheld", "Recoverable withheld average");
        // Any two visible shares would reveal the third by subtraction,
        // whether it is withheld or left out of the release.
        const shares = SHARES.map((key) => area[key]?.value).filter(Number.isFinite);
        check(shares.length !== 2, "Recoverable withheld share");
        if (shares.length === 3) {
          const sum = shares[0] + shares[1] + shares[2];
          check(Math.abs(sum - 1) < 1e-9, "Inconsistent household shares");
        }
      }
    }
  }
  return { meta, byReform, outcomes };
}
