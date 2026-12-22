"""Residential stamp duty land tax in the UK model, for scenario B."""

from __future__ import annotations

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


def sdlt_annualised(run: EngineRun) -> np.ndarray:
    """Households' own residential SDLT using the dataset's annual buyer draw.

    Replace this input when Microcosm supplies the probability-weighted charge.
    The engine applies sdlt_liable to the total, leaving raw charges even in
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


def residential_corporate_sdlt(run: EngineRun) -> np.ndarray:
    """Split corporate_sdlt with the model's own allocation and revenue series."""
    residential, remaining = run.corporate_sdlt_revenues()
    shares = household_values(run, "shareholding")
    total = household_values(run, "corporate_sdlt", shares.shape)
    if not np.allclose(total, shares * (residential + remaining), rtol=_RTOL, atol=0):
        raise ValueError("corporate_sdlt must match both corporate series by shareholding")
    return shares * residential


def check_sdlt_reform(baseline: EngineRun, reformed: EngineRun) -> None:
    """Check every household's residential and non-residential charges."""
    shape = household_values(baseline, "sdlt_liable").shape
    for variable in _RESIDENTIAL:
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
    sdlt_annualised(reformed)
    residential_corporate_sdlt(reformed)
