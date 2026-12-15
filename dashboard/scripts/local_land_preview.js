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
// choose. Counts must be positive numbers. Omit codes without a count and
// include at least one code from the land file. The script records its sha256.
//
// The output fills only mean_land_value_gbp (every other figure is null), sets
// "illustrative": false and names the Microcosm commit in its provenance. The
// commit is read from git only when the land file is tracked in a Microcosm
// checkout; for a copy, pass --microcosm-commit. The output goes to
// dashboard/.local-preview/, which git ignores; --out-dir may name another
// folder outside this repository, as long as it is in no git checkout or one
// that ignores it.
// Never commit the output and never point the deployed page at it;
// `bun run dev` can load it through the development-only file picker on the
// Constituencies tab.

import { spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import {
  closeSync,
  existsSync,
  lstatSync,
  mkdirSync,
  openSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { CODE_PATTERN, validateAgainstSchema } from "../src/lib/constituency/contract.js";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const DASHBOARD_DIR = path.resolve(SCRIPT_DIR, "..");
const REPO_DIR = path.resolve(DASHBOARD_DIR, "..");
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

function runGit(cwd, args) {
  const result = spawnSync("git", ["-C", cwd, ...args], { encoding: "utf8" });
  return {
    ran: !result.error,
    ok: !result.error && result.status === 0,
    stdout: result.stdout ?? "",
  };
}

function entryExists(p) {
  try {
    lstatSync(p);
    return true;
  } catch {
    return false;
  }
}

// The real location of p: its nearest existing ancestor resolved through
// symlinks (and, on case-insensitive disks, to its on-disk case), with the
// part that does not exist yet appended.
export function realLocation(p) {
  let existing = path.resolve(p);
  const tail = [];
  while (!entryExists(existing)) {
    const parent = path.dirname(existing);
    if (parent === existing) break;
    tail.unshift(path.basename(existing));
    existing = parent;
  }
  let realExisting;
  try {
    realExisting = realpathSync.native(existing);
  } catch {
    throw new Error(`Refusing to write a local preview through ${existing}, which does not resolve`);
  }
  return { real: path.join(realExisting, ...tail), existing: realExisting };
}

// Compare whole path segments, optionally ignoring case so that a case
// variant of a folder counts as that folder.
function isWithin(child, parent, { ignoreCase = false } = {}) {
  const fold = (p) => (ignoreCase ? p.toLowerCase() : p);
  const relative = path.relative(fold(parent), fold(child));
  return relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative));
}

// The preview holds real Microcosm-derived figures, so it may only go where
// git will not pick it up: this repository's dashboard/.local-preview/, or a
// folder outside every git work tree, or one that git ignores. Paths are
// checked after resolving symlinks and case, so dashboard/Public/data or a
// link into public/ is refused like public/ itself.
export function assertSafeOutDir(outDir, { repoDir = REPO_DIR } = {}) {
  const { real, existing } = realLocation(outDir);
  const realRepo = realpathSync.native(repoDir);
  const allowed = path.join(realRepo, "dashboard", ".local-preview");
  if (isWithin(real, realRepo, { ignoreCase: true }) && !isWithin(real, allowed)) {
    throw new Error(
      `Refusing to write a local preview to ${real}: inside this repository it may only go to ${allowed}`,
    );
  }
  const workTree = runGit(existing, ["rev-parse", "--show-toplevel"]);
  if (workTree.ok) {
    const target = path.join(real, OUTPUT_NAME);
    const ignored = runGit(existing, ["check-ignore", "-q", "--", target]);
    if (!ignored.ok) {
      throw new Error(
        `Refusing to write a local preview to ${real}: git in ${workTree.stdout.trim()} does not ignore it`,
      );
    }
  }
  return path.resolve(outDir);
}

