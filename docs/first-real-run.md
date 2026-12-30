# The first run on real households

Follow this page from top to bottom. You need access to the private Hugging Face repository `policyengine/populace-uk-private`. Nothing here sends results anywhere.

**This run is a rehearsal.** The build below draws home buyers at random, so tenants can be buyers. [microcosm#2225](https://github.com/PolicyEngine/microcosm/pull/2225) fixes that, and the published results need a full build made after it. The build below has the two buying columns only as defaults, so expect to need `--sdlt-method drawn`.

## 1. Install

Use Python 3.13, `policyengine` 6.28.11 and `policyengine-uk` 3.12.3. From the root of this repository:

```sh
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e '.[simulation]' 'policyengine==6.28.11' 'policyengine-uk==3.12.3'
```

The download needs a Hugging Face login with access (`hf auth login`). The report step needs `pdftotext` (from Poppler) and Tectonic or `latexmk`.

## 2. Get the files

Use Microcosm's **dense** build. The national build has no land values for main homes.

```sh
RELEASE=uk-local-candidate-f100-s42-20261219T095552Z-512d2059
hf download policyengine/populace-uk-private --repo-type dataset \
  --revision 9b36d85687d9f2bedb9070e2daaa97c62be32b64 --local-dir .internal/download \
  releases/microcosm-uk-2024-25-dense/$RELEASE/microcosm_uk_2024_25_dense.h5
mkdir -p .internal/data
mv .internal/download/releases/microcosm-uk-2024-25-dense/$RELEASE/*.h5 .internal/data/
cp "$(python -c 'import policyengine; print(policyengine.__path__[0])')/data/uk_geography/constituencies_2024.csv" .internal/data/
```

Save this as `.internal/manifest.json`. It is this project's own format. Microcosm's `release_manifest.json` is a different file and won't work.

```json
{
  "release": "uk-local-candidate-f100-s42-20261219T095552Z-512d2059",
  "land_dataset_commit": "8960c8fbc9b166802f6f47665873ef91ff60a2b3",
  "engine": {"policyengine": "6.28.11", "policyengine_uk": "3.12.3"},
  "dataset_year": 2024,
  "files": [
    {
      "name": "microcosm_uk_2024_25_dense.h5",
      "role": "dataset",
      "sha256": "35f66f6057099e15933141e237e23445df6562282c28a25ca8e9da3ef4e170f1"
    },
    {
      "name": "constituencies_2024.csv",
      "role": "constituency_names",
      "sha256": "fbef1cee57e01747eac3ea3df4d01563d3b3911055f17ab0f20bf5dfcbd069ab"
    }
  ]
}
```

For another build, change `release` to its build id, `land_dataset_commit` to the Microcosm commit it was built from, and the file's name, hash and year.

## 3. Check first

Set `LAND` to the folder `packages/microcosm-build/src/microcosm/build/uk` of a Microcosm checkout at the manifest's `land_dataset_commit`. Nothing checks that commit for you. At the commit above, `shasum -a 256 "$LAND/la_land_shares.json"` gives `97954e085e05859f9f169cb7d6d77609b731f00a9bdf0aba6030800c88e25658`.

```sh
OPTIONS=(--manifest .internal/manifest.json --data-dir .internal/data --confirm-public)
DEFERRAL=(--transition-params params/transition)
PATTERN=(--land-pattern mhclg --land-file "$LAND/la_land_shares.json")
uk-land-value-tax-build preflight "${OPTIONS[@]}" "${DEFERRAL[@]}" --output-dir ../lvt-run/route-a
uk-land-value-tax-build preflight "${OPTIONS[@]}" "${PATTERN[@]}" --output-dir ../lvt-run/mhclg
```

The second command also checks the land file against `stock_cells_structure.json` in the same folder, and that it has the local authority of every household in England.

Preflight writes nothing. It lists every problem it finds, with what to do. Fix them and run it again until it says it found nothing that would stop `publish`.

If it says the buying columns are missing or that too few owners have a chance of buying, add `--sdlt-method drawn` to `OPTIONS`. Use the same method in all three runs below. Never publish both methods for one dataset.

`--confirm-public` is needed even for a rehearsal. It doesn't make the results fit to publish.

## 4. Run both routes and the land pattern test

Route (a) uses the dataset's land values. Route (b) is the lower national level of land. The third run keeps England's total and divides it among local authorities on MHCLG's pattern. Give each its own folder, outside this repository so nobody commits it by mistake.

```sh
uk-land-value-tax-build publish "${OPTIONS[@]}" "${DEFERRAL[@]}" --output-dir ../lvt-run/route-a
uk-land-value-tax-build publish "${OPTIONS[@]}" "${DEFERRAL[@]}" --output-dir ../lvt-run/route-b --home-land-factor 0.933
uk-land-value-tax-build publish "${OPTIONS[@]}" "${PATTERN[@]}" --output-dir ../lvt-run/mhclg
```

| File | What it is | Who may see it |
|---|---|---|
| `results.csv` | Both swaps, after the disclosure checks | The team only, until a release is approved. Never release the one in `mhclg`: the [README](../README.md#mhclgs-land-pattern) says why |
| `results.meta.json` | Tax rates, versions, build id and hashes | The same |
| `transitions.csv` | The first year of deferral | The same |
| `.internal/constituency/*.support.json` | Stamp duty totals and household counts, with no disclosure checks | **Private. Never share or publish it.** |

Everything else in `.internal/` is private too, above all the dataset. Git ignores that folder.

Each run prints many `UserWarning` lines and no progress. On 25,000 made-up households a run took about 10 minutes on a busy computer. The real file is larger, so allow much longer.

**Memory.** `publish` runs every household at once. In an early test, about a fifth of the real file went past 10 GB, so the whole file may need more than 50 GB. That is an estimate: nobody has run the whole file at once. An internal run got around this by splitting the file into 15 parts, which took nearly seven hours for one route. `publish` can't split the file itself. If you write a split version, join the parts before anything that needs every household: the tax rate, the income and wealth tenths, and the disclosure checks.

## 5. Look before you believe

- In every `results.meta.json`, check the build id, versions and land commit. `illustrative` must be false, and `home_land_factor` in route (b), and `land_pattern` and `land_file_sha256` in the third run, should be the only settings that you changed. The rates, hashes and land shares also differ.
- `supplied_home_land_share` is the share of the land that comes from the dataset's own home values. If it is near zero, stop.
- Compare the tax rates. Route (b) has less land, so its rates must be higher.
- The third run's rates must equal route (a)'s, apart from rounding. Its private file has `land_over_limit_share`. The larger that is, the further the run is from MHCLG's pattern. Expect about 0.04, from Microcosm's public table of homes.
- `regions_not_covered`, under `transitions`, should list Scotland only (`S92000003`). The report says that Scottish homes can't defer, and step 6 stops if any other region is listed, or none is. That list only has regions where no owner has a land value. So also look at `owner_occupiers_without_home_land` in the private file. If it is large outside Scotland, change that sentence in the report.
- Great Britain's average change should be withheld. It is zero by design.
- See how many constituencies are withheld in `results.csv`. If most are, the table isn't ready to use.
- With annualised stamp duty, compare the two totals under `main_home_sdlt_totals_gbp` in the private file. The run stops if one is more than twice the other. A smaller gap still moves the second swap's rate. Don't use `--allow-sdlt-gap` to get past this without asking why.

## 6. Fill the report

The filler isn't on this branch. It comes from [#46](https://github.com/PolicyEngine/uk-land-value-tax/pull/46), and [#48](https://github.com/PolicyEngine/uk-land-value-tax/pull/48) adds the comparisons with public totals. The branch `lvt/report-mhclg-pattern`, on top of #48, adds `--mhclg`, so it has all of them. Check it out in a second folder, because it doesn't have this page, and run the commands below there with the same environment active:

```sh
git fetch origin lvt/report-mhclg-pattern
git worktree add ../lvt-report origin/lvt/report-mhclg-pattern
cd ../lvt-report
```

Set `RUN` to the full path of `lvt-run`. `LAND` is the folder from step 3.

```sh
python report/from_release.py "$RUN/route-a" .internal/report-results.json \
  --route-b "$RUN/route-b" --mhclg "$RUN/mhclg" --land "$LAND/la_land_shares.json" \
  --land-provenance "$LAND/stock_cells.provenance.json" \
  --comparisons report/comparison_sources.json
```

It writes one private file, `.internal/report-results.json`, and lists the figures still missing. It stops if the runs don't match.

Then check the report:

```sh
python report/make_macros.py .internal/report-results.json
bash report/compile.sh
bash scripts/check_report.sh --pdf report/build/main.pdf
```

**`make_macros.py` will refuse the file for now**, because some figures come from other work. That is expected. Stop there, and don't mark the file as illustrative to get past it. The other two commands are for when every figure is in.

**Don't commit after `make_macros.py` accepts a real file.** It writes the figures into `report/results/macros.tex`, which git tracks. Until the release is approved, undo that with `git restore report/results/macros.tex`.

## 7. What stops a public release

- The dataset needs a new full build with microcosm#2225, and the runs must be done again on it.
- The final check refuses second-swap shares from `drawn` stamp duty.
- The terms of the survey data must be confirmed to allow the release.
- María must confirm the national land level. The [ruling of 21 December](https://github.com/PolicyEngine/microcosm/issues/2123#issuecomment-7916979674) set it "for now", and the land base depends on it.
- Every figure in the table below must be filled.
- The report quotes some figures from one Microcosm build. A new build means reading them again.
- Someone must approve the exact files in `report/release.json`. No such file exists, so the final check (`check_report.sh --final`) always fails today.

## What this run fills

| Part of the report | Filled? | From |
|---|---|---|
| Tax rates and household tables, route (a) | Yes | `route-a` |
| Seats: largest changes, published and withheld | Yes | `route-a` |
| Seats where most households gain, among those with a published share, and how many are withheld | Yes | `route-a`, `route-b` |
| First year of deferral, tables | Yes | `route-a`, `transitions.csv` |
| Rates and national table, route (b) | Yes, unless withheld | `route-b` |
| The constituency map | No | #34, or #41 for bands |
| Land under homes and number of homes | Yes | Microcosm's public land files |
| Land compared with public UK totals | Yes, with #48 | `comparison_sources.json` |
| Revenue replaced and the land base in pounds | No | #50 and #52 add them on the published run, with `--national-totals`. That option refuses `drawn` stamp duty, so a rehearsal can't fill them |
| Households deferring, and tax paid and deferred in total | No | Need disclosure checks first |
| Land held by households as a share of the sector's total | No | Other work |
| Results on MHCLG's land pattern | Yes | `mhclg` |
| The alternative tax rate | No | A separate run |
| Rental value, rebuilding cost and capitalisation sensitivities | No | Separate runs |

## What preflight can't see

It doesn't run the model. `publish` can still stop if a household's change doesn't add up, if annualised and drawn stamp duty are too far apart, if a buyer's stamp duty doesn't split into main and second homes, or if a table fails the disclosure checks. Preflight also can't tell whether the computer has enough memory (see step 4).
