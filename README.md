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
│   ├── publish.py     # Public table, through policyengine's disclosure layer
│   ├── transition.py   # Deferral, phase-in and alternative rates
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

- The default `--land-variable land_value` includes land owned directly by households and company land allocated through shareholdings. `--land-variable household_land_value` covers only direct holdings, including land in residential and non-residential property and separately owned land. Both bases exclude government and NPISH land (non-profit institutions serving households). `direct_land_value` always holds direct land. The table records `supplied_home_land_share`, the share of the land base that is main-home land from the dataset; the remaining property land uses policyengine-uk's regional shares. `--home-land-factor` scales both of those, and leaves separately owned land and company land alone. A factor of 0.933 approximates route (b) of the national land level (decision D5 in issue 20). It isn't exact, because Microcosm limits a home's land to 0.9 of its value before it writes the file. Route (b) would scale the land first and then apply that limit, so scaling the file's values takes too much off homes at the limit. Microcosm's figures for the limit imply about 0.944 for owners' land overall and 0.969 for council tax band H. The weighted company share divides the weighted difference between the selected and direct bases by the weighted selected base.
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

### The published table

The `publish` command runs both swaps and writes `results.csv` and `results.meta.json`:

```bash
uk-land-value-tax-build publish --manifest manifest.json --data-dir data/ --output-dir out/
```

It has the average and relative change, and the shares gaining, losing and seeing no change (£1 a year or less):

| Area | Overall | Income and wealth groups | Income and wealth tenths, tenure, age |
|---|---|---|---|
| Constituency | yes | no | no |
| Region | yes | yes | no |
| Great Britain | yes | yes | yes |

One rule protects it: `policyengine.disclosure` withholds a figure that rests on fewer than ten survey households, or mostly on one. Both sides of a share must clear the floor. The layer then checks whether a withheld figure can be worked out from the published ones, and more are withheld until none can. The command also checks sums. A reader who subtracts the published areas from their total gets the sum of the withheld ones, and that sum must pass the same rules as a single figure. So must sums across several withheld totals, such as the withheld constituencies in all the withheld regions. Income and wealth groups within regions add up two ways, so there it checks every sum a reader could reach by combining regions with groups. The share seeing no change is checked the same way. A withheld figure also never stands alone in a total. The floor can't be lowered here.

The layer also withholds an average when large gains and losses nearly cancel out, however many households it covers. That always applies to Great Britain's average change, which is zero because each swap is revenue neutral. The checks treat that zero as known to every reader, and the metadata records `revenue_neutral` for each scenario.

The parts of each change (council tax, stamp duty, land value tax) aren't published, because they add up to the change. Income groups within constituencies aren't either. The command counts how many of those would clear a floor of 10 and of 3, and writes the counts to `.internal/`, for the decision in issue 20.

The checks assume a reader doesn't already know survey households' weights and locations. A reader who did could sometimes narrow down a withheld share from the share for its region. The income and wealth groups are two different cuts of the same region, and the checks don't cover every sum that mixes them. The metadata gives both tax rates in full, so a reader who knows the council tax total can work out Great Britain's stamp duty total in the second swap.

A figure is also withheld when it says the same of every household and covers a whole area with few survey households. If everyone in a region loses, for example, that would give the share for each of its constituencies.

A reader can also combine the two swaps' averages. Subtracting them leaves the stamp duty relief less the difference in land value tax. Weighting them by the published tax rates cancels the land value tax, which leaves council tax less a share of stamp duty. Both can rest mostly on a few buyers, so both must pass the same rules, and the second swap's average is withheld where one fails. The first swap's figures don't change. This covers averages only: the difference between the two swaps' shares isn't checked. A reader who also knew an area's average council tax in this data could still work out its average stamp duty.

Real data needs `--confirm-public`.

#### Deferral

Add `--transition-params params/transition` to also write `transitions.csv`: the first year of a design that lets some households defer part of their land value tax. Without the option, both other files stay the same. The [parameters](params/transition/README.md) are illustrative.

Owner-occupiers may defer the part of the tax on their main home above 10% of household net income. That is policyengine-uk's own net income before the swap, which has stamp duty taken off for households the dataset draws as this year's buyers. So they can defer more, by up to 10% of that charge. The file covers the council tax swap only, at every level above except constituencies. It has the average cash saving in year one, in pounds (above zero means paying less than before the swap), the same saving relative to net income, and the share of households paying more cash than before. The columns keep the names `average_change`, `relative_change` and `share_losing`, because `policyengine.disclosure` fixes them. The metadata says what they mean here, and gives the file's hash and the design's parameters.

- **Deferred tax is still owed.** A cash saving in year one isn't a gain. The average amount still owed is the average in `transitions.csv` less the one in `results.csv`, before any interest. Great Britain's average in `results.csv` is withheld, but it is zero.
- **Deferral assumes the whole swap happens at once.** If the tax were phased in, less of it would be due in year one and fewer households would pass the test. Deferral and phase-in can't be run together.
- **Homes without a supplied land value can't defer.** Nothing is estimated for them. The file leaves out any region where no owner-occupier has a supplied value, which is expected to be Scotland, and the metadata lists those regions. Great Britain's figures still include their households, as deferring nothing, so they understate deferral.

The amount deferred must pass the same rule as any other figure, because a reader can get it by subtracting the static table. So must the share of households that deferral stops from losing. The command checks that no failing one can be solved for from the two files together, alone or as a sum over several areas. Sums of withheld deferral figures must pass too. A figure appears only where `results.csv` shows the static one, except Great Britain's average, whose static value is known to be zero. Protection only ever withholds deferral figures: `results.csv` is settled first.

A figure showing that nobody defers in an area says the same of every smaller area inside it. So it is withheld where one of those, constituencies included, has fewer than ten survey households. A second figure goes with it if the total would give it away. Tenures that can't defer are exempt, because the rule is public. So are regions that aren't covered.

- The share gaining is left out. With it, a reader could work out how many households deferral moves in or out of no change, often very few.
- `results.csv` also has the second swap. A household that defers owes the amount deferred plus 10% of its income as tax on its home. So where most households defer, a reader can cancel council tax and land value tax between the two swaps, which leaves mostly stamp duty. That must pass the rule too, and the deferral figure is withheld where it fails. As in `results.csv`, the shares aren't compared across the two swaps.
- Only the tax share test can be published. A second design would show the amount deferred by the few households that only one covers. The command refuses the pension age test and any other design, but it can't see what an earlier run published, so don't publish two different shares of income either.

The command also writes a comparison to `.internal/`, for the council tax swap: the tax share test, the pension age test, either and both. For each region it has the survey and weighted households that are eligible and that defer something, the total deferred, and how many of those eligible have no net income. It also counts owner-occupiers without a main-home land value. These counts have no disclosure checks, so never publish them.

Phase-in and alternative rates stay in the code and aren't published. A phase-in year is a fixed share of the full change, so it would add nothing. Results at several rates would let a reader solve for the council tax and land value tax parts separately, and the D13 proposal in issue 20 leaves them out of the first report.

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
