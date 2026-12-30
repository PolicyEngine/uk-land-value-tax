# Land under homes by local authority: methods note

**Draft for review, 24 December 2026.** The dataset has not been released. Sections marked "proposal" are for Max, Vahid and María to decide, and the licence section needs legal confirmation where it says so.

The files are written by [`land_dataset.py`](../src/uk_land_value_tax/land_dataset.py) ([PR #36](https://github.com/PolicyEngine/uk-land-value-tax/pull/36)). It estimates nothing. The estimates come from Microcosm ([microcosm#1597](https://github.com/PolicyEngine/microcosm/pull/1597), [method document][mc-doc]). The project's scope is in [issue #20](https://github.com/PolicyEngine/uk-land-value-tax/issues/20).

Every figure in this note comes from the pinned source file, from Microcosm's committed provenance, or from a page linked beside it:

| Item | Value |
|---|---|
| Source file | [`la_land_shares.json`][mc-shares] |
| Microcosm commit | `5e17bc7416856b08307df402a1ba27c456112a4f` |
| sha256 | `97954e085e05859f9f169cb7d6d77609b731f00a9bdf0aba6030800c88e25658` |
| Built on | 13 November 2026 |
| Method name | `uk-stock-cells-v1` |

The repository is public, and the file downloads without signing in.

## What the numbers are

Each row estimates, for one local authority:

- the total value of its homes, land and buildings together;
- what the buildings would cost to rebuild, less depreciation;
- the land under the homes, which is the first less the second.

The land value is a residual from a model. It covers land in use for housing, with the homes that stand on it.

## What the numbers are not

- **Not valuations.** No plot or home was valued, and the figures can't be used to value one.
- **Not official statistics.** ONS, HM Land Registry, the Valuation Office and MHCLG have not produced or endorsed them. ONS neither produces nor holds land estimates by local authority, according to FOI-2026-3629, as recorded in [issue #20](https://github.com/PolicyEngine/uk-land-value-tax/issues/20).
- **Not all land.** Farmland, commercial land, undeveloped sites and land under other buildings are out.
- **Not development land prices.** A cleared site with planning permission is a different concept (see [MHCLG's pattern](#mhclgs-pattern-the-comparison)).
- **Not household wealth.** The rows cover every home, including homes owned by councils, housing associations and companies.
- **Not a tax base or a tax bill.** The dataset models no policy.

## Coverage

- **Nations:** England (296 authorities) and Wales (22). There are no rows for Scotland or Northern Ireland, because Price Paid Data covers England and Wales only.
- **Authorities:** the 318 that existed in April 2023.
- **Codes:** Barnsley and Sheffield carry their older codes, E08000016 and E08000019. ONS replaced these in 2025 with E08000038 and E08000039 after a boundary change ([Chronicle's record](https://github.com/PolicyEngine/chronicle/blob/main/docs/data-sources/uk-land-value-inputs-408.md)). The Valuation Office's 2026 table prints the new codes. **A join on current codes drops both authorities unless the codes are mapped.** The flag `code_alias` marks them, and `superseded_codes` in `metadata.json` gives the current codes.
- **Homes:** all properties with a council tax band, private and social. The Valuation Office's 318 authority rows add up to 9,480 fewer homes than its England and Wales total (27,438,780). Those homes are in no row of the dataset. The likely cause is a row of 9,630 homes marked "UNMATCHED" in the small-area table the counts come from ([CTSOP1.1](https://www.gov.uk/government/statistics/council-tax-stock-of-properties-2026)). Counts are printed in tens, so the two needn't be equal.

## Dates and price basis

| Part | Date |
|---|---|
| Prices | Average of calendar 2024 |
| Count of homes | 31 March 2026 |
| Tenure shares | Census 2021 |
| Sales used | 1995 to August 2026, each moved to 2024 prices |
| Floor areas and ages | Sales and energy certificates to October 2023 |
| National total for buildings | End of 2024 (2025 balance sheet) |
| MHCLG's estimates | 1 October 2023 |

The dates don't match exactly. Homes are counted about 15 months after the date of the buildings total, and no adjustment is made. Values are in 2024 pounds, not today's.

## Method, step by step

Microcosm works in cells: a small area (an MSOA) by a council tax band. There are 55,617 cells. [Microcosm's document][mc-doc] gives the full detail.

1. **Count the homes.** Each cell takes the Valuation Office's count. A printed `[c]`, which means 1 to 4 homes, reads as 2.5.
2. **Split off social homes.** An authority's social homes are its count of homes times its social rented share in Census 2021. The rest are private.
3. **Value private homes.** Each home's latest standard sale (category A, not a bulk transfer) is moved to 2024 prices with the UK House Price Index for its authority and property type. Homes are placed in bands by ranking them on value within an area and property type, because the sales data has no band. A cell's value is a weighted mean of its sold homes. A cell with fewer than 30 sold homes takes the mean for the same band in its authority, then its region, then its nation.
4. **Value social homes.** These rarely sell, so they take the regional social rented mean from MHCLG's [Market Value Survey 2024](https://www.gov.uk/government/publications/market-value-survey-2024). Wales isn't in the survey, so it takes England's ratio of social to private values times its own private mean.
5. **Work out the rebuild cost.** This is floor area times a cost per m² for the type of building, times a regional factor. The costs and factors are [Tax Policy Associates'](https://github.com/DanNeidle/lvt_model_2026/tree/fef94f9e7a36ada25a9c29f1f6827759a12eed07). They have no factor for Wales, which takes England's weighted mean. Floor areas come from [UCL's linked file](https://reshare.ukdataservice.ac.uk/856542/).
6. **Take off depreciation.** Buildings lose value in a straight line with age, by at most 80%. The rate is set so that the average loss is 45.5%. That is one less the ratio of ONS's net to gross capital stock of dwellings (£2,526bn ÷ £4,632bn, [capital stocks, November 2025](https://www.ons.gov.uk/economy/nationalaccounts/uksectoraccounts/bulletins/capitalstocksconsumptionoffixedcapital/2025)).
7. **Scale the buildings to a national total.** One multiplier, called kappa (κ), applies to every building cost. See below.
8. **Take land as the remainder.** In each cell, land per home is value less scaled building cost, and never less than zero.
9. **Add up.** An authority's land is the sum of its private cells and its social homes.

### The national total

The scaling is on **buildings, not land**. The buildings are made to add up to £2,241.9bn. That is ONS's value of UK dwellings at the end of 2024 (series E46Y, £2,525.5bn, from the [2025 national balance sheet](https://www.ons.gov.uk/economy/nationalaccounts/uksectoraccounts/bulletins/nationalbalancesheet/2025)) times 0.888, the share of UK homes that are in England and Wales. The share is a count of homes, not of value.

This gives κ = 0.807. The land total of £7,084.8bn is then a result, not a target. If home values are too high or too low, the whole difference lands in land.

This choice is provisional. María [ruled on 21 December](https://github.com/PolicyEngine/microcosm/issues/2123#issuecomment-7916979674) that it is the central level "for now", until ONS says whether its balance sheet still applies two reductions to home values.

## Results in brief

2024 prices. Land share is land divided by home value. Figures by region and authority are left out of this note until the dataset is released.

| Area | Authorities | Homes, £bn | Land, £bn | Buildings, £bn | Land share | Land per dwelling, £ | MHCLG pattern ÷ land |
|---|---|---|---|---|---|---|---|
| Wales | 22 | 336.0 | 217.1 | 118.9 | 0.646 | 145,459 | none |
| England | 296 | 8,990.6 | 6,867.7 | 2,122.9 | 0.764 | 264,786 | 1.00 |
| England and Wales | 318 | 9,326.6 | 7,084.8 | 2,241.9 | 0.760 | 258,293 | none |

## Settings and sensitivities

The alternatives file holds land under every Microcosm setting. "Range" is the lowest and highest ratio of an authority's land to its central land. "Rank correlation" compares land shares with the central ones across all 318 authorities.

| Setting | What changes | Land, £tn | Homes, £tn | Land share | Range | Rank correlation |
|---|---|---|---|---|---|---|
| `central` | Nothing (κ = 0.807) | 7.08 | 9.33 | 0.760 | 1 | 1 |
| `target_a` | Nothing: the same as `central` | 7.08 | 9.33 | 0.760 | 1 | 1 |
| `target_b` | κ = 0.880, from ONS's land share at the end of 2021 | 6.88 | 9.33 | 0.738 | 0.88 to 1.00 | 1.000 |
| `kappa_0_75` | κ = 0.75 | 7.24 | 9.33 | 0.777 | 1.00 to 1.09 | 1.000 |
| `kappa_1` | κ = 1: costs as published, unscaled | 6.55 | 9.33 | 0.702 | 0.70 to 0.99 | 1.000 |
| `kappa_1_25` | κ = 1.25 | 5.86 | 9.33 | 0.628 | 0.35 to 0.98 | 1.000 |
| `regional_flat` | No regional cost differences | 7.08 | 9.33 | 0.760 | 0.88 to 1.03 | 0.995 |
| `regional_doubled` | Regional cost differences doubled | 7.08 | 9.33 | 0.760 | 0.97 to 1.12 | 0.992 |
| `depreciation_off` | No depreciation | 7.08 | 9.33 | 0.760 | 0.82 to 1.11 | 0.968 |
| `depreciation_steep` | Faster loss in early years | 7.08 | 9.33 | 0.760 | 0.87 to 1.08 | 0.983 |
| `depreciation_voa_build_period` | Ages from the Valuation Office | 7.08 | 9.33 | 0.760 | 0.96 to 1.13 | 0.994 |
| `floor_area_epc_d3` | Floor areas from authority averages | 7.09 | 9.33 | 0.760 | 0.97 to 1.07 | 0.996 |
| `land_at_rank` | Land worked out at ten points within each cell | 7.09 | 9.33 | 0.760 | 1.00 to 1.01 | 1.000 |
| `tenure_uniform` | Social homes spread evenly within authorities | 6.91 | 9.15 | 0.755 | 0.91 to 1.00 | 1.000 |
| `post_stratify_build_period` | Sold homes weighted by build period | 7.34 | 9.58 | 0.766 | 0.84 to 1.16 | 0.996 |
| `bands_without_type` | Bands assigned without property type | 7.58 | 9.82 | 0.772 | 1.00 to 1.19 | 0.999 |

How to read this:

- **The order of authorities is steadier than the pounds.** The lowest rank correlation is 0.968.
- **Low-value areas move most.** Buildings are a larger part of value there. At κ = 1, authorities keep between 70% and 99% of their central land.
- **Most settings share a level.** The regional, depreciation and floor area settings solve κ again to reach the same buildings total. Their near-equal national totals follow from that and don't confirm the level.
- **The settings aren't a margin of error.** They change one choice at a time. The dataset has no confidence intervals.

## MHCLG's pattern, the comparison

[MHCLG's estimates](https://www.gov.uk/government/publications/land-value-estimates-for-policy-appraisal-2023) give the value per hectare of a serviced site with planning permission, for economic appraisal. [MHCLG's guidelines](https://www.gov.uk/government/publications/land-value-estimates-for-policy-appraisal-2023/land-value-estimates-for-policy-appraisal-guidelines-for-use) say they "do not represent the market value of land", and that the department does not recommend or endorse other uses. The publication page says they "should not be used for purposes other than policy appraisal".

The optional column `mhclg_pattern_land_value_gbp` is **not MHCLG's estimate of the land under an authority's homes**. Microcosm builds it in three steps:

1. Divide MHCLG's value per hectare by its homes per hectare, to get land per new home. This uses the sheet with MHCLG's minimum value, medium density and the median new-build price.
2. Multiply by the authority's count of homes.
3. Scale the results to add up to England's central land total. No authority may exceed the total value of its homes.

So the national total matches by construction, and only the spread between authorities can be compared:

- **Agreement depends on the measure.** Across England's 296 authorities, the rank correlation is 0.91 for land per dwelling and 0.47 for land as a share of value.
- **Size of the gaps.** The pattern is within 0.80 to 1.25 times the central land in 189 authorities. The furthest are 0.21 and 1.66.
- **The cap binds in 28 authorities.** There the pattern puts land at 100% of home value and buildings at nothing. The flag `mhclg_capped:central` marks them.
- **The Isles of Scilly** has no MHCLG value and takes Cornwall's (flag `scilly_imputed`).
- **Wales** is empty, because MHCLG's estimates cover England only.

The two measure different things, so a gap does not show which is wrong.

## Checks

Run on 24 December 2026 on the pinned file, with the exporter at `d2fdd39`:

| Check | Result |
|---|---|
| Rows | 318 authorities, each code once; 16 settings × 318 = 5,088 rows in the alternatives file |
| Empty values | Only the MHCLG column, for the 22 Welsh authorities |
| Buildings = homes less land | Exact in every row, and none is negative |
| Land rebuilt from Microcosm's cells | Every authority matches, to within one part in a million. Home values match too. Uses the [cell values][mc-value] and [cell costs][mc-structure] |
| Buildings against the target | £2,241.86bn against £2,241.89bn, £23.6m lower. Fourteen cells (about 3,900 private homes) have costs above their value, so their land is held at zero. That explains it |
| Authorities against constituencies | [Microcosm's constituency file][mc-seats] gives the same land total under every setting, to within £20 |
| MHCLG column against England's land | Equal, to within £10 |
| Homes in the file against the Valuation Office | 27,429,300, equal to the sum of its 318 authority rows |
| Home values against a survey | England's private mean is 1.3% above the Market Value Survey's. Regions run from −4.0% to +8.1%, from [Microcosm's provenance][mc-prov] |

### Spread and extreme values

| | Lowest | Lower quarter | Median | Upper quarter | Highest |
|---|---|---|---|---|---|
| Dwellings | 1,160 | 50,085 | 67,955 | 108,988 | 469,240 |
| Land, £bn | 0.47 | 9.52 | 15.88 | 25.75 | 166.42 |
| Land share | 0.441 | 0.659 | 0.723 | 0.779 | 0.957 |
| Land per dwelling, £ | 61,279 | 151,011 | 226,249 | 331,583 | 1,503,425 |

The extremes follow home values. Buildings come to between about £58,000 and £129,000 per dwelling everywhere, while average home values run from about £133,000 to £1.57m. No authority has a share of 0 or 1.

### Against ONS's national figures

| | £tn |
|---|---|
| This dataset: land under homes, England and Wales, 2024 prices | 7.08 |
| ONS: UK land of every kind, end of 2024 (E44R), 2025 edition, which the build uses | 7.12 |
| The same, [2026 edition](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/e44r/nbs), published 18 December 2026 | 6.90 |
| ONS: UK land under dwellings, end of 2021 (£5.9tn, from the data behind a chart in its [June 2022 article](https://www.ons.gov.uk/economy/nationalaccounts/uksectoraccounts/articles/improvingestimatesoflandunderlyingotherbuildingsandstructuresinthenationalbalancesheetuk/2022)), moved to 2024 prices by Microcosm | 6.27 |

The dataset's total for two nations is 13.0% above ONS's land under all UK homes. Like for like, the gap is wider: England and Wales have 88.8% of UK homes, and against that share of ONS's land the total is about 27% higher. Splitting ONS's land by value would narrow the gap, because homes there are worth more than the UK average. The total is also 99.5% of ONS's UK land of every kind in the 2025 edition, and 102.7% in the 2026 one. The two editions also differ on dwellings (E46Y): £2,525.5bn and £2,557.7bn for 2024. Moving the build to the new edition is a separate decision. **Read the pound levels as high against ONS's.** Part of the gap may come from ONS's two reductions, for homes in the worst condition (£652bn in 2020) and for tenanted homes (£309bn). ONS [proposed to drop the first, argued against the second and expected that removing both would raise its estimates](https://www.ons.gov.uk/economy/nationalaccounts/uksectoraccounts/articles/improvingestimatesoflandunderlyingdwellingsinthenationalbalancesheetuk/2022) in 2022. Whether its current figures still apply them is not known.

**The level is also high against ONS's land for households (E44N).** That covers the whole UK, and also farmland, unincorporated businesses' land and homes that households let. So it should be well above our land under owner-occupied homes in England and Wales, which is £4.52tn. For the end of 2024 it is £4.56tn in the 2025 edition and £4.48tn in [the 2026 one](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/e44n/nbs). Adding a small part of the homes that households let takes ours above both. The reason is the method. It fixes the value of buildings to ONS's total, and our home values are higher than ONS's, so the whole difference goes into land. ONS's two reductions may explain some of it.

## Known limits

- **The national level is unsettled.** See above.
- **Land takes all the error.** Any error in values, floor areas, costs or depreciation ends up in land.
- **Land per dwelling is slightly inexact.** The land is summed over 27,456,684 homes, counted by cell, but the column divides by the authorities' printed counts, 27,429,300. Reading `[c]` as 2.5 explains about half of the gap. The other cell counts, which are printed in tens, already add up to more than the area totals. The effect is 0.1% nationally, and between −0.1% and +0.2% by authority.
- **Social homes are the weakest part.** Their counts apply 2021 shares to 2026 homes, and their values are regional averages.
- **Many homes lack a floor area.** 30.4% of sold homes take an average, nearly always their own cell's.
- **Every authority has some borrowed values.** All 318 rows carry `cells_fell_back`, so the flag doesn't separate stronger rows from weaker ones. `metadata.json` lists the flags that are on every row.
- **Depreciation is assumed.** ONS's workbooks don't state a profile for dwellings, so the straight line isn't verified.
- **One region's values are 8.1% above the survey's.** Microcosm records this as unexplained.
- **Costs and one check share a source.** Tax Policy Associates' model supplies the building costs, so agreement with its land shares would not be independent evidence.

## Columns

Checked against the real output, with `--include-comparison`.

`land_by_local_authority.csv`, one row per authority:

| Column | Meaning | Seen in the output |
|---|---|---|
| `local_authority_code` | ONS code, as at April 2023 | 318 codes; two are superseded (see [Coverage](#coverage)) |
| `local_authority_name` | Name | Always filled |
| `region_code` | English region code. Wales has its country code, W92000004 | 10 codes |
| `nation` | `E` or `W` | 296 and 22 |
| `dwellings` | The Valuation Office's printed count | Multiples of 10 |
| `social_rented_dwellings` | Modelled: dwellings × the 2021 social rented share | Has decimals; not a count |
| `home_value_gbp` | Value of all homes, land and buildings | Whole pounds |
| `land_value_gbp` | Land under homes | Whole pounds |
| `building_value_gbp` | Home value less land | Whole pounds, all positive |
| `land_share` | Land ÷ home value | 0.441 to 0.957, unrounded unless `--round-share` is used |
| `land_per_dwelling_gbp` | Land ÷ `dwellings` | Unrounded unless `--round-per-dwelling-gbp` is used |
| `source_flags` | Notes on the row, separated by `;` | Always filled |
| `mhclg_pattern_land_value_gbp` | Optional: the comparison above | Empty for Wales |
| `land_value_lower_level_gbp` | Optional: land under a second setting, or central land × a factor | Only with `--lower-level` or `--lower-level-factor` |

`land_by_local_authority_alternatives.csv`, one row per setting and authority: `local_authority_code`, `setting`, `land_value_gbp`, `home_value_gbp`, `land_share`.

The flags:

| Flag | Meaning |
|---|---|
| `cells_fell_back` | At least one cell had fewer than 30 sold homes and borrowed its averages (all 318 rows) |
| `code_alias` | The authority has a newer code (Barnsley, Sheffield) |
| `scilly_imputed` | MHCLG's value for Cornwall is used for the Isles of Scilly |
| `mhclg_capped:NAME` | In MHCLG pattern `NAME`, land was capped at home value |
| `mhclg_missing:NAME` | MHCLG has no value in pattern `NAME` |

`scilly_imputed` and the two `mhclg_` flags appear only with `--include-comparison`. That option exports only the `central` pattern. The flags also name eight other patterns that aren't in the files. Four of those (`density_minus_25`, `density_plus_25`, `gross_net_lower`, `gross_net_upper`) are identical to `central`, because scaling to a fixed total cancels a change that is the same everywhere. They test nothing.

## Sources, licences and attribution

**This section records what each publisher's page says. It isn't legal advice.** Pages were read on 24 December 2026, and HM Land Registry's two and Tax Policy Associates' licence again on 30 December.

### Which inputs are public

The estimates use published files only, and no survey microdata. UCL's linked file counts as public: its [record](https://reshare.ukdataservice.ac.uk/856542/) says it is open to anyone without registration. It does hold address data that carries separate terms (see [below](#points-for-legal-confirmation)). No address, postcode or single sale is in the source file or the outputs.

### What each source asks for

| Source | Used for | Licence, as read at the source | Attribution |
|---|---|---|---|
| HM Land Registry, [Price Paid Data](https://www.gov.uk/government/statistical-data-sets/price-paid-data-downloads) | Sales | OGL v3.0; address data has separate terms | Its own statement, required |
| HM Land Registry, [UK House Price Index](https://www.gov.uk/government/publications/about-the-uk-house-price-index/about-the-uk-house-price-index) | Moving prices to 2024 | OGL v3.0 | Its own statement, required. It also asks for the dates covered |
| ONS, [postcode lookup](https://www.ons.gov.uk/methodology/geography/licences) | Placing sales in areas | OGL v3.0, with OS and Royal Mail rights | Three statements, required |
| ONS, balance sheet, capital stocks and [Census 2021](https://www.nomisweb.co.uk/datasets/c2021ts054) | National level, tenure | OGL v3.0 ([terms](https://www.ons.gov.uk/help/terms-conditions)) | "Source: Office for National Statistics" |
| Ordnance Survey | Through the ONS lookup | OGL v3.0 for OS OpenData ([OS guide](https://www.ordnancesurvey.co.uk/customers/public-sector/public-sector-licensing/copyright-acknowledgments), written for public sector members) | "Contains OS data" statement |
| Valuation Office, now in HMRC, [council tax stock](https://www.gov.uk/government/statistics/council-tax-stock-of-properties-2026) | Counts, types, ages | OGL v3.0 | No statement of its own, so the OGL's general one |
| MHCLG, [land values](https://www.gov.uk/government/publications/land-value-estimates-for-policy-appraisal-2023), [Market Value Survey](https://www.gov.uk/government/publications/market-value-survey-2024) and [energy certificate tables](https://www.gov.uk/government/statistical-data-sets/live-tables-on-energy-performance-of-buildings-certificates) | Comparison, social values, one setting | OGL v3.0 | No statement of its own, so the OGL's general one |
| UCL, [linked price and certificate file](https://reshare.ukdataservice.ac.uk/856542/) | Floor areas, ages | CC BY 4.0 on its record. Its own licence document differs (see [point 3](#points-for-legal-confirmation)) | Citation, with a note that changes were made |
| Tax Policy Associates, [model](https://github.com/DanNeidle/lvt_model_2026/blob/fef94f9e7a36ada25a9c29f1f6827759a12eed07/LICENSE) | Building costs | MIT | The copyright and licence notice, with copies of the software. The exporter writes the whole notice to `metadata.json` |
| Scottish Government and Northern Ireland's Department of Finance | Counts of homes, for the 0.888 share | OGL on their general copyright pages ([Scotland](https://www.gov.scot/crown-copyright/), [Northern Ireland](https://www.finance-ni.gov.uk/articles/crown-copyright-finance)); no extra terms were found on the tables' own pages | The OGL's general statement |

The [OGL](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) allows commercial and other reuse. It ends automatically if its conditions aren't met, and reuse must not suggest official status or endorsement.

### Proposed attribution text

To go in the note and on the download page. The exporter already writes it to `metadata.json` for the pinned source file, marked as awaiting legal confirmation:

> Contains HM Land Registry data © Crown copyright and database right 2021. This data is licensed under the Open Government Licence v3.0.
>
> Contains HM Land Registry data © Crown copyright and database right 2020. This data is licensed under the Open Government Licence v3.0.
>
> Source: Office for National Statistics licensed under the Open Government Licence v.3.0.
> Contains OS data © Crown copyright and database right 2026.
> Contains Royal Mail data © Royal Mail copyright and database right 2026.
>
> Contains public sector information licensed under the Open Government Licence v3.0, from: HM Revenue & Customs (Valuation Office), Council Tax: stock of properties 2026; the Ministry of Housing, Communities and Local Government, Land value estimates for policy appraisal 2023, Market Value Survey 2024 and energy performance certificate tables; the Scottish Government; and the Department of Finance (Northern Ireland).
>
> Uses Chi, B., Dennett, A., Oléron-Evans, T. and Morphet, R. (2025), House Price Per Square Metre in England and Wales, 1995-2023, UK Data Service ReShare, DOI 10.5255/UKDA-SN-856542, licensed under CC BY 4.0. Combined with other sources and aggregated.
>
> Uses building costs from Tax Policy Associates' land value tax model, copyright (c) 2026 Tax Policy Associates Limited, MIT License.
>
> These estimates are PolicyEngine's. None of the organisations above has produced or endorsed them.

### Points for legal confirmation

Max is confirming these, and the dataset is on hold until that is done. **Points 1 to 3, 7 and 8 are open. Points 4 to 6 have a proposed answer.**

1. **Address data in Price Paid Data.** HM Land Registry's page says Royal Mail and Ordnance Survey permit its use for personal or non-commercial use, and to display property price information. Other uses need Royal Mail's agreement. The build uses addresses to match sales and place them in areas, but publishes none. The address fields used for matching come from this file, not from the energy certificates. Does that use, for a dataset others may reuse commercially, fall within the terms? We found nothing that says whether publishing averages counts as using the addresses.
2. **Address data in energy certificates.** The [certificate terms](https://get-energy-performance-data.communities.gov.uk/guidance/licensing-restrictions) allow address data only for purposes related to energy performance. UCL matched certificates to sales by address, and the build matches UCL's file to sales by address. Does UCL's matching affect the floor areas taken from its file?
3. **UCL's licence.** The record says CC BY 4.0. UCL's own licence document, which Max read, limits the address fields to non-commercial use and puts the other fields under the Open Government Licence. Which terms govern the parts used? The attribution text above follows the record, and may change with the answer. The build keeps using the file in the meantime.
4. **The year in HM Land Registry's statement.** **Proposed answer:** The text above copies both statements as printed: 2021 for Price Paid Data and 2020 for the House Price Index.
5. **Northern Ireland postcodes.** **Proposed answer:** ONS's lookup needs a separate licence for commercial use of these. The build uses only the rows for England and Wales, so no statement is added.
6. **Scottish and Northern Irish counts.** **Proposed answer:** Max found no extra terms on either table. Both publishers' copyright pages give the Open Government Licence, so they are credited under it.
7. **The building costs and regional factors.** Tax Policy Associates' code labels them "BCIS regional location factors" and its base costs "BCIS/ABI-style", and its MIT licence covers its own code. BCIS (the Building Cost Information Service) sells its data. Where did both come from, and may we use figures based on them? The regional factors could be dropped (see [Open choices](#open-choices-proposals)). The base costs would still need an answer. Tax Policy Associates will be asked about both.
8. **The dataset's own licence.** This repository has no licence file, so a release would not say what users may do. The proposal is CC BY 4.0 for the data and MIT for the code, once points 1 to 3 and 7 are settled.

## Open choices: proposals

These are recommendations, not decisions.

| Choice | Proposal | Reason |
|---|---|---|
| Lower-level setting | **Route (b) as ruled on 21 December: central land × 0.933** (`--lower-level-factor 0.933`) | It is the project's agreed lower level, and the results pipeline uses the same factor ([PR #30](https://github.com/PolicyEngine/uk-land-value-tax/pull/30), an open draft). See below |
| Rounding | **Land and home values to the nearest £1 million** (`--round-gbp 1000000`), shares to 3 decimals (`--round-share 3`), land per dwelling to the nearest £100 (`--round-per-dwelling-gbp 100`) | Whole pounds suggest precision the method lacks. No authority's land moves by more than 0.1%. Use all three together: `--round-gbp` alone leaves shares unrounded, and they can give back the unrounded values. Land per dwelling divides the rounded land, so it moves most where homes are fewest |
| Comparison column | **Leave it out,** and keep the comparison in this note | MHCLG says its estimates "should not be used for purposes other than policy appraisal". [microcosm#1521](https://github.com/PolicyEngine/microcosm/issues/1521) lists the column as part of the finished dataset, so this would change that plan. `--include-comparison` still writes it for our own checks |
| Regional cost factors | **Drop them,** if María agrees to do the same in the next full build | Their source is unclear (point 7), and they change little. Without them (`regional_flat`) the total for England and Wales barely changes, 300 of the 318 authorities move by less than 5%, and the largest fall is 12%. The central setting still uses them, so dropping them needs a change to the exporter or to Microcosm's central setting |
| Release date | **February 2027, in month 4 of issue #20's timeline, and only once four conditions are met** | The conditions: legal points 1 to 3, 7 and 8 answered; the national level confirmed, or labelled provisional in the files; the attribution text confirmed; this note approved |

**Why not `target_b`?** Microcosm's names for the two are close ("target (b)" and "route (b)"), but they differ:

| | National land | Land share | Effect by authority |
|---|---|---|---|
| `target_b` in the source | £6.88tn | 0.738 | 0.88 to 1.00 of central |
| Route (b) as ruled | £6.61tn | 0.709 | 0.933 of central everywhere |

`target_b` uses ONS's land share for the end of 2021. The ruling moves ONS's land and buildings to one date first. `--lower-level` accepts only settings in the source, so the ruled version has its own option, `--lower-level-factor`. Since that version scales every authority equally, it changes pounds and shares but not the order of authorities. `target_b` and `kappa_1` can stay in the alternatives file.

## Reproducing this note

```bash
uv run uk-land-value-tax-land-dataset --download --include-comparison --output-dir out/land
```

The figures above use unrounded output. With the proposed choices, the command would be:

```bash
uv run uk-land-value-tax-land-dataset --download \
  --lower-level-factor 0.933 \
  --round-gbp 1000000 --round-share 3 --round-per-dwelling-gbp 100 \
  --output-dir out/land
```

Don't commit the files.

[mc-doc]: https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/docs/uk-stock-cells-land-1524.md
[mc-shares]: https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/packages/microcosm-build/src/microcosm/build/uk/la_land_shares.json
[mc-value]: https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/packages/microcosm-build/src/microcosm/build/uk/stock_cells_value.json
[mc-structure]: https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/packages/microcosm-build/src/microcosm/build/uk/stock_cells_structure.json
[mc-seats]: https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/packages/microcosm-build/src/microcosm/build/uk/constituency_land_totals.json
[mc-prov]: https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/packages/microcosm-build/src/microcosm/build/uk/stock_cells.provenance.json
