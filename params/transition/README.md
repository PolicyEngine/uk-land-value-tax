# Transition design parameters

Each JSON file here drives one transition design in `src/uk_land_value_tax/transition.py`. Every value in these files is illustrative: it exists to exercise the code, not to propose a scheme or describe an existing one. Copy a file and change its values to model another design.

Run a file on the household arrays the simulate step returns:

```python
from uk_land_value_tax.transition import run_from_file

result = run_from_file(households, "params/transition/deferral.json")
```

The loader rejects unknown keys, so a misspelt parameter fails loudly instead of being ignored.

## Keys every file shares

| Key | Meaning |
|---|---|
| `design` | `deferral`, `phase_in` or `alternative_rates` |
| `illustrative` | `true` while the values are placeholders |
| `description` | Plain-English summary of the design |
| `replaces` | `council_tax` (net of council tax reduction), or `council_tax_and_sdlt` to replace stamp duty land tax (annualised) as well |

`deferral.json` and `phase_in.json` also take `rate`: `revenue_neutral` (revenue replaced divided by the weighted land base) or an explicit annual rate on land value. `alternative_rates.json` rejects `rate`, because that design always scales the revenue-neutral rate.

## `deferral.json`

A household is eligible when it has land value tax to pay and passes every enabled test. Set a test to `null` to switch it off. This includes the whole `age_or_income` test, equivalent to `DeferralEligibility(age_or_income=None)` in Python. The two yes-or-no tests, `owner_occupier` and `age_or_income.pension_age`, also switch off with `false`. Numeric thresholds accept only `null` to switch them off. With every test off, every household with tax to pay is eligible.

Switching a whole test on never adds a household. Inside `age_or_income`, though, the two parts combine by `join`: with `or`, turning on a second part widens the test and can add households; with `and` it narrows the test.

| Key | Meaning |
|---|---|
| `eligibility.owner_occupier` | Tenure is `owner_outright` or `owner_mortgage` |
| `eligibility.age_or_income.pension_age` | The household counts as pension age |
| `eligibility.age_or_income.income_below` | Gross household income, £ a year, strictly below this: income equal to it fails |
| `eligibility.age_or_income.join` | `or`: either enabled part passes; `and`: both must |
| `eligibility.tax_above_share_of_income` | First-year land value tax strictly above this share of gross household income: tax equal to it fails |
| `eligibility.land_value_floor` | Land value, £, at or above this: land value equal to it passes |
| `deferred_amount.mode` | `all` defers the whole first-year tax; `above_share_of_income` defers the part above a share of income |
| `deferred_amount.share_of_income` | The share for `above_share_of_income`; `null` uses the eligibility test's share, looked up when the design runs |
| `interest.annual_rate` | Interest charged on deferred sums |
| `interest.year_one_accrual_fraction` | Part of a year over which year-one deferred sums accrue interest: 1 if all are deferred from the first day, 0.5 if they fall due evenly through the year |

To disable the eligibility share in the supplied file, set `eligibility.tax_above_share_of_income` to `null`. Then either supply a number for `deferred_amount.share_of_income` to keep `above_share_of_income`, or change `deferred_amount.mode` to `all`.

Negative incomes count as zero in both share-of-income rules. For every eligibility threshold and the deferred excess, a value counts as equal to the threshold when the absolute difference is at most `1e-12 + 1e-12 * abs(threshold)`. This allows for rounding when weights change. A tie fails a strict test and passes the inclusive land value floor. Tax equal to the amount threshold leaves no excess to defer.

The model adds year-one interest to the deferred balance and excludes it from revenue received. Every eligible household takes up the available deferral. The rate stays at the full swap's rate, so deferral reduces first-year revenue by the total deferred.

The result gives each household's `eligible` flag, `tax_due_before_deferral`, `tax_due_now`, `amount_deferred`, `interest_year_one` and `net_change_first_year`. Weighted `totals` include `weighted_eligible_households` and `first_year_revenue_effect` (minus the total deferred).

For disclosure, the constituency aggregator builds each cell's set of distinct `source_household_id` values after applying the relevant mask.

| Group | Membership mask |
|---|---|
| All contributors | `weight > 0` |
| Eligible households | `(weight > 0) & eligible` |
| Deferring households | `(weight > 0) & (amount_deferred > 0)` |

Zero-weight rows retain their household results. Clones of a contributing household count once per group. The `internal` counts use the same masks across the whole input for cross-checks and are never published.

## `phase_in.json`

| Key | Meaning |
|---|---|
| `years` | N, the number of years to the full swap |
| `schedule` | `linear` (year t has share t / N), or a list of N shares for years 1 to N that never fall, lie between 0 and 1 and end at 1 |

In year t a household pays (1 − share) of the tax replaced plus the share of its full land value tax, so its net change is the share times its full-swap net change. Year 0 is the baseline and year N the full swap. The result holds `net_change` and `payment` with one row per year from 0 to N, and weighted `revenue` and `revenue_change` by year.

## `alternative_rates.json`

| Key | Meaning |
|---|---|
| `factors` | Multipliers on the revenue-neutral rate; 1 is the revenue-neutral swap |

The result holds, per factor, the rate, each household's land value tax and net change, weighted revenue, revenue minus the revenue replaced, and revenue relative to council tax and to all revenue replaced.
