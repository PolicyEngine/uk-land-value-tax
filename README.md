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
│   ├── simulate.py     # Baseline and reform runs
│   ├── sdlt.py         # Residential household and corporate stamp duty
│   ├── constituency.py # Internal constituency, region and national checks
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

The `constituencies` command runs one swap on a pinned Microcosm UK local-area release and writes an internal table. It publishes nothing. The tests use a synthetic engine and made-up households, and this repository holds no results from real data.

```bash
uv sync --extra simulation
uv run uk-land-value-tax-build constituencies \
  --manifest path/to/release_manifest.json \
  --data-dir path/to/release_files \
  --scenario A
```

The command checks each file's hash and both installed engine versions against the manifest before it runs anything. Install the `policyengine` and `policyengine-uk` versions the manifest pins. The manifest needs `policyengine-uk` 3.11.0 or later, the first release that reads the land value a dataset supplies for each main home. Earlier releases ignore it without a warning.

policyengine-uk loads the file itself, so the file sets the data year and says whether savings interest includes ISA interest. If the manifest gives a `dataset_year` that differs from the file's, the run stops. It also stops if the file doesn't say how savings interest treats ISA interest, or has land values for main homes without the column that marks which were supplied. policyengine-uk would accept both without a warning. The table records the file's year as `data_year`.

The table goes to `.internal/constituency/` and has constituency, region and national summaries. The directory must sit under a `.internal/` folder beside a `.gitignore` listing it. Keep these tables private.

#### What the swaps cover

- The default `--land-variable land_value` includes land owned directly by households and company land allocated through shareholdings. `--land-variable household_land_value` covers only direct holdings, including land in residential and non-residential property and separately owned land. Both bases exclude government and NPISH land (non-profit institutions serving households). `direct_land_value` always holds direct land for calculations such as deferral. The table records `supplied_home_land_share`, the share of the land base that is main-home land from the dataset; the remaining property land uses policyengine-uk's regional shares. `--home-land-factor` scales both of those, and leaves separately owned land and company land alone. A factor of 0.933 approximates route (b) of the national land level (decision D5 in issue 20). It isn't exact, because Microcosm limits a home's land to 0.9 of its value before it writes the file. Route (b) would scale the land first and then apply that limit, so scaling the file's values takes too much off homes at the limit. Microcosm's figures for the limit imply about 0.944 for owners' land overall and 0.969 for council tax band H. The weighted company share divides the weighted difference between the selected and direct bases by the weighted selected base.
- Scenario A (`council_tax_swap`) replaces council tax and council tax reduction. The revenue replaced is what the model removes: every bill, including the high value council tax surcharge from 2028, less every reduction. A household whose reduction exceeds its bill counts as a negative amount. Scenario B (`council_tax_sdlt_swap`) also replaces residential stamp duty land tax (SDLT). It zeroes every residential purchase, additional-home and lease bracket and residential corporate revenue for the analysis year. The pipeline checks that residential charges disappear for every household and that non-residential charges remain unchanged. Welsh land transaction tax and Scottish land and buildings transaction tax stay in place.
- The annual buyer draw in `expected_sdlt` stands in for each owner's yearly chance of buying multiplied by the tax on their home. Microcosm will supply that measure. The `sdlt_annualised` function checks the draw against the household liability and takes its liable residential part. Scenario B adds the household's share of residential corporate SDLT once.
- Northern Ireland's treatment remains open. The default `--northern-ireland exclude` removes its households from both the land base and replaced revenue and omits its areas from the tables, so the national row is Great Britain (`K03000001`). `replace_domestic_rates` raises a “not built yet” error.

The pipeline checks model regions against the assigned area's region and translates Microcosm's pseudo codes to ONS region codes. It also checks that modelled LVT raises the replaced revenue to a relative tolerance of `1e-6` for engine rounding. A zero target requires zero receipts. The internal table records the measured gap.

#### How each household's change is added up

A household's change is the sum of the taxes and benefits the swap moves, added in 64-bit floats. Everything else in household net income (every other tax and benefit, market income and pension contributions) must be identical in both runs for every household. The run stops and writes nothing if one of these checks fails for any household:

- Something outside the swap changed. The error names it.
- The added-up change differs from the change in the model's own net income by more than £1, or by more than the model's 32-bit rounding can explain if that is larger.
- The change differs from the replaced taxes less the rate times the household's land by more than £1, or by more than the 32-bit rounding of its land value tax and replaced stamp duty can explain if that is larger. The table records the largest difference.

#### Income and wealth tenths

The baseline ranks all UK households once by `equiv_household_net_income` and by gross `total_wealth`, before exclusions. Each tied value goes to the tenth containing the midpoint of its combined household weight. A boundary goes to the higher tenth. The scale of the weights makes no difference. The internal table doesn't use the tenths.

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
