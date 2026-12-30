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

The command checks each file's hash and both installed engine versions against the manifest before it runs anything. Install the `policyengine` and `policyengine-uk` versions the manifest pins. The manifest needs `policyengine-uk` 3.12.3 or later. Releases before 3.11.0 ignore the land value a dataset supplies for each main home, without a warning. 3.12.0 added the annualised stamp duty scenario B uses. 3.12.3 keeps the Household Energy Payment for Welsh households in council tax bands E to I that receive Council Tax Reduction, which earlier releases stopped when council tax was abolished.

policyengine-uk loads the file itself, so the file sets the data year and says whether savings interest includes ISA interest. If the manifest gives a `dataset_year` that differs from the file's, the run stops. It also stops if the file doesn't say how savings interest treats ISA interest, or has land values for main homes without the column that marks which were supplied. policyengine-uk would accept both without a warning. The table records the file's year as `data_year`.

The table goes to `.internal/constituency/` and has constituency, region and national summaries. The directory must sit under a `.internal/` folder beside a `.gitignore` listing it. Keep these tables private.

#### What the swaps cover

- The default `--land-variable land_value` includes land owned directly by households and company land allocated through shareholdings. `--land-variable household_land_value` covers only direct holdings, including land in residential and non-residential property and separately owned land. Both bases exclude government and NPISH land (non-profit institutions serving households). `direct_land_value` always holds direct land for calculations such as deferral. The table records `supplied_home_land_share`, the share of the land base that is main-home land from the dataset; the remaining property land uses policyengine-uk's regional shares. `--home-land-factor` scales both of those, and leaves separately owned land and company land alone. A factor of 0.933 approximates route (b) of the national land level (decision D5 in issue 20). It isn't exact, because Microcosm limits a home's land to 0.9 of its value before it writes the file. Route (b) would scale the land first and then apply that limit, so scaling the file's values takes too much off homes at the limit. Microcosm's figures for the limit imply about 0.944 for owners' land overall and 0.969 for council tax band H. The weighted company share divides the weighted difference between the selected and direct bases by the weighted selected base.
- Scenario A (`council_tax_swap`) replaces council tax and council tax reduction. The revenue replaced is what the model removes: every bill, including the high value council tax surcharge from 2028, less every reduction. A household whose reduction exceeds its bill counts as a negative amount. Scenario B (`council_tax_sdlt_swap`) also replaces residential stamp duty land tax (SDLT). It zeroes every residential purchase, additional-home and lease bracket and residential corporate revenue for the analysis year. The pipeline checks that residential charges disappear for every household and that non-residential charges remain unchanged. Welsh land transaction tax and Scottish land and buildings transaction tax stay in place.
- Scenario B charges each owner an annualised stamp duty on their main home: the tax on buying it, times their yearly chance of buying it (`main_residence_purchase_probability`), allowing for the share of purchases made by first-time buyers (`main_residence_first_purchase_share`). For example, a £400,000 home in England with a 12.5% chance and a 25% share is charged £1,093.75 a year in 2026. Second homes, leases and the household's share of companies' residential SDLT stay on the engine's basis, because the dataset has no yearly chance for them.
  - policyengine-uk calculates the annualised charge but leaves it out of net income, which has the full charge on the households the dataset draws as this year's buyers. So the pipeline takes the drawn main-home charge out of baseline net income and takes the annualised charge off instead. The rate, each household's change and the relative change all use that basis. Income after the reform has neither charge.
  - Income tenths rank households on equivalised net income before the drawn main-home charge, in both scenarios. Otherwise someone who buys an expensive home this year could rank near the bottom because of a one-off charge. So a household is in the same tenth in A and B. A run of scenario A alone, or with `--sdlt-method drawn`, ranks on the engine's own net income, so its tenths can differ. Every run saves the drawn main-home charge as `main_home_sdlt_in_income`, including a run of scenario A alone. It is zero where `baseline_net_income` has the annualised charge instead.
  - The run stops if the dataset lacks either input, if fewer than half of the owners in the area stamp duty covers have a chance above zero, or if no owner lives there. A first-time buyer share of zero is allowed.
  - Only owners are charged, whatever chance the dataset gives a tenant. The run stops if a household drawn as a main-home buyer isn't an owner. With either method, and for scenario A alone, it also stops if the price of a main home bought this year differs from its value, or if the charges on main and second homes don't add up to the engine's. The engine's residential total can't then be split into main and second homes.
  - The annualised total isn't calibrated. Microcosm fits its stamp duty target to the drawn buyers, not to the yearly chances. The total is part of the revenue scenario B replaces, so an error in it moves the rate. On rough public totals, half the drawn total would lower the rate by about 4%, and twice would raise it by about 8%. Check the ratio on real data before publishing. The run compares the two weighted main-home totals and stops if the annualised one is less than half or more than twice the drawn one. `--allow-sdlt-gap` lets it go on. If no buyer pays stamp duty, it warns instead. The internal table holds both totals as `main_home_sdlt_totals_gbp`. Never publish them: the drawn total can rest on few buyers.
  - The two inputs are estimates, with limits set out in [Microcosm's note](https://github.com/PolicyEngine/microcosm/blob/main/docs/uk-purchase-probability-1521.md):
    - HMRC's tables don't show first-time buyers of homes worth £250,000 or less. Those homes take the share fitted to homes from £250,000 to £625,000.
    - Owners with the same region, price band and age band have the same chance, wherever they live in the region.
    - The purchases are from 2024-25, when some buyers moved early to beat the higher charges from April 2025.
    - HMRC counts all individuals' purchases together, so the split between main and additional homes is an estimate.
  - `--sdlt-method drawn` keeps the full charge on this year's drawn buyers. The method is in the table as `sdlt_method` and in the file name. Scenario A doesn't use it.
- Northern Ireland's treatment remains open. The default `--northern-ireland exclude` removes its households from both the land base and replaced revenue and omits its areas from the tables, so the national row is Great Britain (`K03000001`). `replace_domestic_rates` raises a “not built yet” error.

The pipeline checks model regions against the assigned area's region and translates Microcosm's pseudo codes to ONS region codes. It also checks that modelled LVT raises the replaced revenue to a relative tolerance of `1e-6` for engine rounding. A zero target requires zero receipts. The internal table records the measured gap.

#### How each household's change is added up

A household's change is the sum of the taxes and benefits the swap moves, added in 64-bit floats. Everything else in household net income (every other tax and benefit, market income and pension contributions) must be identical in both runs for every household. Under annualised stamp duty, the drawn main-home charge in that sum is then replaced by the annualised one, after the first two checks and before the third. The run stops and writes nothing if one of these checks fails for any household:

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
