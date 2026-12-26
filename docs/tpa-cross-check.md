# Comparison with Tax Policy Associates' land values

[PolicyEngine/uk-land-value-tax#20](https://github.com/PolicyEngine/uk-land-value-tax/issues/20) planned a cross-check of the local authority land values against Tax Policy Associates' (TPA) open land value tax model. This page reports it. It describes where the two estimates differ and which parts of the methods can account for it. It doesn't say which estimate is better.

## In short

- Both files cover the same 296 English local authorities.
- Microcosm's land value per home is 1.54 times TPA's across England. That gap is mostly a matter of definition: each model fixes its national level differently. TPA scales home values to a total and land to a share of it. Microcosm keeps its home values and scales buildings to an ONS total.
- The two put authorities in nearly the same order (rank correlation 0.98 for land per home, 0.96 for land's share of home value). This isn't independent confirmation. Microcosm takes its building costs per m² and regional cost factors from TPA, and both use the same sales, price index and source of home counts. Ranking authorities by Microcosm's home values alone already gives 0.945 against TPA's land shares, so the 0.96 says little about the land method.
- The ratio varies by place. It is between 1.1 and 1.2 in several high-value areas and above 3 in some low-value ones. Nearly all of that variation is in land's share of home value, not in home values.

## The two sources

| | Microcosm | TPA |
| --- | --- | --- |
| File | [`la_land_shares.json`](https://github.com/PolicyEngine/microcosm/tree/5e17bc7416856b08307df402a1ba27c456112a4f) in `PolicyEngine/microcosm`, commit `5e17bc7`, built 13 November 2026 | [`webapp/cells.json`](https://github.com/DanNeidle/lvt_model_2026/tree/fef94f9e7a36ada25a9c29f1f6827759a12eed07) in `DanNeidle/lvt_model_2026`, commit `fef94f9` of 10 September 2026 |
| Areas | England and Wales, 318 authorities | England, 296 authorities, by council tax band |
| Homes | VOA's count, 31 March 2026 | VOA's 2025 count |
| Prices | Average of 2024 | April 2026, then scaled |
| Home values | Each home's latest sale, uprated. Social rented homes are valued separately, from a survey | Each home's latest sale, uprated. Social rented homes aren't separated. All values are then multiplied by 0.781 so that England totals £8.0tn |
| Building cost | Recorded floor area (an average where none is recorded) × TPA's cost per m² × TPA's regional factor, less depreciation | One floor area per property type × cost per m² × regional factor, with no depreciation by age |
| Cost level | Set so that buildings add up to the ONS value of dwellings (£2.24tn in England and Wales) | Set so that land is 55% of home value among sold homes |
| Land below zero | Set to 0 after averaging over a small area and band | Set to 0 for each home |

TPA's repository is under the MIT licence, © 2026 Tax Policy Associates Limited. Its code comments call the 55% a placeholder and give Savills' UK housing total as the basis of the £8.0tn. The £2.24tn is from [Microcosm's method note](https://github.com/PolicyEngine/microcosm/blob/5e17bc7416856b08307df402a1ba27c456112a4f/docs/uk-stock-cells-land-1524.md).

## A common basis

- **Residential only.** Both cover land under homes only, so nothing needed removing.
- **England only.** The 22 Welsh authorities have no counterpart in TPA's file and are left out.
- **Codes.** Barnsley and Sheffield have new codes in TPA's file (E08000038 and E08000039) for the ones Microcosm uses (E08000016 and E08000019). These are matched. Every other code, and every region, is the same in both. The command stops if any authority is left over or its name differs.
- **Homes.** Each per-home figure uses its own model's count. The counts differ by less than 3% in every authority.
- **Dates.** The main comparison keeps each model's own prices. The settings table has a check that moves Microcosm's home values to April 2026 with each authority's UK House Price Index and leaves building values alone.

TPA's file gives ten group averages per band, not a total. The command adds them up and checks the result against the national totals the file states.

## Results

All ratios are Microcosm over TPA.

|  | Microcosm | TPA | Ratio |
| --- | --- | --- | --- |
| Homes | 25.94m | 25.76m | 1.01 |
| Home value | £8.99tn | £8.00tn | 1.12 |
| Land value | £6.87tn | £4.43tn | 1.55 |
| Home value per home | £347,000 | £311,000 | 1.12 |
| Land value per home | £265,000 | £172,000 | 1.54 |
| Building value per home | £82,000 | £139,000 | 0.59 |
| Land share of home value | 76.4% | 55.4% | 1.38 |

The 1.54 is 1.116 (home value per home) times 1.379 (land's share).

The command also writes the comparison by region and by authority, with the largest differences. This page leaves those out until the local authority dataset is released.

### Under other settings

Microcosm publishes its land values under several settings. The command compares them all; these are the most relevant. `kappa` multiplies building costs. A higher one means a lower land share. The last column is the share of authorities whose ratio is between 0.80 and 1.25 times England's.

| Microcosm setting | Land share | England ratio | Rank correlation, land per home | Rank correlation, land share | Ratio ÷ England's, 10th to 90th percentile | 0.80 to 1.25 |
| --- | --- | --- | --- | --- | --- | --- |
| central | 76.4% | 1.54 | 0.982 | 0.956 | 0.86 to 1.59 | 64% |
| depreciation_off | 76.4% | 1.54 | 0.981 | 0.965 | 0.86 to 1.63 | 61% |
| kappa_1 | 70.7% | 1.42 | 0.982 | 0.956 | 0.87 to 1.48 | 70% |
| kappa_1_25 | 63.4% | 1.28 | 0.982 | 0.956 | 0.89 to 1.36 | 82% |
| regional_flat | 76.4% | 1.54 | 0.980 | 0.947 | 0.86 to 1.55 | 64% |
| target_b | 74.2% | 1.50 | 0.982 | 0.956 | 0.86 to 1.55 | 66% |
| central, prices moved to April 2026 | 76.7% | 1.57 | 0.988 | 0.968 | 0.85 to 1.69 | 59% |

`kappa_1` uses TPA's costs per m² without rescaling. It isn't TPA's level: it still takes off depreciation, and TPA rescales the same costs by 0.705.

## What can account for the differences

**Definitional: the national level.** Microcosm fixes the total value of buildings and lets land be what is left. TPA fixes total home value and land's share. The averages follow: £82,000 of building per home in Microcosm, after depreciation, and £139,000 in TPA. The 1.54 ratio reflects these choices, so it says nothing about any one place.

**Partly definitional: the pattern.** Both models subtract a building cost that varies much less between places than home values do. A higher cost therefore takes a larger part of the value of a cheaper home. The results fit this:

- The home value ratio is between 1.03 and 1.20 for the middle 80% of authorities. The land share ratio runs from 1.19 to 2.23.
- The ratio is higher where home values are lower (rank correlation −0.81).
- In Microcosm's own settings, raising costs so that land's share falls from 76% to 63% narrows the range of ratios.

No published setting gets down to TPA's 55%. As a rough test, raise every authority's building value by the same factor (1.89) until England's land share is TPA's, and stop land at zero. The link between the ratio and home values then disappears (rank correlation from −0.81 to +0.15). The gap between the 10th and 90th percentiles of the log ratio falls by 38%, and its standard deviation by 15%. So the national level explains the link with home values, but most of the spread remains. This works on whole authorities, so it's only approximate.

**Method: where land stops at zero.** TPA sets land to 0 home by home, and at least 9% of its homes are in groups averaging 0. TPA's README puts it at about 15%. The share is far higher in the authorities with the highest ratios, which are low-value places. That doesn't mean the floor causes those ratios. At a given cost level it raises TPA's land there, which narrows the gap. Microcosm averages over a small area and band first, so few of its cells reach 0.

**Method: not separated here.** Microcosm uses recorded floor areas, depreciation by age and separate values for social homes. TPA uses none of these. With depreciation off, but the total for buildings unchanged, the range of ratios in Microcosm's settings is about as wide as before, so the age pattern alone doesn't account for it. These files don't show how much the floor areas or social homes matter. On its own, the ratio has almost no rank correlation with the social rented share (−0.07). Among places with similar home values it does: the partial rank correlation is −0.42, so the ratio is lower where more homes are social rented.

**Dates matter less.** Moving Microcosm to April 2026 raises England's ratio from 1.54 to 1.57 and the rank correlation for land per home from 0.982 to 0.988.

## Limits

- **The estimates aren't independent.** Both use HM Land Registry sales, the UK House Price Index, VOA counts and TPA's relative building costs. Agreement could come from shared inputs or shared errors.
- **The rank correlation for land per home mostly reflects home values**, which both take from the same sales. The one for land's share is more direct, but home values alone give almost the same figure (0.945 against 0.956).
- **Neither file is a measurement.** Both are model output, and neither file gives a margin of error.
- **TPA's model wasn't rerun.** Its methods are described from its README and code. The comparison uses its published output only.
- **The date check is approximate.** It uses one index for all property types and puts the whole price change into land. The index moves a lot in small areas, and one authority has no index of its own and takes England's.
- **Microcosm's values are a draft.** `land_dataset.py` marks them so. The figures here belong to the commits above and would change with either.
- **Only England is compared.** TPA has no Welsh values.

Microcosm's own notes already record the 0.956 rank correlation for land's share. The levels and ratios are new here.

## Rerunning it

```bash
uv run uk-land-value-tax-tpa-cross-check --output-dir out/tpa
```

The command downloads three public files and stops if any of them differs from its pinned sha256. `--microcosm`, `--tpa` and `--prices` take local copies instead. It writes one row per authority (`tpa_comparison.csv`), the England figures, correlations, settings and the rough test at TPA's land share (`tpa_summary.json`) and the tables (`tpa_tables.md`). It runs none of TPA's code, and this repository holds no copy of TPA's files.

House price data: HM Land Registry, © Crown copyright and database right 2026, under the Open Government Licence v3.0.
