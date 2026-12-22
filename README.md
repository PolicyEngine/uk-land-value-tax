# UK Land Value Tax Analysis

An interactive dashboard modelling the impact of replacing council tax with a land value tax (LVT) in the UK, built with [PolicyEngine UK](https://github.com/PolicyEngine/policyengine-uk).

## Overview

The dashboard estimates UK land values for 2026-27 and simulates what would happen if council tax were abolished and replaced with a flat-rate land value tax. It covers:

- **Council tax to LVT** — a tool-first view of how replacing council tax shifts the tax burden, with scenarios near the budget-neutral rate
- **Land baseline** — enough context to interpret the reform, including upstream ONS target comparisons and average land values across groups
- **Methodology** — a short explanation of what the static microsimulation does and does not capture

All estimates are produced by [PolicyEngine UK](https://github.com/PolicyEngine/policyengine-uk) using the [Enhanced FRS 2023-24](https://github.com/PolicyEngine/policyengine-uk-data) microdata, uprated to 2026-27 with OBR per capita nominal GDP growth projections.

The comparison figures in this repo should come from two sources only: upstream land targets from `policyengine-uk-data`, and generated model outputs from the microsimulation script in this repo.

## Data sources

| Source | Description |
|--------|-------------|
| [ONS National Balance Sheet 2025](https://www.ons.gov.uk/economy/nationalaccounts/uksectoraccounts/bulletins/nationalbalancesheet/2025) | Official UK land value estimates (AN.211) by sector |
| [OBR Economic and Fiscal Outlook](https://obr.uk/efo/economic-and-fiscal-outlook-march-2025/) | Per capita nominal GDP growth projections used for uprating |
| [Wealth and Assets Survey](https://www.ons.gov.uk/peoplepopulationandcommunity/personalandhouseholdfinances/debt/methodologies/wealthandassetssurveyqmi) | Household-level wealth data used for imputation |
| [PolicyEngine UK Data](https://github.com/PolicyEngine/policyengine-uk-data) | Enhanced FRS 2023-24 microdata |

## Project structure

```
├── dashboard/          # Next.js + Tailwind dashboard
│   ├── app/           # App Router entrypoints and global styles
│   ├── public/data/   # Generated JSON consumed by the dashboard
│   ├── src/components/
│   └── package.json
├── src/uk_land_value_tax/
│   ├── analysis.py     # Pure, testable data-processing logic
│   ├── pipeline.py     # PolicyEngine orchestration and JSON generation
│   ├── release.py      # Pinned release manifest and its verification
│   ├── swap.py         # Revenue-neutral rate and closed-form household change
│   ├── simulate.py     # Baseline and reform runs (not yet run on real data)
│   ├── sdlt.py         # Residential household and corporate stamp duty
│   ├── constituency.py # Internal constituency, region and national checks
│   ├── publish.py      # Joint release, public CSV and metadata
│   ├── release_checks.py  # Resolve shared disclosure findings
│   ├── protection.py   # Feasible household counts for withheld shares
│   ├── linear_audit.py # Check the joint span of public sums
│   ├── constituency_pipeline.py  # verify -> simulate -> tables -> .internal/
│   └── cli.py          # CLI entrypoint
├── tests/
│   └── test_analysis.py
├── simulation/
│   └── land_value_tax_simulation.py  # Thin wrapper around the package CLI
├── data/
│   └── lvt_results.json  # Simulation output
└── pyproject.toml
```

## Running locally

### Dashboard

```bash
cd dashboard
npm install
npm run dev
```

### Simulation

The data pipeline now lives in a regular Python package with unit tests. The full simulation still requires access to the Enhanced FRS dataset through `policyengine-uk`, currently requires Python 3.13+ because of the `policyengine-uk` dependency, and expects access to a `policyengine-uk-data` checkout or installed package to load the upstream land targets.

```bash
uv sync --extra simulation --extra dev
uv run pytest
POLICYENGINE_UK_DATA_ROOT=/path/to/policyengine-uk-data \
  uv run uk-land-value-tax-build --sync-dashboard
```

If you prefer the legacy entrypoint, this wrapper still works:

```bash
POLICYENGINE_UK_DATA_ROOT=/path/to/policyengine-uk-data \
  python simulation/land_value_tax_simulation.py --sync-dashboard
```

The Python pipeline writes `data/lvt_results.json`, and `--sync-dashboard` also updates `dashboard/public/data/lvt_results.json`.

### Constituency results (in development)

Both commands use a pinned Microcosm UK local-area release. Tests use a synthetic engine and illustrative households. This pipeline has yet to run on real data.

Publication needs `policyengine` 6.6.0 or later for checks on earlier releases and `policyengine-uk` 2.175.0 or later for the programme registry that lists the terms removed on abolition. Both are in the `simulation` extra, and `policyengine` is in `dev` so CI runs the publication tests.

Run both scenarios together with an explicit output directory.

```bash
uv run uk-land-value-tax-build publish \
  --manifest path/to/release_manifest.json \
  --data-dir path/to/release_files \
  --output-dir dashboard/public/data/constituency \
  --audit-dir /private/path/outside/git \
  --year 2026 --northern-ireland exclude
```

The command refuses real results unless you add `--confirm-public`. A synthetic manifest must specify `"illustrative": true`. The command verifies each file hash and both installed engine versions against the manifest. For an earlier release on the same records, pass `--prior-public path/to/results.csv`. Withheld rows in that file carry no published value. Previously public cells stay public or the release stops.

The command stages `results.csv` and `results.meta.json`, runs the shared `validate_public` check on the CSV and records its SHA-256 in the metadata. The metadata also includes the scenario rates and components, provenance, disclosure settings including `min_n_eff`, Northern Ireland setting, company land share and illustrative flag. The command backs up existing outputs before replacing the files in sequence. On failure it restores the previous set and reports the backup location if restoration fails. Readers should verify `results_sha256` before displaying the table because they may have read the two files at different points in the update.

An optional `--audit-dir` receives the layer's private audit and numbers withheld by level and reform. It must be separate from public output and outside any Git repository. Keep these files private.

To check one scenario internally, run `uv run uk-land-value-tax-build constituencies --manifest path/to/release_manifest.json --data-dir path/to/release_files --scenario A`. This writes an internal table under `.internal/constituency/` with constituency, region and national summaries. The directory must sit under a `.internal/` folder beside a `.gitignore` listing it. Neither command publishes these internal tables.

#### What the swaps cover

- The default `--land-variable land_value` includes land owned directly by households and company land allocated through shareholdings. `--land-variable household_land_value` covers only direct holdings, including land in residential and non-residential property and separately owned land. Both bases exclude government and NPISH land (non-profit institutions serving households). `direct_land_value` always holds direct land for calculations such as deferral. The weighted company share divides the weighted difference between the selected and direct bases by the weighted selected base.
- Scenario A (`council_tax_swap`) replaces what the engine removes under `gov.contrib.abolish_council_tax`. The pipeline adds every dropped tax and subtracts every dropped benefit in the engine's programme registry. The full reduction counts even when it exceeds a household's bill. In that case the household's contribution to the replacement target is negative.
- Scenario B (`council_tax_sdlt_swap`) also replaces residential stamp duty land tax (SDLT). It zeroes every residential purchase, additional-home and lease bracket and residential corporate revenue for the analysis year. The pipeline checks that residential charges disappear for every household and that non-residential charges remain unchanged. Welsh land transaction tax and Scottish land and buildings transaction tax stay in place.
- Both swaps keep each household's one-off Household Energy Payment at its baseline value because eligibility depends on 2026–27 council tax records.
- The annual buyer draw in `expected_sdlt` stands in for each owner's yearly chance of buying multiplied by the tax on their home. Microcosm will supply that measure. The `sdlt_annualised` function checks the draw against the household liability and takes its liable residential part. Scenario B adds the household's share of residential corporate SDLT once.
- The default `--northern-ireland exclude` removes Northern Ireland from the land base, replaced revenue and all results after UK-wide ranking. The national label is Great Britain (`K03000001`), including the tenth codes `K03000001|1` through `K03000001|10`. The pipeline does not model replacement of domestic rates.

The pipeline checks that modelled LVT raises the replaced revenue to a relative tolerance of `1e-6` for engine rounding. A zero target requires zero receipts. The simulation compares every tax and benefit in household net income between the two runs, and stops if any that the swap doesn't replace changes for any household. It adds each household's change from the replaced taxes and the land value tax in double precision, because the engine stores totals as 32-bit floats, whose steps reach £1 at £8.4 million. That change must explain the engine's own change in net income, within `CLOSED_FORM_TOLERANCE_GBP` or five of those steps, whichever is larger. Both simulation and publication stop if any household's modelled net income change differs from the closed form by more than the absolute tolerance in `CLOSED_FORM_TOLERANCE_GBP`. Publication also checks each household's `.other` part using the engine's own LVT and requires the layer's change threshold to cover that tolerance. Every published `.other` average is therefore zero.

#### Groups and release checks

The baseline ranks all UK households once by `equiv_household_net_income` and by gross `total_wealth`, before exclusions. Each tied value goes to the tenth containing the midpoint of its combined household weight. A midpoint on a boundary or within a relative tolerance of `1e-12` goes to the higher tenth. The calculation normalises weights and sorts ties so that changing the weight units or record order preserves the groups. Tenths 1–3 form the lower group, 4–7 the middle and 8–10 the upper.

The constituency tables show income groups only. The synthetic review of both breakdowns found a withheld constituency wealth group recoverable by subtraction. Regional tables retain income and wealth groups. National tables show both tenths and groups for each measure. The pipeline checks model regions against the assigned area's region and translates Microcosm's pseudo codes to ONS region codes.

The [shared disclosure layer](https://github.com/PolicyEngine/policyengine.py/blob/main/docs/disclosure.md) computes changes, shares, intervals and rounding. The release nests seats in regions and regions in Great Britain. Each local group nests in its own area and the matching group above it. National tenths nest in national groups. Each scenario is a package of the taxes removed, negative LVT and any other net income change. A second package expresses B as A plus residential SDLT and the differences in LVT and other effects.

The only reviewed overlaps are income against wealth at the specified levels, geography against broader groups and tenths, and local groups against national tenths. These are margins on the same labelled households with the same weights. The layer checks contained and intersecting areas. An unexpected overlap blocks publication.

The two council tax components are identical. Both LVT components and their difference use the same base with public rates. When the layer withholds any change in either set, the pipeline withholds all linked changes in that area, starting with primary suppressions. A withheld constituency group change or share takes down the whole breakdown for that outcome family. The pipeline also applies grouped suggestions as a whole breakdown. If no suggestion is available, it withholds the parent or, when the parent is already hidden, an eligible child.

Before publication, a joint linear check gives the reader every household's weight and group memberships and treats the published sums as exact. It tests the package equations, linked parts, overlapping groups and the identity that gaining, losing and unchanged shares sum to one. It treats each `.other` average as zero and uses the fact that each swap raises the revenue it replaces across Great Britain. The check combines households with identical memberships and eliminates the public rows local to each seat before combining the remaining regional and national constraints. It makes no allowance for rounding.

The pipeline also checks whether a share with an interval fixed at zero or one determines a withheld share in a contained area. The shared layer can require withholding a known zero such as an `.other` average to satisfy its containment rules. The joint audit and count-range check skip choices fixed by known identities or zeros. If another level has a single area with exactly the same record weights as the national area, its package average is fixed by the same national identity. No check can withdraw a row published earlier.

For a share withheld because too few households contribute on one side, we require two allocations consistent with the rounded shares and intervals in this and earlier publications. By default the counts on that side must differ by at least ten distinct survey households, or the full group size if smaller. Copies count once per side. The check tries margin arithmetic, constructed allocations and then a single-threaded solver. It limits each allocation search to 10,000 record attempts per direction and each solver call to 5,000 records and 128 nodes. Each check allows up to 2,048 calls, divided across swaps and years. An unproven range remains a finding. Exceeding the 1,200-second time limit stops publication.

For each count finding, the pipeline tries the rows used in the bound or the group's own rows first, then connected published margins in the order the check supplies. It tests up to eight eligible choices on that share alone, including all rows withheld together and any derived no-change shares. Each trial is a separate check with the same limits. It takes the first choice that clears the finding. If none clears it, the pipeline withholds the first eligible choice and records a fallback in that round's counts.

The pipeline repeats the checks, reusing results for unchanged sets of shares and constraints. Publication stops if findings remain and no new row can be withheld, if the same finding remains after four rounds, or if any finding remains after 32 rounds. A count finding is the same when its cell, side and step match. For a joint equation the published rows on the other side must also match.

For average changes, the layer's 10% rule concerns one household's contribution, including when another household subtracts its own contribution. Readers may still estimate withheld table figures closely.

To check the CSV format separately, run `python -m policyengine.disclosure validate path/to/results.csv`.

## Deployment

The dashboard is deployed on [Vercel](https://vercel.com) and updates automatically on pushes to `main`. The Vercel project is configured with:

- **Root directory**: `dashboard`
- **Framework**: Next.js
- **Build command**: `npm run build`

## Development notes

- The dashboard repo should not use notebooks for production data processing.
- Keep transformation logic in `src/uk_land_value_tax/analysis.py` so it can be tested without the full microsimulation environment.
- Treat `data/lvt_results.json` as a generated artifact from the Python package, not as hand-edited analysis output.
- Pull land targets from `policyengine-uk-data` at build time rather than duplicating ONS constants in this repo.
- Keep the public UI focused on plausible council-tax-replacement scenarios rather than very high annual LVT rates that the static model cannot interpret well.
