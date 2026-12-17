import { readCsv } from "./csv";
import { GB_CODE, GB_NAME, isNorthernIreland, regionFor, REGION_NAMES } from "./regions";

// PublicRow from policyengine.disclosure plus the public area label.
const COLUMNS = [
  "level", "area_code", "reform", "year", "outcome", "value", "lo", "hi",
  "direction", "tier", "reason", "support_band", "noise", "estimator", "area_name",
];
const SHARES = ["share_gaining", "share_losing", "share_no_change"];
const OUTCOMES = ["average_change", "relative_change", ...SHARES];
export const GROUP_OUTCOMES = ["average_change", "share_gaining", "share_losing"];
export const GROUPS = ["lower", "middle", "upper"];
const BASE_LEVELS = ["constituency", "region", "national"];
const GROUP_LEVEL = /^(constituency|region|national)_by_(income|wealth)(_group)?$/;
const SCENARIOS = ["council_tax_swap", "council_tax_sdlt_swap"];
const COMPONENTS = ["council_tax", "stamp_duty", "land_value_tax", "other"];

function check(condition, message) {
  if (!condition) throw new Error(message);
}

function isText(value) {
  return typeof value === "string" && value.trim() !== "";
}

function uniqueList(values) {
  return Array.isArray(values) && values.length > 0 && new Set(values).size === values.length;
}

function readMetadata(meta) {
  check(meta?.schema_version === "2", "Expected schema version 2");
  check(typeof meta.illustrative === "boolean", "Missing illustrative flag");
  check(typeof meta.results_sha256 === "string" && /^[a-f0-9]{64}$/.test(meta.results_sha256), "Invalid checksum field");
  check([meta.built_at, meta.microcosm_release, meta.engine?.policyengine,
    meta.engine?.policyengine_uk, meta.land_dataset_commit].every(isText), "Missing source information");
  const settings = meta.disclosure;
  check(settings?.interval === 0.9 && typeof settings.noise === "boolean" &&
    Number.isInteger(settings.min_sources) && Number.isFinite(settings.max_top_share) &&
    Number.isFinite(settings.min_rest_share), "Invalid disclosure settings");

  check(Array.isArray(meta.scenarios) && meta.scenarios.length > 0, "Missing scenarios");
  const years = new Map();
  for (const scenario of meta.scenarios) {
    const { reform, label, year, lvt_rate, replaces, components } = scenario ?? {};
    check(SCENARIOS.includes(reform) && !years.has(reform) && isText(label) &&
      Number.isInteger(year) && Number.isFinite(lvt_rate), "Invalid scenario");
    const stampDuty = reform === "council_tax_sdlt_swap";
    check(
      uniqueList(replaces) && replaces.includes("council_tax") && replaces.length === (stampDuty ? 2 : 1) &&
        replaces.every((tax) => ["council_tax", "stamp_duty", "sdlt", "stamp_duty_land_tax"].includes(tax)),
      "Invalid replaced tax",
    );
    const required = COMPONENTS.filter((tax) => stampDuty || tax !== "stamp_duty").map((tax) => `${reform}.${tax}`);
    check(Array.isArray(components) && components.length === required.length &&
      required.every((part) => components.includes(part)), "Invalid scenario components");
    for (const id of [reform, ...components]) years.set(id, String(year));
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

function areaName({ level, area_code, area_name, reform, outcome }, places) {
  const group = GROUP_LEVEL.exec(level);
  const base = group ? group[1] : level;
  const [code, ...suffix] = area_code.split("|");
  check(BASE_LEVELS.includes(base) && places[base].has(code) && isText(area_name), "Unknown area or level");
  if (group) {
    const tenths = base === "national" && !group[3];
    check((!group[3] || base === "national") && suffix.length === 1 &&
      (tenths ? /^([1-9]|10)$/.test(suffix[0]) : GROUPS.includes(suffix[0])), "Invalid household group");
    check(!reform.includes(".") && GROUP_OUTCOMES.includes(outcome), "Invalid group result");
  } else {
    check(!suffix.length && (OUTCOMES.includes(outcome) || outcome === "total_change"), "Invalid area or outcome");
  }
  if (base === "region") return area_name;
  const name = places[base].get(code);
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

// Each metadata reform (including each component) fixes one year. Index by
// reform, level and area, then by outcome so withholding stays per figure.
// Transition designs live in transitions.csv, separate from these static results.
export async function readResults(meta, geojson, chunks) {
  const years = readMetadata(meta);
  const places = modelledAreas(geojson);
  const byReform = new Map();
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
  });

  // Missing group levels are allowed. A truncated main table must never
  // look like a valid map with blank areas.
  for (const reform of years.keys()) {
    const outcomes = reform.includes(".") ? ["average_change"] : OUTCOMES;
    for (const level of BASE_LEVELS) {
      const areas = byReform.get(reform)?.[level];
      for (const code of places[level].keys()) {
        const area = areas?.get(code);
        check(outcomes.every((outcome) => area?.[outcome]), "Incomplete results");
        // Any two visible shares would reveal the third by subtraction.
        const shares = SHARES.map((key) => area[key]?.value).filter(Number.isFinite);
        check(shares.length !== 2, "Recoverable withheld share");
        if (shares.length === 3) {
          const sum = shares[0] + shares[1] + shares[2];
          check(Math.abs(sum - 1) < 1e-9, "Inconsistent household shares");
        }
      }
    }
  }
  return { meta, byReform };
}
