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
│   ├── preflight.py    # What would stop publish, before its long run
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

- The default `--land-variable land_value` includes land owned directly by households and company land allocated through shareholdings. `--land-variable household_land_value` covers only direct holdings, including land in residential and non-residential property and separately owned land. Both bases exclude government and NPISH land (non-profit institutions serving households). `direct_land_value` always holds direct land. The table records `supplied_home_land_share`, the share of the land base that is main-home land from the dataset; the remaining property land uses policyengine-uk's regional shares. `--home-land-factor` scales both of those, and leaves separately owned land and company land alone. A factor of 0.933 approximates route (b) of the national land level (decision D5 in issue 20). It isn't exact, because Microcosm limits a home's land to 0.9 of its value before it writes the file. Route (b) would scale the land first and then apply that limit, so scaling the file's values takes too much off homes at the limit. Microcosm's figures for the limit imply about 0.944 for owners' land overall and 0.969 for council tax band H. The weighted company share divides the weighted difference between the selected and direct bases by the weighted selected base.
- Scenario A (`council_tax_swap`) replaces council tax and council tax reduction. The revenue replaced is what the model removes: every bill, including the high value council tax surcharge from 2028, less every reduction. A household whose reduction exceeds its bill counts as a negative amount. Scenario B (`council_tax_sdlt_swap`) also replaces residential stamp duty land tax (SDLT). It zeroes every residential purchase, additional-home and lease bracket and residential corporate revenue for the analysis year. The pipeline checks that residential charges disappear for every household and that non-residential charges remain unchanged. Welsh land transaction tax and Scottish land and buildings transaction tax stay in place.
- Scenario B charges each owner an annualised stamp duty on their main home: the tax on buying it, times their yearly chance of buying it (`main_residence_purchase_probability`), allowing for the share of purchases made by first-time buyers (`main_residence_first_purchase_share`). For example, a £400,000 home in England with a 12.5% chance and a 25% share is charged £1,093.75 a year in 2026. Second homes, leases and the household's share of companies' residential SDLT stay on the engine's basis, because the dataset has no yearly chance for them.
  - policyengine-uk calculates the annualised charge but leaves it out of net income, which has the full charge on the households the dataset draws as this year's buyers. So the pipeline takes the drawn main-home charge out of baseline net income and takes the annualised charge off instead. The rate and each household's change use that basis. Income after the reform has neither charge.
  - Income tenths rank households on equivalised net income before the drawn main-home charge, in both scenarios. Otherwise someone who buys an expensive home this year could rank near the bottom because of a one-off charge. So a household is in the same tenth in A and B. A run of scenario A alone, or with `--sdlt-method drawn`, ranks on the engine's own net income, so its tenths can differ. Every run saves the drawn main-home charge as `main_home_sdlt_in_income`, including a run of scenario A alone. It is zero where `baseline_net_income` has the annualised charge instead. Only the charge on main homes in England and Northern Ireland is added back. Buyers in Wales and Scotland, who pay their own nation's tax, and buyers of additional homes still rank after theirs.
  - The run stops if the dataset lacks either input, if fewer than half of the owners in the area stamp duty covers have a chance above zero, or if no owner lives there. A first-time buyer share of zero is allowed.
  - Only owners are charged, whatever chance the dataset gives a tenant. The run stops if a household drawn as a main-home buyer isn't an owner. With either method, and for scenario A alone, it also stops if the price of a main home bought this year differs from its value, or if the charges on main and second homes don't add up to the engine's. The engine's residential total can't then be split into main and second homes.
  - The annualised total isn't calibrated. Microcosm fits its stamp duty target to the drawn buyers, not to the yearly chances. The total is part of the revenue scenario B replaces, so an error in it moves the rate. On rough public totals, half the drawn total would lower the rate by about 4%, and twice would raise it by about 8%. Check the ratio on real data before publishing. The run compares the two weighted main-home totals and stops if the annualised one is less than half or more than twice the drawn one. `--allow-sdlt-gap` lets it go on. If no buyer pays stamp duty, it warns instead. The internal table and `publish`'s private support file hold both totals as `main_home_sdlt_totals_gbp`. Never publish them: the drawn total can rest on few buyers.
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

