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
| `rate` | `revenue_neutral` (revenue replaced divided by the weighted land base) or an explicit annual rate on land value; not used by `alternative_rates`, which always scales the revenue-neutral rate |

## `deferral.json`

A household is eligible when it has land value tax to pay and passes every enabled test. Set a test to `null` or `false` to switch it off; with every test off, every household with tax to pay is eligible.

| Key | Meaning |
|---|---|
| `eligibility.owner_occupier` | Tenure is `owner_outright` or `owner_mortgage` |
| `eligibility.age_or_income.pension_age` | The household counts as pension age |
| `eligibility.age_or_income.income_below` | Gross household income, £ a year, strictly below this |
| `eligibility.age_or_income.join` | `or`: either enabled part passes; `and`: both must |
| `eligibility.tax_above_share_of_income` | First-year land value tax strictly above this share of gross household income |
| `eligibility.land_value_floor` | Land value, £, at or above this |
| `deferred_amount.mode` | `all` defers the whole first-year tax; `above_share_of_income` defers the part above a share of income |
| `deferred_amount.share_of_income` | The share for `above_share_of_income`; `null` uses the eligibility test's share |
| `interest.annual_rate` | Interest charged on deferred sums |
| `interest.year_one_accrual_fraction` | Part of a year over which year-one deferred sums accrue interest: 1 if all are deferred from the first day, 0.5 if they fall due evenly through the year |

Negative incomes count as zero in both share-of-income rules. Interest is recorded for year one only and adds to the deferred balance; it is not revenue received. Every eligible household is treated as taking up deferral; no take-up rate is modelled. The rate stays at the full swap's rate, so deferral lowers first-year revenue rather than raising the rate.

The result holds, per household, `eligible`, `tax_due_before_deferral`, `tax_due_now`, `amount_deferred`, `interest_year_one` and `net_change_first_year`; weighted `totals`, including `weighted_eligible_households` and `first_year_revenue_effect` (minus the total deferred); and an `internal` dict of distinct survey household counts for the disclosure pass, which is never published.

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