// The Microcosm commit the land file came from. Only a file that git tracks
// in a Microcosm checkout (one with packages/microcosm-build) names a commit:
// a copy anywhere else, tracked or not, would borrow another repository's sha.
export function detectMicrocosmCommit(landTotalsPath) {
  let file;
  try {
    file = realpathSync.native(path.resolve(landTotalsPath));
  } catch {
    return { commit: null, reason: `${landTotalsPath} does not resolve` };
  }
  const top = runGit(path.dirname(file), ["rev-parse", "--show-toplevel"]);
  if (!top.ok) {
    return { commit: null, reason: "the land file is not inside a git checkout" };
  }
  const root = realpathSync.native(top.stdout.trim());
  if (!existsSync(path.join(root, "packages", "microcosm-build"))) {
    return {
      commit: null,
      reason: `${root} is not a Microcosm checkout (it has no packages/microcosm-build)`,
    };
  }
  const relative = path.relative(root, file);
  if (!runGit(root, ["ls-files", "--error-unmatch", "--", relative]).ok) {
    return { commit: null, reason: `git does not track ${relative} in ${root}` };
  }
  const head = runGit(root, ["rev-parse", "HEAD"]);
  if (!head.ok) {
    return { commit: null, reason: `could not read HEAD in ${root}` };
  }
  const status = runGit(root, ["status", "--porcelain", "--", relative]);
  const dirty = !status.ok || status.stdout.trim() !== "";
  return { commit: `${head.stdout.trim()}${dirty ? "+dirty" : ""}`, reason: null };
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

function checkHouseholds(households, codes) {
  const counts = households?.households;
  if (!counts || typeof counts !== "object" || Array.isArray(counts)) {
    throw new Error('The households file needs a "households" object of code to count');
  }
  for (const [code, count] of Object.entries(counts)) {
    if (!CODE_PATTERN.test(code)) {
      throw new Error(`Invalid constituency code ${JSON.stringify(code)} in the households file`);
    }
    if (!Number.isFinite(count) || count <= 0) {
      throw new Error(`The household count for ${code} must be a positive finite number`);
    }
  }
  if (!codes.some((code) => Object.hasOwn(counts, code))) {
    throw new Error("No household counts match a constituency in the land file");
  }
  return counts;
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
  const counts = checkHouseholds(households, codes);

  const rows = codes.map((code, index) => {
    const name = names.get(code);
    if (!name) {
      throw new Error(`Constituency ${code} is not in the July 2024 boundary file`);
    }
    const count = counts[code];
    const mean = count === undefined ? null : Math.round(land[index] / count);
    if (mean !== null && !Number.isFinite(mean)) {
      throw new Error(`The land total and household count for ${code} produce a non-finite mean`);
    }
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
      label: "Local preview of land values",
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

function writePreview(outDir, preview) {
  mkdirSync(outDir, { recursive: true });
  const target = path.join(outDir, OUTPUT_NAME);
  const existing = lstatSync(target, { throwIfNoEntry: false });
  if (existing && (!existing.isFile() || existing.nlink > 1)) {
    throw new Error(`Refusing to replace a link or special file at ${target}`);
  }

  // Never open the destination for writing, even if a link appears after lstat.
  const temporary = path.join(outDir, `.${OUTPUT_NAME}.${randomUUID()}.tmp`);
  const fd = openSync(temporary, "wx", 0o600);
  try {
    try {
      writeFileSync(fd, `${JSON.stringify(preview, null, 2)}\n`);
    } finally {
      closeSync(fd);
    }
    renameSync(temporary, target);
  } catch (error) {
    rmSync(temporary, { force: true });
    throw error;
  }
  return target;
}

export function runCli(argv, { now = () => new Date().toISOString(), log = console.log } = {}) {
  const options = parseArgs(argv);
  const outDir = assertSafeOutDir(options.outDir ?? DEFAULT_OUT_DIR);
  const landText = readFileSync(options.landTotalsPath, "utf8");
  const householdsText = readFileSync(options.householdsPath, "utf8");
  let microcosmCommit = options.microcosmCommit;
  if (!microcosmCommit) {
    const detected = detectMicrocosmCommit(options.landTotalsPath);
    if (!detected.commit) {
      throw new Error(
        `Could not read the Microcosm commit from git (${detected.reason}); pass --microcosm-commit <sha>`,
      );
    }
    microcosmCommit = detected.commit;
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

  const target = writePreview(outDir, preview);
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
