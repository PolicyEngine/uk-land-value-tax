"""Revenue-neutral land value tax swaps and the closed-form household change.

Two scenarios replace existing taxes with a flat land value tax at the rate
that raises the same revenue:

* scenario A replaces council tax;
* scenario B replaces council tax and stamp duty land tax, which applies in
  England and Northern Ireland. Wales's land transaction tax and Scotland's
  land and buildings transaction tax stay in place.

The revenue-neutral rate is ``rate = revenue replaced / land base``, both
weighted sums over households. Council tax is counted net of council tax
reduction, because that is what households pay.

The household change follows uk-lvt-paper's closed form
(``uk_lvt/pipeline_direct.py``): the land value tax is linear in the rate,
``LVT_i = rate * L_i``, and the swap has no benefit interactions, so a
household's change in net income is the council tax it no longer pays (plus,
in scenario B, the stamp duty it no longer pays) minus ``rate * L_i``. The
simulate step compares this with full reform runs.

Everything here is plain numpy, so it is tested on synthetic arrays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import numpy as np

COUNCIL_TAX = "council_tax"
STAMP_DUTY_LAND_TAX = "stamp_duty_land_tax"

# Household array that holds each replaced tax (see the shared household
# arrays contract: council tax is net of council tax reduction, and stamp duty
# is annualised).
REPLACED_TAX_ARRAYS = {
    COUNCIL_TAX: "council_tax",
    STAMP_DUTY_LAND_TAX: "sdlt_annualised",
}

# policyengine-uk parameters that switch each replaced tax off.
ABOLITION_PARAMETERS = {
    COUNCIL_TAX: "gov.contrib.abolish_council_tax",
    STAMP_DUTY_LAND_TAX: "gov.hmrc.stamp_duty.abolish",
}
# The land value tax rate parameter that taxes each land base. The shared
# household arrays define ``land_value`` as land the household owns directly,
# which policyengine-uk calls ``household_land_value`` and taxes at
# ``household_rate``; ``land_value`` there adds land held through companies
# and is taxed at ``rate``. The reform must tax exactly the land in the
# arrays, or the closed form and the full run diverge.
LVT_RATE_PARAMETERS = {
    "household_land_value": "gov.contrib.ubi_center.land_value_tax.household_rate",
    "land_value": "gov.contrib.ubi_center.land_value_tax.rate",
}
DEFAULT_LAND_VARIABLE = "household_land_value"


@dataclass(frozen=True)
class SwapScenario:
    key: str
    id: str
    label: str
    replaces: tuple[str, ...]


SCENARIOS: dict[str, SwapScenario] = {
    "A": SwapScenario(
        key="A",
        id="lvt_replaces_council_tax",
        label="Land value tax replaces council tax",
        replaces=(COUNCIL_TAX,),
    ),
    "B": SwapScenario(
        key="B",
        id="lvt_replaces_council_tax_and_sdlt",
        label="Land value tax replaces council tax and stamp duty land tax",
        replaces=(COUNCIL_TAX, STAMP_DUTY_LAND_TAX),
    ),
}


def get_scenario(key: str) -> SwapScenario:
    """Look up a scenario by key (``A``, ``B``) or id."""
    if key in SCENARIOS:
        return SCENARIOS[key]
    for scenario in SCENARIOS.values():
        if scenario.id == key:
            return scenario
    raise KeyError(f"unknown scenario {key!r}; choose from {sorted(SCENARIOS)}")


def _as_float_array(name: str, values) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"'{name}' must be one-dimensional")
    if not np.all(np.isfinite(array)):
        raise ValueError(f"'{name}' must be finite")
    return array


def replaced_revenue(
    arrays: Mapping[str, np.ndarray], scenario: SwapScenario
) -> np.ndarray:
    """Per-household revenue from the taxes the scenario replaces, £ a year."""
    parts = [
        _as_float_array(REPLACED_TAX_ARRAYS[tax], arrays[REPLACED_TAX_ARRAYS[tax]])
        for tax in scenario.replaces
    ]
    lengths = {len(part) for part in parts}
    if len(lengths) != 1:
        raise ValueError("replaced tax arrays must have equal lengths")
    return np.sum(parts, axis=0)


def revenue_neutral_rate(replaced, land, weights) -> float:
    """Flat land value tax rate that raises the weighted replaced revenue.

    ``rate = sum(w * replaced) / sum(w * land)``. Raises ``ValueError`` when
    the weighted land base is not positive, when the weighted replaced revenue
    is negative, when weights or land values are negative, when a weighted sum
    overflows, or when the division overflows (a land base so small that no
    finite rate exists), so the rate returned is always finite and
    non-negative.
    """
    replaced = _as_float_array("replaced", replaced)
    land = _as_float_array("land", land)
    weights = _as_float_array("weights", weights)
    if not (len(replaced) == len(land) == len(weights)):
        raise ValueError("replaced, land and weights must have equal lengths")
    if np.any(weights < 0):
        raise ValueError("weights must be non-negative")
    if np.any(land < 0):
        raise ValueError("land values must be non-negative")
    # Overflow is checked just below, so numpy need not warn about it.
    with np.errstate(over="ignore"):
        revenue = float(np.dot(weights, replaced))
        land_base = float(np.dot(weights, land))
    if not (np.isfinite(revenue) and np.isfinite(land_base)):
        raise ValueError("the weighted replaced revenue and land base must be finite")
    if not land_base > 0:
        raise ValueError(f"the weighted land base must be positive, got {land_base}")
    if revenue < 0:
        raise ValueError(f"the weighted replaced revenue must be non-negative, got {revenue}")
    rate = revenue / land_base
    if not np.isfinite(rate):
        raise ValueError(
            f"no finite rate raises {revenue} on a land base of {land_base}"
        )
    return rate


def land_value_tax(land, rate: float) -> np.ndarray:
    """Land value tax per household, linear in the rate."""
    return float(rate) * _as_float_array("land", land)


def household_change(replaced, land, rate: float) -> np.ndarray:
    """Closed-form change in household net income, £ a year.

    The tax the household no longer pays minus the land value tax it now pays.
    """
    return _as_float_array("replaced", replaced) - land_value_tax(land, rate)


@dataclass(frozen=True)
class SwapResult:
    scenario: SwapScenario
    rate: float
    revenue_replaced: float
    land_base: float
    land_value_tax: np.ndarray
    net_change: np.ndarray

    def scenario_block(self, year: int) -> dict:
        """The scenario object of the published schema."""
        return {
            "id": self.scenario.id,
            "label": self.scenario.label,
            "lvt_rate": self.rate,
            "revenue_neutral": True,
            "replaces": list(self.scenario.replaces),
            "year": int(year),
        }


def revenue_neutral_swap(
    arrays: Mapping[str, np.ndarray], scenario: SwapScenario
) -> SwapResult:
    """Solve the revenue-neutral rate and every household's closed-form change."""
    weights = _as_float_array("weight", arrays["weight"])
    land = _as_float_array("land_value", arrays["land_value"])
    replaced = replaced_revenue(arrays, scenario)
    rate = revenue_neutral_rate(replaced, land, weights)
    return SwapResult(
        scenario=scenario,
        rate=rate,
        revenue_replaced=float(np.dot(weights, replaced)),
        land_base=float(np.dot(weights, land)),
        land_value_tax=land_value_tax(land, rate),
        net_change=household_change(replaced, land, rate),
    )


def reform_parameters(
    scenario: SwapScenario,
    rate: float,
    land_variable: str = DEFAULT_LAND_VARIABLE,
) -> dict[str, object]:
    """policyengine-uk parameter values that enact the swap at ``rate``.

    ``land_variable`` names the policyengine-uk variable behind the
    ``land_value`` array, so the reform taxes the same land base the rate was
    solved on.
    """
    if not (np.isfinite(rate) and rate >= 0):
        raise ValueError(f"rate must be finite and non-negative, got {rate}")
    if land_variable not in LVT_RATE_PARAMETERS:
        raise ValueError(
            f"no land value tax rate parameter for {land_variable!r}; "
            f"choose from {sorted(LVT_RATE_PARAMETERS)}"
        )
    parameters: dict[str, object] = {
        ABOLITION_PARAMETERS[tax]: True for tax in scenario.replaces
    }
    parameters[LVT_RATE_PARAMETERS[land_variable]] = float(rate)
    return parameters
