import { afterAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  assertSafeOutDir,
  buildLocalPreview,
  DEFAULT_OUT_DIR,
  loadNames,
  parseArgs,
  runCli,
  sha256,
} from "../scripts/local_land_preview.js";
import { validateAgainstSchema } from "../src/lib/constituency/contract.js";
import { NUMERIC_FIELDS } from "../src/lib/constituency/measures.js";

const ROOT = path.resolve(import.meta.dir, "..");
const FIXTURES = path.join(import.meta.dir, "fixtures");
const LAND_PATH = path.join(FIXTURES, "synthetic_constituency_land_totals.json");
const HOUSEHOLDS_PATH = path.join(FIXTURES, "synthetic_constituency_households.json");
const schema = JSON.parse(
  readFileSync(path.join(ROOT, "..", "schemas/constituency_results.v1.json"), "utf8"),
);
const landTotals = JSON.parse(readFileSync(LAND_PATH, "utf8"));
const households = JSON.parse(readFileSync(HOUSEHOLDS_PATH, "utf8"));
const names = loadNames();
const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const tempDirs = [];

function tempDir() {
  const dir = mkdtempSync(path.join(os.tmpdir(), "lvt-preview-test-"));
  tempDirs.push(dir);
  return dir;
}

afterAll(() => {
  for (const dir of tempDirs) rmSync(dir, { recursive: true, force: true });
});

function build(overrides = {}) {
  return buildLocalPreview({
    landTotals,
    households,
    names,
    microcosmCommit: COMMIT,
    builtAt: "2000-01-01T00:00:00Z",
    ...overrides,
  });
}

describe("converter on synthetic land totals", () => {
  const preview = build();

  test("writes a file that validates against the published schema", () => {
    expect(validateAgainstSchema(preview, schema)).toEqual([]);
  });

  test("is not illustrative and names the Microcosm commit", () => {
    expect(preview.illustrative).toBe(false);
    expect(preview.provenance.microcosm_release).toBe(`microcosm@${COMMIT}`);
    expect(preview.provenance.land_dataset_commit).toBe(COMMIT);
    expect(preview.provenance.local_preview.variant).toBe("central");
  });

  test("fills only the mean land value, as land total over households", () => {
    expect(preview.rows.map((row) => [row.code, row.name, row.mean_land_value_gbp])).toEqual([
      ["E14001063", "Aldershot", 100000],
      ["E14001064", "Aldridge-Brownhills", 100000],
      ["E14001065", "Altrincham and Sale West", 100000],
      ["W07000081", "Aberafan Maesteg", null],
    ]);
    for (const row of preview.rows) {
      expect(row.withheld).toBe(false);
      for (const field of NUMERIC_FIELDS.filter((f) => f !== "mean_land_value_gbp")) {
        expect(row[field]).toBeNull();
      }
    }
    expect(preview.provenance.local_preview.rows_without_households).toBe(1);
  });

  test("reads another variant when asked", () => {
    const kappa = build({ variant: "kappa_0_75" });
    expect(kappa.rows[0].mean_land_value_gbp).toBe(50000);
  });

  test("rejects unknown variants, mismatched lengths, bad commits and unknown codes", () => {
    expect(() => build({ variant: "nope" })).toThrow(/Unknown variant "nope".*central, kappa_0_75/);
    const short = structuredClone(landTotals);
    short.variants.central.land.pop();
    expect(() => build({ landTotals: short })).toThrow(/one value per constituency/);
    const negative = structuredClone(landTotals);
    negative.variants.central.land[0] = -1;
    expect(() => build({ landTotals: negative })).toThrow(/non-negative/);
    expect(() => build({ microcosmCommit: "main" })).toThrow(/not a git sha/);
    const unknown = structuredClone(landTotals);
    unknown.constituencies[0] = "E14009999";
    expect(() => build({ landTotals: unknown })).toThrow(/not in the July 2024 boundary file/);
    expect(() => build({ landTotals: { ...landTotals, kind: "other" } })).toThrow(/kind/);
    expect(() => build({ households: { E14001063: 1 } })).toThrow(/households/);
  });
});

describe("command line", () => {
  test("needs a households file and exactly one input", () => {
    expect(() => parseArgs([LAND_PATH])).toThrow(/--households/);
    expect(() => parseArgs(["--households", HOUSEHOLDS_PATH])).toThrow(/exactly one/);
    expect(() => parseArgs([LAND_PATH, "--households"])).toThrow(/needs a value/);
    expect(() => parseArgs([LAND_PATH, "--households", HOUSEHOLDS_PATH, "--bogus", "1"])).toThrow(
      /Unknown option/,
    );
  });

  test("defaults to the gitignored .local-preview folder", () => {
    expect(DEFAULT_OUT_DIR).toBe(path.join(ROOT, ".local-preview"));
    const gitignore = readFileSync(path.join(ROOT, "..", ".gitignore"), "utf8");
    expect(gitignore.split("\n")).toContain("dashboard/.local-preview/");
  });

  test("refuses to write anywhere under public/", () => {
    expect(() => assertSafeOutDir(path.join(ROOT, "public"))).toThrow(/Refusing/);
    expect(() => assertSafeOutDir(path.join(ROOT, "public", "data"))).toThrow(/Refusing/);
    expect(assertSafeOutDir(path.join(ROOT, "public-other"))).toBe(path.join(ROOT, "public-other"));
  });

  test("writes the preview to the folder it is given", () => {
    const outDir = tempDir();
    const target = runCli(
      [LAND_PATH, "--households", HOUSEHOLDS_PATH, "--microcosm-commit", COMMIT, "--out-dir", outDir],
      { now: () => "2000-01-01T00:00:00Z", log: () => {} },
    );
    expect(target).toBe(path.join(outDir, "constituency_results.json"));
    const written = JSON.parse(readFileSync(target, "utf8"));
    expect(written).toEqual(
      build({
        sourceName: "synthetic_constituency_land_totals.json",
        sourceSha256: sha256(readFileSync(LAND_PATH, "utf8")),
        householdsSha256: sha256(readFileSync(HOUSEHOLDS_PATH, "utf8")),
      }),
    );
    expect(written.provenance.local_preview.source_sha256).toMatch(/^[0-9a-f]{64}$/);
  });

  test("fails when it cannot name the Microcosm commit", () => {
    const outDir = tempDir();
    const loose = path.join(outDir, "constituency_land_totals.json");
    writeFileSync(loose, JSON.stringify(landTotals));
    expect(() =>
      runCli([loose, "--households", HOUSEHOLDS_PATH, "--out-dir", outDir], { log: () => {} }),
    ).toThrow(/--microcosm-commit/);
  });

  test("runs as a script and exits non-zero on bad input", () => {
    const outDir = tempDir();
    const ok = spawnSync(
      process.execPath,
      [
        path.join(ROOT, "scripts/local_land_preview.js"),
        LAND_PATH,
        "--households",
        HOUSEHOLDS_PATH,
        "--microcosm-commit",
        COMMIT,
        "--out-dir",
        outDir,
      ],
      { encoding: "utf8" },
    );
    expect(ok.status).toBe(0);
    expect(existsSync(path.join(outDir, "constituency_results.json"))).toBe(true);
    const bad = spawnSync(
      process.execPath,
      [path.join(ROOT, "scripts/local_land_preview.js"), LAND_PATH, "--households", HOUSEHOLDS_PATH, "--variant", "nope", "--microcosm-commit", COMMIT, "--out-dir", outDir],
      { encoding: "utf8" },
    );
    expect(bad.status).toBe(1);
    expect(bad.stderr).toMatch(/Unknown variant/);
  });
});
