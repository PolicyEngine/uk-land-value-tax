# Transition design parameters

Each JSON file here drives one transition design in `src/uk_land_value_tax/transition.py`. All parameters are illustrative. Copy a file and change its values to compare designs.

Run a single file on the household arrays from the simulate step.

```python
from uk_land_value_tax.transition import run_from_file

result = run_from_file(households, "params/transition/deferral.json")
```

To include the designs in the shared release, add `--transition-params params/transition` to the `publish` command. It reads each JSON file and applies it to both swaps unless the file names one `scenario`. A standalone call to `run_from_file` defaults to `council_tax_swap`. The loader rejects unknown keys.

Both swaps use `land_value`, which includes land held directly and the household's share of company land. The simulate step excludes Northern Ireland. It supplies `sdlt_annualised` for households' own residential stamp duty land tax and `residential_corporate_sdlt` for their share of the residential tax paid by companies in the second swap. Both swaps leave non-residential stamp duty land tax and the Scottish and Welsh transaction taxes in place.

## Keys every file shares

| Key | Meaning |
|---|---|
| `design` | `deferral`, `phase_in` or `alternative_rates` |
| `illustrative` | `true` while the values are placeholders |
| `description` | Plain-English summary of the design |
| `scenario` | `council_tax_swap` replaces council tax net of council tax reduction. `council_tax_sdlt_swap` also replaces residential stamp duty land tax. |

`deferral.json` and `phase_in.json` also accept `rate`. Use `revenue_neutral` (revenue replaced divided by the weighted land base) or an explicit annual rate on land value. Published deferral uses the static swap's rate so that adding the deferred amount to the static net change gives the first-year net change. `alternative_rates.json` rejects `rate` because that design always scales the revenue-neutral rate.

## `deferral.json`

A household is eligible when it owes tax on directly owned land and passes every enabled test. The required `direct_land_value` array covers all land held directly. It must lie between zero and `land_value`, inclusive. The model clips roundoff within the tolerance below and rejects values further outside these bounds.

Set a test to `null` to switch it off. This includes the whole `age_or_income` test, equivalent to `DeferralEligibility(age_or_income=None)` in Python. The two yes-or-no tests, `owner_occupier` and `age_or_income.pension_age`, also switch off with `false`. Numeric thresholds accept only `null` to switch them off.

Switching a whole test on never adds a household. Within `age_or_income`, enabling a second part widens the test under `or` and narrows it under `and`.

| Key | Meaning |
|---|---|
| `eligibility.owner_occupier` | Tenure is `owner_outright` or `owner_mortgage` |
| `eligibility.age_or_income.pension_age` | The household counts as pension age |
| `eligibility.age_or_income.income_below` | Annual gross household income must be strictly below this threshold |
| `eligibility.age_or_income.join` | `or` accepts either enabled part. `and` requires both if both are enabled. |
| `eligibility.tax_above_share_of_income` | Total first-year land value tax must exceed this share of gross household income |
| `eligibility.land_value_floor` | `direct_land_value` must meet or exceed this floor |
| `deferred_amount.mode` | `all` defers the tax on directly owned land. `above_share_of_income` defers the excess of total tax over a share of income, up to the same cap. |
| `deferred_amount.share_of_income` | The share for `above_share_of_income`. Set it to `null` to use the eligibility test's share when the design runs. |
| `interest.annual_rate` | Interest charged on deferred sums |
| `interest.year_one_accrual_fraction` | Part of the year over which deferred sums accrue interest |

To disable the eligibility share in the supplied file, set `eligibility.tax_above_share_of_income` to `null`. Then either supply a number for `deferred_amount.share_of_income` to keep `above_share_of_income`, or change `deferred_amount.mode` to `all`.

Negative incomes count as zero in both share-of-income rules. For every eligibility threshold and the deferred excess, a value counts as equal to the threshold when the absolute difference is at most `1e-12 + 1e-12 * abs(threshold)`. This allows for rounding when weights change. A tie fails a strict test and passes the inclusive land value floor. Tax equal to the amount threshold leaves no excess to defer.

The model adds year-one interest to the deferred balance and excludes it from revenue received. Every eligible household takes up the available deferral. The rate stays at the full swap's rate, so deferral reduces first-year revenue by the total deferred.

The result gives each household's `eligible` flag, `tax_due_before_deferral`, `tax_due_now`, `amount_deferred`, `interest_year_one` and `net_change_first_year`. Weighted `totals` include `weighted_eligible_households` and `first_year_revenue_effect` (minus the total deferred).

The shared release reports the average amount deferred across all households. Its `share_gaining` for this part measures the share of households whose deferral exceeds the common change tolerance. The eligibility flag and weighted household counts stay internal.

## `phase_in.json`

| Key | Meaning |
|---|---|
| `years` | N, the number of years to the full swap |
| `schedule` | `linear` (year t has share t / N), or a list of N shares for years 1 to N that never fall, lie between 0 and 1 and end at 1 |

In year t a household pays (1 − share) of the tax replaced plus the share of its full land value tax, so its net change is the share times its full-swap net change. Year 0 is the baseline and year N the full swap. The result holds `net_change` and `payment` with one row per year from 0 to N, and weighted `revenue` and `revenue_change` by year.

## `alternative_rates.json`

| Key | Meaning |
|---|---|
| `factors` | Multipliers on the revenue-neutral rate. A factor of 1 gives the revenue-neutral swap. |

The result holds, per factor, the rate, each household's land value tax and net change, weighted revenue, revenue minus the revenue replaced, and revenue relative to council tax and to all revenue replaced.
