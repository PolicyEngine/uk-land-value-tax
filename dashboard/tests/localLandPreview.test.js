import { afterAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import {
  copyFileSync,
  existsSync,
  linkSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  assertSafeOutDir,
  buildLocalPreview,
  DEFAULT_OUT_DIR,
  detectMicrocosmCommit,
  loadNames,
  OUTPUT_NAME,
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

// Scratch git repositories for the guards. Commits skip signing and hooks so
// the tests do not depend on the machine's git configuration.
function git(cwd, ...args) {
  const result = spawnSync(
    "git",
    [
      "-C",
      cwd,
      "-c",
      "user.name=Test",
      "-c",
      "user.email=test@example.com",
      "-c",
      "commit.gpgsign=false",
      "-c",
      "core.hooksPath=/dev/null",
      ...args,
    ],
    { encoding: "utf8" },
  );
  if (result.status !== 0) throw new Error(`git ${args.join(" ")} failed: ${result.stderr}`);
  return result.stdout.trim();
}

function scratchRepo(files) {
  const dir = realpathSync(tempDir());
  git(dir, "init", "-q");
  for (const [relative, text] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, relative)), { recursive: true });
    writeFileSync(path.join(dir, relative), text);
  }
  git(dir, "add", "-A");
  git(dir, "commit", "-q", "-m", "scratch");
  return dir;
}

const noCommit = (reason) => ({ commit: null, reason: expect.stringMatching(reason) });

