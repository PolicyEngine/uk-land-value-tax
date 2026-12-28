# Transition design parameters

Each JSON file here drives one transition design in `src/uk_land_value_tax/transition.py`. All parameters are illustrative. Copy a file and change its values to compare designs.

Run a single file on the household arrays from the simulate step.

```python
from uk_land_value_tax.transition import run_from_file

result = run_from_file(households, "params/transition/deferral.json")
```

A call to `run_from_file` uses `council_tax_swap` unless the file names another `scenario`. The loader rejects unknown keys.

Both swaps use `land_value`, which includes land held directly and the household's share of company land. By default the simulate step excludes Northern Ireland. If it replaces domestic rates there instead, it supplies them as `domestic_rates`, and every design counts them with council tax. It supplies `sdlt_annualised` for households' own residential stamp duty land tax and `residential_corporate_sdlt` for their share of the residential tax paid by companies in the second swap. Both swaps leave non-residential stamp duty land tax and the Scottish and Welsh transaction taxes in place.

To publish deferral, pass this folder to `publish --transition-params`. The folder must hold exactly one deferral file, and it must be the tax share test under `council_tax_swap` at the revenue-neutral rate. The command refuses any other design. The other files in the folder are checked but not published.

## The D13 proposal

D13 in issue 20 is a proposal, not a decision. It has two tests: someone in the household is over State Pension age, or the tax on the home is above 10% of net income. Both files below use one rule for the amount: an owner-occupier may defer the part of the tax on the main home above 10% of household net income.

| File | Test | Use |
|---|---|---|
| `deferral.json` | Tax on the home above 10% of net income | Can be published |
| `d13_pension_age/deferral.json` | State Pension age | Internal comparison only |

With one amount rule, a household over State Pension age that defers anything also passes the tax share test. So "either test" defers the same total as the tax share test, and "both tests" the same as the pension age test. Only the numbers eligible differ. `publish` compares all four in its internal file.

- **Net income** is `baseline_net_income`, before the reform, plus `main_home_sdlt_in_income`, the stamp duty on a main home bought this year. That is a one-off cost which policyengine-uk takes off net income. The tax Wales and Scotland charge buyers, and any on a second home, stay off. Net income after it already has the land value tax taken off, so testing the tax against it would count the tax twice. Baseline net income is after council tax, which the swap abolishes, so a few more households pass than if it were added back.
- **Net income of zero or less** counts as zero. All the tax on the main home can then be deferred, whatever the household's savings. The internal file counts these households separately.
- **The main home** is `supplied_home_land`, the land value the dataset supplies for it. Company land, second homes and other land never count, in the test or in the amount.
- **Homes without a supplied value can't defer.** The model then uses one regional land share for all the household's property. That is an estimate for the region, not for the home, so deferral doesn't use it. Scotland's homes are expected to have none. That leaves its deferral at zero and understates Great Britain's.
- **Repayment on sale or death** isn't modelled. Results cover the first year only.
- **The whole swap happens at once.** Deferral can't be combined with phase-in. In the first year of a five-year phase-in only a fifth of the tax would be due, so far fewer households would pass a 10% test.

## Keys every file shares

| Key | Meaning |
|---|---|
| `design` | `deferral`, `phase_in` or `alternative_rates` |
| `illustrative` | `true` while the values are placeholders |
| `description` | Plain-English summary of the design |
| `scenario` | `council_tax_swap` replaces council tax net of council tax reduction. `council_tax_sdlt_swap` also replaces residential stamp duty land tax. |

`deferral.json` and `phase_in.json` also accept `rate`. Use `revenue_neutral` (revenue replaced divided by the weighted land base) or an explicit annual rate on land value. Published deferral uses the static swap's rate so that adding the deferred amount to the static net change gives the cash saving in year one. `alternative_rates.json` rejects `rate` because that design always scales the revenue-neutral rate.

## `deferral.json`

A household is eligible when it owes tax on its main home and passes every enabled test. It may still have nothing to defer. The required `supplied_home_land` array must lie between zero and `direct_land_value`, and that between zero and `land_value`. The model clips rounding at these bounds, including the engine's 32-bit rounding of direct land, and rejects values further outside.

Set a test to `null` to switch it off. This includes the whole `age_or_income` test, equivalent to `DeferralEligibility(age_or_income=None)` in Python. The two yes-or-no tests, `owner_occupier` and `age_or_income.pension_age`, also switch off with `false`. Numeric thresholds accept only `null` to switch them off.

Switching a whole test on never adds a household. Within `age_or_income`, enabling a second part widens the test under `or` and narrows it under `and`.

| Key | Meaning |
|---|---|
| `eligibility.owner_occupier` | Tenure is `owner_outright` or `owner_mortgage` |
| `eligibility.age_or_income.pension_age` | The household counts as pension age |
| `eligibility.age_or_income.income_below` | Annual household net income must be strictly below this threshold |
| `eligibility.age_or_income.join` | `or` accepts either enabled part. `and` requires both if both are enabled. |
| `eligibility.tax_above_share_of_income` | First-year land value tax on the main home must exceed this share of household net income |
| `eligibility.land_value_floor` | `supplied_home_land` must meet or exceed this floor |
| `deferred_amount.mode` | `all` defers the tax on the main home. `above_share_of_income` defers the part of it above a share of net income. |
| `deferred_amount.share_of_income` | The share for `above_share_of_income`. Set it to `null` to use the eligibility test's share when the design runs. |
| `interest.annual_rate` | Interest charged on deferred sums |
| `interest.year_one_accrual_fraction` | Part of the year over which deferred sums accrue interest |

To disable the eligibility share in the supplied file, set `eligibility.tax_above_share_of_income` to `null`. Then either supply a number for `deferred_amount.share_of_income` to keep `above_share_of_income`, or change `deferred_amount.mode` to `all`.

Negative incomes count as zero in both share-of-income rules. For every eligibility threshold and the deferred excess, a value counts as equal to the threshold when the absolute difference is at most `1e-12 + 1e-12 * abs(threshold)`. This allows for rounding when weights change. A tie fails a strict test and passes the inclusive land value floor. Tax equal to the amount threshold leaves no excess to defer.

The model adds year-one interest to the deferred balance and excludes it from revenue received. Every eligible household takes up the available deferral. The rate stays at the full swap's rate, so deferral reduces first-year revenue by the total deferred.

The result gives each household's `eligible` flag, `tax_due_before_deferral`, `tax_due_now`, `amount_deferred`, `interest_year_one` and `net_change_first_year`, which is the cash saving in year one (above zero means paying less than before the swap). Weighted `totals` include `weighted_eligible_households` and `first_year_revenue_effect` (minus the total deferred).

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
