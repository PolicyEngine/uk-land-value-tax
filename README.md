# UK Land Value Tax Analysis

An interactive dashboard modelling the impact of replacing council tax with a land value tax (LVT) in the UK, built with [PolicyEngine UK](https://github.com/PolicyEngine/policyengine-uk).

## Overview

The dashboard estimates UK land values for 2026-27 and simulates what would happen if council tax were abolished and replaced with a flat-rate land value tax. It covers:

- **Council tax to LVT** — a tool-first view of how replacing council tax shifts the tax burden, with scenarios near the budget-neutral rate
- **Constituencies** — a map and sortable table with illustrative results for Great Britain and all 650 Westminster boundaries in force from July 2024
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

Dashboard tests use `bun test`:

```bash
cd dashboard
bun run test
```

### Constituency map

The **Constituencies** tab reads the static scenarios in `dashboard/public/data/constituency/results.csv` and their metadata in `results.meta.json`. Transition designs belong in a separate `transitions.csv`. Links retain the selected scenario, measure, view and constituency, for example `?tab=constituencies&scenario=council_tax_swap&measure=share_losing&view=table&constituency=E14001063`. The tab links to both files, saved exactly as published. While the data is invented, the saved names end in `-INVENTED-DATA`.

The [July 2024 boundaries](dashboard/public/data/geo/README.md) supply constituency names. A [region lookup](dashboard/src/lib/constituency/README.md) links each seat to its region. Results cover 632 constituencies, 11 regions and Great Britain (`K03000001`). Constituencies have overall results only. Regions and Great Britain also have income and wealth groups, so selecting a constituency shows its region's groups. The reader also accepts Great Britain's tenure and age results, which the page doesn't show yet. Income and wealth tenths use UK-wide ranks. The 18 Northern Ireland seats appear as “Not modelled” because the scenarios exclude domestic rates.

The committed examples are synthetic. The metadata sets `"illustrative": true` to show the invented-data banner in both views and the label inside the map. The browser checks the SHA-256 digest of the original CSV bytes against `results_sha256` before decoding them. It reads version 3 of the format and validates the whole release before displaying figures, including share triplets and that every level is complete. If a file fails, the page gives a short reason and the browser console has the detail. Areas match by code, and a different name only gives a console warning. The reader ignores metadata fields it doesn't know. The map and table use the published intervals and withholding decisions.

Great Britain's average change is always withheld in the file, because gains and losses cancel out. Every scenario's metadata must have `"revenue_neutral": true`, and the page says that the average is zero. A scenario can also have `sdlt_method`, either `annualised` or `drawn` (`null` for the council tax swap), which the page explains.

Regenerate the illustrative files with the following command.

```bash
cd dashboard
bun scripts/make_illustrative_constituency_fixture.js
```

To preview land values from Microcosm locally, without publishing anything:

```bash
cd dashboard
bun scripts/local_land_preview.js \
  /path/to/microcosm/packages/microcosm-build/src/microcosm/build/uk/constituency_land_totals.json \
  --households households.json
```

Microcosm’s file holds total land value under homes per constituency in England and Wales. Supply positive household counts in `households.json` as `{"households": {"<constituency code>": <households>, ...}}`. A missing count leaves that constituency’s mean blank. If you use a copy of the land file, pass `--microcosm-commit <sha>`.

The script writes `dashboard/.local-preview/local_land_preview.json`, which git ignores. It contains `microcosm_commit` and `rows` with just `code`, `name` and `mean_land_value_gbp`. Open it with the development-only file picker on the Constituencies tab under `bun run dev`. Never commit the preview or copy it into `public/`.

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
