"""Residential stamp duty land tax in the UK model, for scenario B."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from math import fsum
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .simulate import EngineRun


_STAMP_DUTY = "gov.hmrc.stamp_duty"
_RESIDENTIAL_SCALES = {
    "purchase.main.first.rate": 2,
    "purchase.main.subsequent": 6,  # Include the inactive historical bracket.
    "purchase.additional.rate": 5,
    "rent": 2,
}
_RESIDENTIAL = (
    "sdlt_on_residential_property_transactions",
    "sdlt_on_residential_property_rent",
)
_NON_RESIDENTIAL = (
    "sdlt_on_non_residential_property_transactions",
    "sdlt_on_non_residential_property_rent",
)

# The taxes in household net income that include residential SDLT, and how many
# 32-bit steps of each the engine's rounding can move the residential part. It
# adds the first from four charges in three sums, with one sum left after the
# reform, each out by up to half a step. The second is a shareholding times a
# rounded revenue, so it is out by up to one and a half steps in both runs.
SDLT_TERMS = {"expected_sdlt": 2, "corporate_sdlt": 3}

# What a swap of residential SDLT must leave as it was for every household.
SDLT_UNCHANGED = ("sdlt_liable", *_NON_RESIDENTIAL, "shareholding")

# How a swap measures SDLT on main homes. "annualised" charges each owner the
# tax on their home times their yearly chance of buying it. "drawn" charges the
# households the dataset marks as this year's buyers the whole tax.
SDLT_METHODS = ("annualised", "drawn")
DEFAULT_SDLT_METHOD = "annualised"
_ANNUALISED = "annualised_main_residence_sdlt"
_CHANCE = "main_residence_purchase_probability"
_FIRST_SHARE = "main_residence_first_purchase_share"
_USE_DRAWN = "choose the 'drawn' method to charge this year's drawn buyers instead"

# Microcosm gives a chance to every owner with a home worth £40,000 or more, so
# most owners must have one.
MIN_OWNERS_WITH_CHANCE = 0.5
# The two totals estimate the same tax, so they should be of similar size. How far
# apart they are on real data hasn't been measured. This wide range is a choice,
# meant to catch unusable chances, not to judge how accurate the total is.
ANNUALISED_TO_DRAWN_RANGE = (0.5, 2.0)

# The engine stores intermediate charges as floats and adds purchases and
# leases separately. Allow for float32 rounding when regrouping by property.
_RTOL = 4 * np.finfo(np.float32).eps


def residential_sdlt_parameters() -> dict[str, float]:
    """Set every residential bracket rate and corporate receipt to zero.

    The engine adapter applies these values for the analysis year only.
    """
    parameters = {
        f"{_STAMP_DUTY}.residential.{scale}[{index}].rate": 0.0
        for scale, count in _RESIDENTIAL_SCALES.items()
        for index in range(count)
    }
    parameters[f"{_STAMP_DUTY}.statistics.residential.corporate.revenue"] = 0.0
    return parameters


def household_values(run: EngineRun, variable: str, shape=None) -> np.ndarray:
    """One finite 64-bit value per household."""
    values = np.asarray(run.calculate(variable), dtype=np.float64)
    if values.ndim != 1 or (shape is not None and values.shape != shape):
        raise ValueError(f"'{variable}' must have one entry per household")
    if not np.all(np.isfinite(values)):
        raise ValueError(f"'{variable}' must be finite")
    return values


def drawn_residential_sdlt(run: EngineRun) -> np.ndarray:
    """Households' own residential SDLT, as the engine charges it.

    Main homes are charged on the dataset's draw of this year's buyers. The
    engine applies sdlt_liable to the total, leaving raw charges even in
    countries where SDLT does not apply. Sum the masked residential charges
    directly to avoid subtracting two potentially large, rounded amounts.
    """
    expected = household_values(run, "expected_sdlt")
    shape = expected.shape
    if not np.array_equal(expected, household_values(run, "stamp_duty_land_tax", shape)):
        raise ValueError("expected_sdlt must equal unscaled household stamp_duty_land_tax")
    liable = household_values(run, "sdlt_liable", shape)
    if not np.isin(liable, (0, 1)).all():
        raise ValueError("sdlt_liable must be a household indicator")
    residential = liable * sum(household_values(run, name, shape) for name in _RESIDENTIAL)
    remaining = liable * sum(household_values(run, name, shape) for name in _NON_RESIDENTIAL)
    if not np.allclose(expected, residential + remaining, rtol=_RTOL, atol=0):
        raise ValueError("expected_sdlt must equal the household's liable SDLT components")
    return residential


def check_drawn_buyers(price, value, bought, not_owners=None) -> None:
    """A main home ``bought`` this year must be bought at its value.

    None of ``not_owners`` may be a buyer. Only the annualised method needs that.
    """
    if (price != value)[bought].any():
        raise ValueError(
            "the price of a main home bought this year must be its value, or its stamp "
            "duty can't be told apart from a second home's"
        )
    if not_owners is not None and (bought & not_owners).any():
        raise ValueError(
            "a household drawn as a buyer of its main home isn't an owner, so it "
            "would lose the drawn charge without an annualised one"
        )


def drawn_main_home_sdlt(run: EngineRun, not_owners: np.ndarray | None = None) -> np.ndarray:
    """The main-home part of the engine's residential purchase charge.

    The engine reports main and additional homes as one amount, but it also
    reports what each home would be charged if bought at its value. That is the
    drawn charge where the household paid that price. What is left must belong
    to an additional home. It stops if one of ``not_owners`` was drawn as a
    buyer, which only the annualised method needs.
    """
    price = household_values(run, "main_residential_property_purchased")
    liable = household_values(run, "sdlt_liable") != 0
    bought = liable & (price > 0)
    check_drawn_buyers(price, household_values(run, "main_residence_value"), bought, not_owners)
    first = household_values(run, "main_residential_property_purchased_is_first_home") != 0
    main = bought * np.where(
        first,
        household_values(run, "main_residence_sdlt_if_first_purchase"),
        household_values(run, "main_residence_sdlt_if_other_purchase"),
    )
    additional = liable * household_values(run, _RESIDENTIAL[0]) - main
    bought_another = household_values(run, "additional_residential_property_purchased") > 0
    if (additional < 0).any() or additional[~bought_another].any():
        raise ValueError("residential purchase SDLT doesn't split into main and additional homes")
    return main


def share_with_chance(run: EngineRun, covered: np.ndarray) -> float:
    """Share of owners with a chance of buying their home, once the inputs look usable.

    ``covered`` is the weight of each owner in the swap where stamp duty applies,
    and zero for everyone else.
    """
    names = (_CHANCE, _FIRST_SHARE)
    # The engine reads a column the dataset lacks as zero.
    if missing := [name for name in names if run.household_column(name) is None]:
        raise ValueError(
            f"annualised stamp duty needs {' and '.join(map(repr, missing))}, "
            f"which the dataset lacks; {_USE_DRAWN}"
        )
    for name in names:
        values = household_values(run, name, covered.shape)
        if ((values < 0) | (values > 1)).any():
            raise ValueError(f"'{name}' must be between 0 and 1")
    if not covered.any():
        raise ValueError(
            f"no owner in the swap lives where stamp duty applies, so there is no "
            f"main-home charge to annualise; {_USE_DRAWN}"
        )
    return covered[household_values(run, _CHANCE) > 0].sum() / covered.sum()


@dataclass(frozen=True)
class MainHomeSDLT:
    """Main-home SDLT per household, and its weighted totals in the swap.

    The drawn total can rest on few buyers, so keep the totals internal.
    """

    drawn: np.ndarray
    annualised: np.ndarray
    totals: dict[str, float]


def main_home_sdlt(
    run: EngineRun, owners: np.ndarray, included: np.ndarray, weights: np.ndarray,
    *, allow_gap: bool = False,
) -> MainHomeSDLT:
    """Drawn and annualised SDLT on main homes, once the inputs look usable.

    ``owners`` marks owner households and ``included`` those the swap covers.
    Only owners are charged. ``allow_gap`` accepts totals further apart than
    ``ANNUALISED_TO_DRAWN_RANGE``.
    """
    liable = household_values(run, "sdlt_liable", owners.shape) != 0
    covered = weights * (owners & included & liable)
    with_chance = share_with_chance(run, covered)
    if with_chance < MIN_OWNERS_WITH_CHANCE:
        raise ValueError(
            f"'{_CHANCE}' is above zero for only {with_chance:.1%} of owners where stamp "
            f"duty applies, and at least {MIN_OWNERS_WITH_CHANCE:.0%} must have one; {_USE_DRAWN}"
        )
    drawn = drawn_main_home_sdlt(run, included & ~owners)
    annualised = owners * household_values(run, _ANNUALISED, owners.shape)
    totals = {"annualised": fsum(covered * annualised), "drawn": fsum(covered * drawn)}
    if totals["drawn"] == 0:
        warnings.warn(
            "no owner was drawn as a buyer who pays stamp duty, so the annualised total "
            "can't be compared with the drawn one",
            stacklevel=2,
        )
    else:
        low, high = ANNUALISED_TO_DRAWN_RANGE
        ratio = totals["annualised"] / totals["drawn"]
        if not (allow_gap or low <= ratio <= high):
            raise ValueError(
                f"annualised stamp duty on main homes is {ratio:.2g} times the drawn charge, "
                f"outside {low} to {high}; check the purchase chances, or allow the gap "
                "with --allow-sdlt-gap"
            )
    return MainHomeSDLT(drawn, annualised, totals)


def residential_corporate_sdlt(run: EngineRun) -> np.ndarray:
    """Split corporate_sdlt with the model's own allocation and revenue series."""
    residential, remaining = run.corporate_sdlt_revenues()
    shares = household_values(run, "shareholding")
    total = household_values(run, "corporate_sdlt", shares.shape)
    if not np.allclose(total, shares * (residential + remaining), rtol=_RTOL, atol=0):
        raise ValueError("corporate_sdlt must match both corporate series by shareholding")
    return shares * residential


def check_sdlt_reform(baseline: EngineRun, reformed: EngineRun, method: str) -> None:
    """Check every household's residential and non-residential charges."""
    shape = household_values(baseline, "sdlt_liable").shape
    zeroed = (*_RESIDENTIAL, _ANNUALISED) if method == "annualised" else _RESIDENTIAL
    for variable in zeroed:
        if np.any(household_values(reformed, variable, shape) != 0):
            raise ValueError(f"the reform must zero '{variable}' for every household")
    for variable in SDLT_UNCHANGED:
        before = household_values(baseline, variable, shape)
        if not np.array_equal(before, household_values(reformed, variable, shape)):
            raise ValueError(f"the reform must leave '{variable}' unchanged")
    residential, remaining = reformed.corporate_sdlt_revenues()
    if residential != 0 or remaining != baseline.corporate_sdlt_revenues()[1]:
        raise ValueError("the reform must zero only residential corporate SDLT revenue")
    # Check both totals against the surviving non-residential charges, too.
    drawn_residential_sdlt(reformed)
    residential_corporate_sdlt(reformed)