const MICROCOSM_LAND = "packages/microcosm-build/src/microcosm/build/uk/constituency_land_totals.json";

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

  test("rejects arrays, empty mappings and counts unrelated to the land file", () => {
    for (const counts of [[], {}, { E14001066: 42 }]) {
      expect(() => build({ households: { households: counts } })).toThrow(/household/i);
    }
  });

  test("validates every supplied household count, even with some valid matches", () => {
    for (const count of ["42", null, false, 0, -1, Infinity, NaN]) {
      const counts = { E14001063: 42, E14001064: count };
      expect(() => build({ households: { households: counts } })).toThrow(/E14001064/);
    }
    const tiny = { E14001063: Number.MIN_VALUE };
    expect(() => build({ households: { households: tiny } })).toThrow(/non-finite mean/);
    const malformed = { E14001063: 42, invalid: 11 };
    expect(() => build({ households: { households: malformed } })).toThrow(/invalid/);
  });

  test("accepts partial coverage and fractional household weights", () => {
    const counts = { E14001063: 2.5, E14001066: 11 };
    const partial = build({ households: { households: counts } });
    expect(partial.rows.map((row) => row.mean_land_value_gbp)).toEqual([400000000, null, null, null]);
    expect(partial.provenance.local_preview.rows_without_households).toBe(3);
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
  });

  test("refuses a case variant of public/ and a link into it", () => {
    expect(() => assertSafeOutDir(path.join(ROOT, "Public", "data"))).toThrow(/Refusing/);
    expect(() => assertSafeOutDir(path.join(ROOT, "PUBLIC"))).toThrow(/Refusing/);
    const link = path.join(tempDir(), "looks-harmless");
    symlinkSync(path.join(ROOT, "public"), link);
    expect(() => assertSafeOutDir(link)).toThrow(/Refusing/);
    expect(() => assertSafeOutDir(path.join(link, "data", "new"))).toThrow(/Refusing/);
  });

  test("inside this repository, allows only dashboard/.local-preview/", () => {
    expect(() => assertSafeOutDir(path.join(ROOT, "public-other"))).toThrow(/Refusing/);
    expect(() => assertSafeOutDir(path.join(ROOT, "..", "data"))).toThrow(/Refusing/);
    expect(() => assertSafeOutDir(path.join(ROOT, "src"))).toThrow(/Refusing/);
    expect(() => assertSafeOutDir(path.join(ROOT, ".."))).toThrow(/Refusing/);
    expect(assertSafeOutDir(DEFAULT_OUT_DIR)).toBe(DEFAULT_OUT_DIR);
    expect(assertSafeOutDir(path.join(DEFAULT_OUT_DIR, "run-2"))).toBe(
      path.join(DEFAULT_OUT_DIR, "run-2"),
    );
  });

  test("refuses a .local-preview that links into public/", () => {
    const repo = scratchRepo({
      ".gitignore": "dashboard/.local-preview/\n",
      "dashboard/public/data/keep.json": "{}\n",
    });
    symlinkSync(path.join(repo, "dashboard", "public"), path.join(repo, "dashboard", ".local-preview"));
    expect(() => assertSafeOutDir(path.join(repo, "dashboard", ".local-preview"), { repoDir: repo })).toThrow(
      /Refusing/,
    );
  });

  test("outside this repository, refuses folders another git checkout would pick up", () => {
    const other = scratchRepo({ ".gitignore": "scratch/\n", "README.md": "other\n" });
    expect(() => assertSafeOutDir(other)).toThrow(/does not ignore/);
    expect(() => assertSafeOutDir(path.join(other, "results", "new"))).toThrow(/does not ignore/);
    expect(assertSafeOutDir(path.join(other, "scratch"))).toBe(path.join(other, "scratch"));
    const loose = tempDir();
    expect(assertSafeOutDir(path.join(loose, "preview"))).toBe(path.join(loose, "preview"));
  });

  test("refuses output links without changing the linked file", () => {
    const outDir = tempDir();
    const target = path.join(outDir, OUTPUT_NAME);
    const fixture = path.join(tempDir(), "synthetic-published.json");
    const args = [
      LAND_PATH, "--households", HOUSEHOLDS_PATH, "--microcosm-commit", COMMIT, "--out-dir", outDir,
    ];
    const original = JSON.stringify({ illustrative: true });
    writeFileSync(fixture, original);
    for (const link of [symlinkSync, linkSync]) {
      link(fixture, target);
      expect(() => runCli(args)).toThrow(/Refusing.*link/);
      expect(readFileSync(fixture, "utf8")).toBe(original);
      expect(readFileSync(target, "utf8")).toBe(original);
      expect(readdirSync(outDir)).toEqual([OUTPUT_NAME]);
      rmSync(target);
    }
    rmSync(fixture);
    symlinkSync(fixture, target);
    expect(() => runCli(args)).toThrow(/Refusing.*link/);
    expect(existsSync(fixture)).toBe(false);
  });

  test("replaces an existing preview with a new file in the same folder", () => {
    const outDir = tempDir();
    const previous = path.join(outDir, OUTPUT_NAME);
    writeFileSync(previous, "{}");
    const inode = statSync(previous).ino;
    const target = runCli(
      [LAND_PATH, "--households", HOUSEHOLDS_PATH, "--microcosm-commit", COMMIT, "--out-dir", outDir],
      { now: () => "2000-01-01T00:00:00Z", log: () => {} },
    );
    expect(target).toBe(path.join(outDir, "constituency_results.json"));
    expect(statSync(target).ino).not.toBe(inode);
    expect(readdirSync(outDir)).toEqual([OUTPUT_NAME]);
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

  test("reads the commit only for a file git tracks in a Microcosm checkout", () => {
    const landText = readFileSync(LAND_PATH, "utf8");
    const microcosm = scratchRepo({ [MICROCOSM_LAND]: landText, ".gitignore": "local/\n" });
    const head = git(microcosm, "rev-parse", "HEAD");
    const tracked = path.join(microcosm, MICROCOSM_LAND);
    expect(detectMicrocosmCommit(tracked)).toEqual({ commit: head, reason: null });

    writeFileSync(tracked, `${landText}\n`);
    expect(detectMicrocosmCommit(tracked).commit).toBe(`${head}+dirty`);
    git(microcosm, "checkout", "-q", "--", MICROCOSM_LAND);

    const untracked = path.join(microcosm, "copy.json");
    copyFileSync(tracked, untracked);
    expect(detectMicrocosmCommit(untracked)).toEqual(noCommit(/does not track/));

    mkdirSync(path.join(microcosm, "local"));
    const ignored = path.join(microcosm, "local", "constituency_land_totals.json");
    copyFileSync(tracked, ignored);
    expect(detectMicrocosmCommit(ignored)).toEqual(noCommit(/does not track/));

    const other = scratchRepo({ "data/constituency_land_totals.json": landText });
    expect(detectMicrocosmCommit(path.join(other, "data", "constituency_land_totals.json"))).toEqual(
      noCommit(/not a Microcosm checkout/),
    );

    const outside = path.join(tempDir(), "constituency_land_totals.json");
    copyFileSync(tracked, outside);
    expect(detectMicrocosmCommit(outside)).toEqual(noCommit(/not inside a git checkout/));
  });

  test("names the Microcosm commit read from git in the written preview", () => {
    const microcosm = scratchRepo({ [MICROCOSM_LAND]: readFileSync(LAND_PATH, "utf8") });
    const head = git(microcosm, "rev-parse", "HEAD");
    const target = runCli(
      [path.join(microcosm, MICROCOSM_LAND), "--households", HOUSEHOLDS_PATH, "--out-dir", tempDir()],
      { log: () => {} },
    );
    const written = JSON.parse(readFileSync(target, "utf8"));
    expect(written.provenance.microcosm_release).toBe(`microcosm@${head}`);
    expect(written.provenance.land_dataset_commit).toBe(head);
  });

  test("refuses to borrow this repository's commit for a land file kept here", () => {
    expect(detectMicrocosmCommit(LAND_PATH)).toEqual(noCommit(/not a Microcosm checkout/));
    expect(() =>
      runCli([LAND_PATH, "--households", HOUSEHOLDS_PATH, "--out-dir", tempDir()], { log: () => {} }),
    ).toThrow(/--microcosm-commit/);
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
