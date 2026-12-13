// Build a local, never-published preview of the constituency map from
// Microcosm's constituency land totals.
//
// Usage:
//   bun scripts/local_land_preview.js <constituency_land_totals.json> \
//     --households <households.json> [--variant central] \
//     [--microcosm-commit <sha>] [--out-dir <dir>]
//
// <constituency_land_totals.json> is Microcosm's
// packages/microcosm-build/src/microcosm/build/uk/constituency_land_totals.json:
// total land value under homes for each July 2024 constituency in England and
// Wales, per modelling variant. It carries totals, not household counts, so a
// mean per household needs a denominator: <households.json> is
// {"households": {"<constituency code>": <households>, ...}} from a source you
// choose; the script records its sha256.
//
// The output fills only mean_land_value_gbp (every other figure is null), sets
// "illustrative": false and names the Microcosm commit in its provenance. It
// goes to dashboard/.local-preview/, which git ignores. Never commit it and
// never point the deployed page at it; `bun run dev` can load it through the
// development-only file picker on the Constituencies tab.

import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { CODE_PATTERN, validateAgainstSchema } from "../src/lib/constituency/contract.js";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const DASHBOARD_DIR = path.resolve(SCRIPT_DIR, "..");
export const DEFAULT_OUT_DIR = path.join(DASHBOARD_DIR, ".local-preview");
export const OUTPUT_NAME = "constituency_results.json";
const DEFAULT_GEOMETRY = path.join(DASHBOARD_DIR, "public", "data", "geo", "westminster_2024_buc.geo.json");
const SCHEMA_PATH = path.resolve(DASHBOARD_DIR, "..", "schemas", "constituency_results.v1.json");
const LAND_TOTALS_KIND = "uk_constituency_land_totals";
const NOT_USED = "not used: land values only";
const COMMIT_PATTERN = /^[0-9a-f]{7,40}(\+dirty)?$/;

export function sha256(text) {
  return createHash("sha256").update(text).digest("hex");
}

export function parseArgs(argv) {
  const options = { variant: "central" };
  const positional = [];
  const flags = {
    "--households": "householdsPath",
    "--variant": "variant",
    "--microcosm-commit": "microcosmCommit",
    "--out-dir": "outDir",
    "--geometry": "geometryPath",
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg in flags) {
      const value = argv[i + 1];
      if (value === undefined || value.startsWith("--")) {
        throw new Error(`${arg} needs a value`);
      }
      options[flags[arg]] = value;
      i += 1;
    } else if (arg.startsWith("--")) {
      throw new Error(`Unknown option ${arg}`);
    } else {
      positional.push(arg);
    }
  }
  if (positional.length !== 1) {
    throw new Error("Pass exactly one constituency_land_totals.json path");
  }
  if (!options.householdsPath) {
    throw new Error("Pass --households <households.json>: the land file has totals, not household counts");
  }
  return { landTotalsPath: positional[0], ...options };
}

// The preview must never land where Next serves files or where the deployed
// page reads data.
export function assertSafeOutDir(outDir) {
  const resolved = path.resolve(outDir);
  const publicDir = path.join(DASHBOARD_DIR, "public");
  if (resolved === publicDir || resolved.startsWith(`${publicDir}${path.sep}`)) {
    throw new Error(`Refusing to write a local preview under ${publicDir}`);
  }
  return resolved;
}

export function detectMicrocosmCommit(landTotalsPath) {
  const dir = path.dirname(path.resolve(landTotalsPath));
  const head = spawnSync("git", ["-C", dir, "rev-parse", "HEAD"], { encoding: "utf8" });
  if (head.status !== 0) {
    return null;
  }
  const status = spawnSync(
    "git",
    ["-C", dir, "status", "--porcelain", "--", path.resolve(landTotalsPath)],
    { encoding: "utf8" },
  );
  const dirty = status.status === 0 && status.stdout.trim() !== "";
  return `${head.stdout.trim()}${dirty ? "+dirty" : ""}`;
}

function checkLandTotals(landTotals, variant) {
  if (landTotals?.kind !== LAND_TOTALS_KIND) {
    throw new Error(`Expected kind "${LAND_TOTALS_KIND}", got ${JSON.stringify(landTotals?.kind)}`);
  }
  const codes = landTotals.constituencies;
  if (!Array.isArray(codes) || codes.length === 0) {
    throw new Error("constituencies is not a non-empty list");
  }
  const badCode = codes.find((code) => typeof code !== "string" || !CODE_PATTERN.test(code));
  if (badCode !== undefined) {
    throw new Error(`Invalid constituency code ${JSON.stringify(badCode)}`);
  }
  if (new Set(codes).size !== codes.length) {
    throw new Error("constituencies has duplicate codes");
  }
  const variants = landTotals.variants ?? {};
  if (!(variant in variants)) {
    throw new Error(
      `Unknown variant "${variant}"; the file has: ${Object.keys(variants).sort().join(", ")}`,
    );
  }
  const land = variants[variant].land;
  if (!Array.isArray(land) || land.length !== codes.length) {
    throw new Error(`variants.${variant}.land does not have one value per constituency`);
  }
  const badValue = land.findIndex((value) => typeof value !== "number" || !Number.isFinite(value) || value < 0);
  if (badValue !== -1) {
    throw new Error(`variants.${variant}.land[${badValue}] is not a non-negative number`);
  }
  return { codes, land };
}