The baseline ranks all UK households once by `equiv_household_net_income` and by gross `total_wealth`, before exclusions. With an annualised scenario B, the income is before the drawn main-home stamp duty, as described above. Each tied value goes to the tenth containing the midpoint of its combined household weight. A boundary goes to the higher tenth. The scale of the weights makes no difference. The internal table doesn't use the tenths.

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

Publish one `sdlt_method` per dataset, and never both. The checks see one release at a time. A reader who subtracts an annualised release from a drawn one gets the difference between the two stamp duty measures, which can rest mostly on a few buyers, and can see figures change for the few households that move between income tenths. The two releases together also give both national stamp duty totals.

Under annualised stamp duty, each swap's change is measured from its own income before the reform. Both relative changes still divide by the same income: policyengine-uk's own, with stamp duty charged in full to this year's drawn buyers. If each used its own income, a reader could work out every area's average income on both, and so the gap between drawn and annualised stamp duty, which points at the drawn buyers. `results.meta.json` records this as `relative_change_income`, and each scenario's `sdlt_method` (null for the council tax swap). `publish` takes `--sdlt-method` too.

Real data needs `--confirm-public`. For a first run on real households, follow [docs/first-real-run.md](docs/first-real-run.md). It starts with `preflight`, which takes the same options as `publish` and lists everything it can find that would stop it.

#### MHCLG's land pattern

`--land-pattern mhclg --land-file la_land_shares.json` repeats a run with England's land divided among local authorities as MHCLG's appraisal estimates would divide it. The file is Microcosm's, from the commit the dataset was built from. The command also reads `stock_cells_structure.json` from the same folder, and stops if the first file wasn't made with it. It needs the dataset's `la_code_oa` column. The command works like this:

1. It multiplies the land under each main home in England by its authority's land per home on MHCLG's pattern, divided by Microcosm's own land per private home. MHCLG's pattern gives every home in an authority the same land. Microcosm usually gives social homes less land than private ones, and the main homes moved here belong to owner-occupiers, so counting social homes would raise the ratio too much where there are many. Only land the dataset supplies moves. Let homes and second homes, Wales and Scotland stay as they are.
2. It scales every home by one number, so England's weighted total stays the same.
3. No home's land may pass 0.9 of the home's value, which is Microcosm's limit. Homes above it are held there and the others are scaled up until the total is right. Microcosm does the same with whole authorities when it makes this pattern. The dataset has each home's land after that limit, so this step can't undo it for homes that lose land.

The land base keeps its total, so the tax rates are the same as the main run's. What changes is who pays. The private support file records `land_over_limit_share`, the share of England's land that step 2 alone would put above the limit, and the last `scale`. The metadata has `land_pattern`, the rule for the ratio, `land_pattern_ratio`, the file's hash, `land_file_sha256`, and `for_report_comparison_only`. Without the option, the output is the same as before. The option can't go with `--home-land-factor`, because the test keeps England's total, or with `--transition-params`, because the report has no deferral on this pattern.

**This run is for the report's comparison. Don't release its `results.csv`.** It passes the same checks as any other run, but they see one run at a time, and this is another run on the same households. The two runs have the same tax rate and the same council tax. So a reader who subtracts one constituency average from the other gets the tax on the land that moved. The ratios come from public files, so that gives the average land under main homes there, which can rest mostly on one home. No check has seen that figure. A figure withheld in one run may also be published in the other. The report uses the tax rate, counts, two summary figures and one table by region.

#### Deferral

Add `--transition-params params/transition` to also write `transitions.csv`: the first year of a design that lets some households defer part of their land value tax. Without the option, both other files stay the same. The [parameters](params/transition/README.md) are illustrative.

Owner-occupiers may defer the part of the tax on their main home above 10% of household net income. That is policyengine-uk's net income before the swap, with one change. policyengine-uk takes the whole stamp duty on a main home off the income of households the dataset draws as this year's buyers. It is a one-off cost, so the test adds it back. Buyers in Wales, who pay land transaction tax, and buyers of second homes are still tested on income after theirs, so they can defer more, by up to 10% of that charge. The file covers the council tax swap only, at every level above except constituencies. It has the average cash saving in year one, in pounds (above zero means paying less than before the swap), the same saving relative to net income, and the share of households paying more cash than before. The columns keep the names `average_change`, `relative_change` and `share_losing`, because `policyengine.disclosure` fixes them. The metadata says what they mean here, and gives the file's hash and the design's parameters.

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
