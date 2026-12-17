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
│   ├── constituency.py # Internal constituency, region and UK checks
│   ├── publish.py      # Joint release, public CSV and metadata
│   ├── transition.py   # Parameterised deferral, phase-in and alternative rates
│   ├── transition_publish.py  # Transition reforms for the joint release
│   ├── release_checks.py  # Resolve shared disclosure findings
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

**Dependencies.** Publication needs `policyengine` 6.6.0 or later for the shared disclosure checks on prior areas, and the release manifest needs `policyengine-uk` 2.147.0 or later for separate household and company stamp duty. Both are in the `simulation` extra, and `policyengine` is in `dev` so CI runs the publication tests. `policyengine` requires `microdf-python` below 1.4, which this project supports.

Once the dependencies are compatible, run both scenarios together with an explicit output directory.

```bash
uv run uk-land-value-tax-build publish \
  --manifest path/to/release_manifest.json \
  --data-dir path/to/release_files \
  --output-dir dashboard/public/data/constituency \
  --audit-dir /private/path/outside/git \
  --year 2026 --northern-ireland exclude
```

The command refuses real results unless you add `--confirm-public`. A synthetic manifest must specify `"illustrative": true`. The command verifies each file hash and both installed engine versions against the manifest. For an earlier release on the same records, pass `--prior-public path/to/results.csv`. Withheld rows in that file carry no published value. Previously public cells stay public or the release stops.

By default the public directory receives `results.csv` and `results.meta.json`. The command stages each CSV, runs the shared `validate_public` check and records its SHA-256 in the metadata alongside the scenario rates, provenance, disclosure settings, Northern Ireland setting, company land share and illustrative flag. An optional `--audit-dir` receives the layer's private audit and numbers withheld by level and reform. It must be separate from public output and outside any Git repository. Keep these files private.

To check one scenario internally, run `uv run uk-land-value-tax-build constituencies --manifest path/to/release_manifest.json --data-dir path/to/release_files --scenario A`. This writes an internal table under `.internal/constituency/` with constituency, region and UK summaries. The directory must sit under a `.internal/` folder beside a `.gitignore` listing it. Neither command publishes these internal tables.

#### Optional transition designs

Add `--transition-params params/transition` to `publish` to compare the [illustrative designs](params/transition/README.md). Each JSON file applies to both swaps unless it specifies a scenario. Python callers can pass the result of `load_transition_params(directory)` from `uk_land_value_tax.transition_publish` to `publish(transition_params=...)`.

The same release checks the static swaps and designs together. The map reads the unchanged static `results.csv`. The optional `transitions.csv` uses the same columns. Its rows cover first-year deferral, phase-in years 1 to N and each alternative rate factor. Year 0 stays internal as the baseline. The designs cover regions, the national total and national income and wealth groups and tenths. Constituencies and breakdowns within regions cover the static swaps only.

`results.meta.json` adds `transitions_sha256` and a `transitions` list. Each entry gives the `design`, its `scenario`, the public `reforms` and the parameter file's `params_sha256`. The hash is null for Python parameters created directly in memory. Omitting designs leaves both original files unchanged for the same inputs and build timestamp.

The deferred amount is a component of the deferral result alongside the static swap. Only directly held land can qualify. The component shows the average across all households and the share deferring above the disclosure layer's change tolerance. Each design's `.land_value_tax` is a negative change in household income, matching the static component. It appears only as national `total_change` and excludes deferred amounts and any original taxes still collected during phase-in. The CSV carries no separate ratio or eligibility count.

Rate factors and phase-in shares can reveal a withheld component by subtraction and scaling. At each level with designs, the release links a scenario's change, its static components, the design changes, the deferred amount and any land value tax totals in each area. If one change is withheld, the others are withheld together. Shares stay separate. If these checks would change the map's static results, publication stops before replacing any public file.

#### What the swaps cover

- The default `--land-variable land_value` includes land owned directly by households and company land allocated through shareholdings. `--land-variable household_land_value` covers only direct holdings, including land in residential and non-residential property and separately owned land. Both bases exclude government and NPISH land (non-profit institutions serving households). `direct_land_value` always holds direct land for calculations such as deferral. The weighted company share divides the weighted difference between the selected and direct bases by the weighted selected base.
- Scenario A (`council_tax_swap`) replaces council tax net of reduction, including the high value council tax surcharge from 2028. Scenario B (`council_tax_sdlt_swap`) also replaces residential stamp duty land tax (SDLT). It zeroes every residential purchase, additional-home and lease bracket and residential corporate revenue for the analysis year. The pipeline checks that residential charges disappear for every household and that non-residential charges remain unchanged. Welsh land transaction tax and Scottish land and buildings transaction tax stay in place.
- The annual buyer draw in `expected_sdlt` stands in for each owner's yearly chance of buying multiplied by the tax on their home. Microcosm will supply that measure. The `sdlt_annualised` function checks the draw against the household liability and takes its liable residential part. Scenario B adds the household's share of residential corporate SDLT once.
- Northern Ireland's treatment remains open. The default `--northern-ireland exclude` removes its households from both the land base and replaced revenue and omits its areas from the tables. `replace_domestic_rates` raises a “not built yet” error.

The pipeline checks that modelled LVT raises the replaced revenue to a relative tolerance of `1e-6` for engine rounding. A zero target requires zero receipts. The internal table records the measured gap and the difference between the modelled and closed-form household changes.

#### Groups and release checks

The baseline ranks all UK households once by `equiv_household_net_income` and by gross `total_wealth`, before exclusions. Each tied value goes to the tenth containing the midpoint of its combined household weight. An exact boundary goes to the higher tenth. Tenths 1–3 form the lower group, 4–7 the middle and 8–10 the upper. The constituency tables show income groups only. The synthetic review of both breakdowns found a withheld constituency wealth group recoverable by subtraction. Regional tables retain income and wealth groups. National tables show both tenths and groups for each measure. The pipeline checks model regions against the assigned area's region and translates Microcosm's pseudo codes to ONS region codes.

The [shared disclosure layer](https://github.com/PolicyEngine/policyengine.py/blob/main/docs/disclosure.md) computes changes, shares, intervals and rounding. The release nests seats in regions and regions in the UK. Each local group nests in its own area and the matching group above it. UK tenths nest in UK groups. Each scenario is a package of the taxes removed, negative LVT and any other net income change. A second package expresses B as A plus residential SDLT and the differences in LVT and other effects.

The only reviewed overlaps are income against wealth at the specified levels, geography against broader groups and tenths, and local groups against national tenths. These are margins on the same labelled households with the same weights. The layer checks contained and intersecting areas. A synthetic test also checks whether linear combinations of the visible margins and totals can reconstruct a withheld value, even with denominators known. This test covers the fixture and cannot guarantee safety for every joint distribution. An unexpected overlap blocks publication.

The pipeline applies the layer's suggestions in a fixed order and checks again. For grouped changes in packages and outcomes where income and wealth cross, it applies a suggestion to the whole breakdown for that area and outcome. Otherwise the remaining groups and the total can give the suggested cell back. Constituency shares have one grouping and no additive package, so they use the individual suggestion. Where no suggestion is available the pipeline withholds the parent. If the parent is already withheld and the children reveal it by addition, it withholds an eligible child. The release stops on an unresolved finding after 32 rounds. To check the CSV separately, run `python -m policyengine.disclosure validate path/to/results.csv`.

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