export function buildLocalPreview({
  landTotals,
  households,
  names,
  microcosmCommit,
  variant = "central",
  builtAt = new Date().toISOString(),
  sourceName = "constituency_land_totals.json",
  sourceSha256 = null,
  householdsSha256 = null,
}) {
  if (!COMMIT_PATTERN.test(microcosmCommit ?? "")) {
    throw new Error(`Microcosm commit ${JSON.stringify(microcosmCommit)} is not a git sha`);
  }
  const { codes, land } = checkLandTotals(landTotals, variant);
  const counts = households?.households;
  if (!counts || typeof counts !== "object") {
    throw new Error('The households file needs a "households" object of code to count');
  }

  const rows = codes.map((code, index) => {
    const name = names.get(code);
    if (!name) {
      throw new Error(`Constituency ${code} is not in the July 2024 boundary file`);
    }
    const count = counts[code];
    const mean = typeof count === "number" && count > 0 ? Math.round(land[index] / count) : null;
    return {
      code,
      name,
      households: null,
      mean_net_change_gbp: null,
      share_better_off: null,
      share_worse_off: null,
      mean_lvt_gbp: null,
      mean_council_tax_gbp: null,
      mean_land_value_gbp: mean,
      withheld: false,
      withheld_reason: null,
    };
  });

  return {
    schema_version: "1",
    illustrative: false,
    provenance: {
      microcosm_release: `microcosm@${microcosmCommit}`,
      engine: { policyengine: NOT_USED, policyengine_uk: NOT_USED },
      land_dataset_commit: microcosmCommit,
      built_at: builtAt,
      local_preview: {
        note: "Local preview only: never commit or publish this file",
        source_file: sourceName,
        source_sha256: sourceSha256,
        source_kind: landTotals.kind,
        source_method: landTotals.method ?? null,
        source_built_on: landTotals.built_on ?? null,
        source_stock_date: landTotals.stock_date ?? null,
        source_inputs_sha256: landTotals.inputs_sha256 ?? null,
        variant,
        households_sha256: householdsSha256,
        rows_without_households: rows.filter((row) => row.mean_land_value_gbp === null).length,
      },
    },
    scenario: {
      id: "local-land-preview",
      label: "Local preview: land values only, no reform modelled",
      lvt_rate: 0,
      revenue_neutral: false,
      replaces: ["council_tax"],
      year: Number.isInteger(landTotals.basis_year) ? landTotals.basis_year : 0,
    },
    geography: "westminster_2024",
    rows,
  };
}

export function loadNames(geometryPath = DEFAULT_GEOMETRY) {
  const geojson = JSON.parse(readFileSync(geometryPath, "utf8"));
  return new Map(geojson.features.map((feature) => [feature.properties.code, feature.properties.name]));
}

export function runCli(argv, { now = () => new Date().toISOString(), log = console.log } = {}) {
  const options = parseArgs(argv);
  const outDir = assertSafeOutDir(options.outDir ?? DEFAULT_OUT_DIR);
  const landText = readFileSync(options.landTotalsPath, "utf8");
  const householdsText = readFileSync(options.householdsPath, "utf8");
  const microcosmCommit = options.microcosmCommit ?? detectMicrocosmCommit(options.landTotalsPath);
  if (!microcosmCommit) {
    throw new Error("Could not read the Microcosm commit from git; pass --microcosm-commit <sha>");
  }

  const preview = buildLocalPreview({
    landTotals: JSON.parse(landText),
    households: JSON.parse(householdsText),
    names: loadNames(options.geometryPath ?? DEFAULT_GEOMETRY),
    microcosmCommit,
    variant: options.variant,
    builtAt: now(),
    sourceName: path.basename(options.landTotalsPath),
    sourceSha256: sha256(landText),
    householdsSha256: sha256(householdsText),
  });

  if (existsSync(SCHEMA_PATH)) {
    const errors = validateAgainstSchema(preview, JSON.parse(readFileSync(SCHEMA_PATH, "utf8")));
    if (errors.length > 0) {
      throw new Error(`Preview does not match the schema:\n${errors.join("\n")}`);
    }
  }

  mkdirSync(outDir, { recursive: true });
  const target = path.join(outDir, OUTPUT_NAME);
  writeFileSync(target, `${JSON.stringify(preview, null, 2)}\n`);
  const filled = preview.rows.filter((row) => row.mean_land_value_gbp !== null).length;
  log(`Wrote ${preview.rows.length} rows (${filled} with a mean land value) to ${target}`);
  return target;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    runCli(process.argv.slice(2));
  } catch (error) {
    console.error(error.message);
    process.exit(1);
  }
}
