"""Run policyengine-uk on a pinned release and return household arrays.

NOT YET RUN ON REAL DATA. This module is the step that would run
policyengine-uk's baseline and the revenue-neutral reform on Microcosm UK's
local-area household data and return one array per field per household. It
is tested only against a mocked engine on synthetic households; no test or
command in this repository has run it on a real dataset, and no figure it
would produce has been published.

What it does:

1. Read the baseline household arrays of the shared contract (``weight``,
   ``constituency``, ``region``, ``source_household_id``,
   ``baseline_net_income``, ``council_tax``, ``sdlt_annualised``,
   ``land_value``, ``direct_land_value``, ``equivalised_net_income``,
   ``household_wealth``, ``household_income``, ``head_age``, ``tenure``,
   ``is_pension_age``).
2. Solve the revenue-neutral rate on those arrays (``swap``).
3. Run the reform (the replaced taxes abolished, the land value tax at that
   rate) and add ``land_value_tax`` and ``reform_net_income``: baseline net
   income plus the change in each term the swap moves.
4. Require the reform to remove the replaced terms, leave every other tax
   and benefit unchanged for every household, raise the target revenue and
   match the household closed form within tolerance.

Definitions of the fields that need one:

* ``council_tax`` sums all taxes removed by ``abolish_council_tax`` and
  subtracts all benefits it removes, even when these exceed the bill.
* ``land_value`` includes direct and company holdings by default.
  ``direct_land_value`` always holds the directly owned part.
* ``sdlt_annualised`` is residential household SDLT on the dataset's annual
  draw. Scenario B also replaces the residential part of corporate SDLT.
* ``is_pension_age`` is true when any member of the household is of state
  pension age (policyengine-uk's ``is_SP_age`` summed over the household).
  ``head_age`` gives the head's age for a head-based definition.

Geography and lineage come from Microcosm UK's household table:

* ``constituency_code_oa`` is carried through from the dataset (as in
  policyengine.py's UK geography outputs).
* ``region`` is the dataset's ``region_code_oa``, the region of the area the
  clone was placed in, when the dataset has it; Microcosm writes the pseudo
  codes ``W99999999``, ``S99999999`` and ``N99999999`` outside England, which
  map to the nation codes. This must agree with the model's ``region`` in
  both runs. Without the area column the model supplies the region.
* The source survey household is Microcosm's ``source_household_key``
  (``"{source_year}:{source_household_id}"``) when the dataset has it, so
  households from pooled survey years stay distinct. Otherwise it is the
  ``source_household_id`` column, or the id recovered from Microcosm's clone
  ids, ``household_id = source_id + clone_index * multiplier``, with the
  multiplier pinned in the release manifest; either is prefixed with
  ``source_year`` when the dataset has that column.
"""

from __future__ import annotations

import gc
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from math import fsum
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from .constituency import MODEL_REGION_CODES, REGION_NAMES, normalise_ids
from .release import VerifiedRelease
from .sdlt import check_sdlt_reform, residential_corporate_sdlt, sdlt_annualised
from .swap import (
    ABOLISH_COUNCIL_TAX,
    COUNCIL_TAX,
    DEFAULT_LAND_VARIABLE,
    STAMP_DUTY_LAND_TAX,
    SwapResult,
    SwapScenario,
    household_change,
    reform_parameters,
    replaced_revenue,
    revenue_neutral_swap,
)

NORTHERN_IRELAND_OPTIONS = ("replace_domestic_rates", "exclude")
DEFAULT_NORTHERN_IRELAND = "exclude"

CONSTITUENCY_COLUMN = "constituency_code_oa"
REGION_COLUMN = "region_code_oa"
SOURCE_KEY_COLUMN = "source_household_key"
SOURCE_ID_COLUMN = "source_household_id"
SOURCE_YEAR_COLUMN = "source_year"
CLONE_INDEX_COLUMN = "clone_index"

# Microcosm's region codes outside England are ONS pseudo codes; each of
# those nations is one region, named by its nation code.
AREA_REGION_CODES = {
    **{code: code for code in REGION_NAMES},
    "W99999999": "W92000004",
    "S99999999": "S92000003",
    "N99999999": "N92000002",
}

# Shared household array -> policyengine-uk variable.
BASELINE_VARIABLES = {
    "weight": "household_weight",
    "baseline_net_income": "household_net_income",
    "direct_land_value": "household_land_value",
    "equivalised_net_income": "equiv_household_net_income",
    "household_wealth": "total_wealth",
    "household_income": "household_gross_income",
}

TENURE_CATEGORIES = {
    "OWNED_OUTRIGHT": "owner_outright",
    "OWNED_WITH_MORTGAGE": "owner_mortgage",
    "RENT_PRIVATELY": "private_rent",
    "RENT_FROM_COUNCIL": "social_rent",
    "RENT_FROM_HA": "social_rent",
}

CLOSED_FORM_TOLERANCE_GBP = 1.0

# The parts of the engine's household net income outside its budget terms.
_OTHER_INCOME = ("household_market_income", "pension_contributions")
_TOTALS = ("household_market_income", "household_tax", "household_benefits", "household_net_income")
# The engine stores money as 32-bit floats, whose steps reach £1 at £8.4m.
# Tax, benefits and the three additions behind net income each round by at
# most half a step, in both runs: ten half steps at the largest total.
_ROUNDING_STEPS = 5


class EngineRun(Protocol):
    """One finished engine run over every household in the dataset."""

    def calculate(self, variable: str, map_to: str = "household") -> np.ndarray: ...

    def corporate_sdlt_revenues(self) -> tuple[float, float]: ...

    def council_tax_terms(self, *, abolished: bool) -> dict[str, int]:
        """Verify the expected policy and return the signed terms it removes."""
        ...

    def budget_terms(self) -> dict[str, int]:
        """Every tax (-1) and benefit (+1) that counts in household net income."""
        ...

    def household_column(self, column: str) -> np.ndarray | None:
        """A column of the dataset's household table, or None if absent."""
        ...


class Engine(Protocol):
    def run(
        self,
        dataset_path: Path,
        *,
        year: int,
        dataset_year: int,
        reform: Mapping[str, object] | None,
    ) -> EngineRun: ...


class _PolicyEngineUKRun:
    def __init__(self, simulation, year: int, household: pd.DataFrame):
        self._simulation = simulation
        self._year = year
        self._household = household

    def calculate(self, variable: str, map_to: str = "household") -> np.ndarray:
        result = self._simulation.calculate(variable, self._year, map_to=map_to)
        return np.asarray(getattr(result, "values", result))

    def corporate_sdlt_revenues(self) -> tuple[float, float]:
        parameters = self._simulation.tax_benefit_system.parameters(str(self._year))
        stats = parameters.gov.hmrc.stamp_duty.statistics
        return stats.residential.corporate.revenue, stats.non_residential.corporate.revenue

    def council_tax_terms(self, *, abolished: bool) -> dict[str, int]:
        # Raw liabilities can stay positive after abolition. Check membership
        # in the same household totals that the model's formulas use.
        programs = import_module("policyengine_uk.programs")
        parameters = self._simulation.tax_benefit_system.parameters(str(self._year))
        signs = {"tax": 1, "benefit": -1}
        active = {
            kind: set(programs.budget_variables_in_effect(kind, parameters))
            for kind in signs
        }
        terms = {}
        for term in programs.budget_programs():
            if term.dropped_when != ABOLISH_COUNCIL_TAX:
                continue
            if (term.variable in active[term.budget]) == abolished:
                raise ValueError(f"unexpected council tax term status for {term.variable}")
            terms[term.variable] = signs[term.budget]
        if not terms or bool(parameters.gov.contrib.abolish_council_tax) != abolished:
            raise ValueError("the engine's council tax policy does not match the scenario")
        return terms

    def budget_terms(self) -> dict[str, int]:
        programs = import_module("policyengine_uk.programs")
        parameters = self._simulation.tax_benefit_system.parameters(str(self._year))
        return {
            variable: sign
            for kind, sign in (("tax", -1), ("benefit", 1))
            for variable in programs.budget_variables_in_effect(kind, parameters)
        }

    def household_column(self, column: str) -> np.ndarray | None:
        if column not in self._household.columns:
            return None
        return self._household[column].to_numpy()


class PolicyEngineUKEngine:
    """policyengine-uk's Microsimulation over a local HDF5 household dataset.

    Not yet run on real data. Reads the ``person``, ``benunit`` and
    ``household`` tables the way policyengine.py's UK model does, and applies
    a reform as parameter values over the analysis year.
    """

    def __init__(self):
        self._baseline_payments: dict[tuple, np.ndarray] = {}

    def run(
        self,
        dataset_path: Path,
        *,
        year: int,
        dataset_year: int,
        reform: Mapping[str, object] | None,
    ) -> EngineRun:
        try:
            from policyengine_uk import Microsimulation
            from policyengine_uk.data import UKSingleYearDataset
        except ImportError as exc:
            raise RuntimeError(
                "Running the constituency simulation requires policyengine-uk "
                "at the version the release manifest pins."
            ) from exc

        with pd.HDFStore(Path(dataset_path), mode="r") as store:
            person = store["person"]
            benunit = store["benunit"]
            household = store["household"]
        dataset = UKSingleYearDataset(
            person=person,
            benunit=benunit,
            household=household,
            fiscal_year=dataset_year,
        )
        kwargs: dict = {"dataset": dataset}
        if reform:
            window = f"{year}-01-01.{year}-12-31"
            kwargs["reform"] = {path: {window: value} for path, value in reform.items()}
        simulation = Microsimulation(**kwargs)
        payment = "household_energy_payment"
        if payment in simulation.tax_benefit_system.variables:
            # Abolition would remove Welsh eligibility through Council Tax
            # Reduction. The one-off payment uses the original 2026–27 records.
            # Take it from the baseline run where there is one: asking the
            # reform for its baseline simulates every household again.
            key = (Path(dataset_path), year, dataset_year)
            if not reform:
                self._baseline_payments[key] = np.asarray(simulation.calculate(payment, year))
            else:
                values = self._baseline_payments.get(key)
                if values is None:
                    values = np.asarray(simulation.baseline.calculate(payment, year))
                simulation.set_input(payment, year, values)
        return _PolicyEngineUKRun(simulation, year, household)


@dataclass(frozen=True)
class SimulationResult:
    arrays: dict[str, np.ndarray]
    swap: SwapResult
    closed_form_check: dict
    land_variable: str
    northern_ireland: str

    @property
    def company_land_share(self) -> float:
        company = self.arrays["land_value"] - self.arrays["direct_land_value"]
        return fsum(self.arrays["weight"] * company) / self.swap.land_base


def source_household_ids(run: EngineRun, clone_id_multiplier: int | None) -> np.ndarray:
    """Source survey household id per household, as strings.

    Prefers Microcosm's ``source_household_key`` (``"{year}:{id}"``). Without
    it, takes the ``source_household_id`` column or recovers the id from the
    clone numbering, and prefixes ``source_year`` when the dataset has it, so
    survey households from pooled years never share an id.
    """
    columns = {}
    for name in (SOURCE_KEY_COLUMN, SOURCE_ID_COLUMN, "household_id", CLONE_INDEX_COLUMN):
        values = run.household_column(name)
        if values is not None:
            columns[name] = normalise_ids(values, name)
    if len({len(values) for values in columns.values()}) > 1:
        raise ValueError("household lineage columns must have equal lengths")
    if SOURCE_KEY_COLUMN in columns:
        return columns[SOURCE_KEY_COLUMN]
    if SOURCE_ID_COLUMN in columns:
        ids = columns[SOURCE_ID_COLUMN]
    else:
        household_id = columns.get("household_id")
        if household_id is None:
            household_id = normalise_ids(run.calculate("household_id"), "household_id")
        ids = _ids_from_clone_numbering(
            household_id, columns.get(CLONE_INDEX_COLUMN), clone_id_multiplier
        )
    years = run.household_column(SOURCE_YEAR_COLUMN)
    if years is None:
        return ids
    years = normalise_ids(years, SOURCE_YEAR_COLUMN)
    if len(years) != len(ids):
        raise ValueError(f"the dataset's '{SOURCE_YEAR_COLUMN}' column has the wrong length")
    return np.array([f"{year}:{id_}" for year, id_ in zip(years, ids)], dtype=object)


def _ids_from_clone_numbering(household_id, clone_index, clone_id_multiplier) -> np.ndarray:
    if clone_index is None:
        raise ValueError(
            f"the dataset has neither a '{SOURCE_ID_COLUMN}' nor a "
            f"'{CLONE_INDEX_COLUMN}' column, so clones cannot be traced to "
            "their survey households"
        )
    if clone_id_multiplier is None:
        raise ValueError(
            "the release manifest must pin 'clone_id_multiplier' to recover "
            "source survey household ids from clone ids"
        )
    if household_id.shape != clone_index.shape:
        raise ValueError("household_id and clone_index must have equal lengths")
    source = household_id - clone_index * clone_id_multiplier
    if np.any(source < 0) or np.any(source >= clone_id_multiplier):
        raise ValueError(
            "clone ids do not match the pinned clone_id_multiplier: a recovered "
            "source id falls outside [0, multiplier)"
        )
    return np.array([str(value) for value in source], dtype=object)


def head_ages(run: EngineRun) -> np.ndarray:
    """Age of each household's head, in household order."""
    ages = np.asarray(run.calculate("age", map_to="person"), dtype=np.float64)
    is_head = np.asarray(run.calculate("is_household_head", map_to="person"), dtype=bool)
    person_household = np.asarray(run.calculate("household_id", map_to="person"))
    household_ids = np.asarray(run.calculate("household_id"))
    heads = pd.Series(ages[is_head], index=person_household[is_head])
    if heads.index.has_duplicates:
        raise ValueError("a household has more than one head")
    by_household = heads.reindex(household_ids)
    if by_household.isna().any():
        raise ValueError("a household has no head")
    return by_household.to_numpy().astype(np.int64)


def _region_codes(values, column: str, mapping: Mapping[str, str]) -> np.ndarray:
    codes = np.array([mapping.get(v) for v in normalise_ids(values, column)], dtype=object)
    unknown = sum(code is None for code in codes)
    if unknown:
        raise ValueError(f"unknown '{column}' codes in {unknown} rows")
    return codes


def _check_regions(first, second, columns: str) -> None:
    if first.shape != second.shape:
        raise ValueError(f"{columns} have {len(first)} and {len(second)} rows")
    mismatches = np.count_nonzero(first != second)
    if mismatches:
        raise ValueError(f"{columns} disagree in {mismatches} rows")


def regions(run: EngineRun) -> np.ndarray:
    """Use the model's region and check the clone's assigned area if present."""
    model = _region_codes(run.calculate("region"), "region", MODEL_REGION_CODES)
    area_regions = run.household_column(REGION_COLUMN)
    if area_regions is not None:
        area = _region_codes(area_regions, REGION_COLUMN, AREA_REGION_CODES)
        _check_regions(model, area, f"'region' and '{REGION_COLUMN}'")
    return model


def baseline_arrays(run: EngineRun, clone_id_multiplier: int | None, land_variable: str) -> dict:
    """The shared household arrays from a finished baseline run."""
    constituency = run.household_column(CONSTITUENCY_COLUMN)
    if constituency is None:
        raise ValueError(
            f"the dataset has no '{CONSTITUENCY_COLUMN}' column; constituency "
            "runs need Microcosm UK's local-area household data"
        )
    source_ids = source_household_ids(run, clone_id_multiplier)
    # Dataset columns line up with model output by position, so check the
    # engine kept the dataset's household order.
    dataset_ids = run.household_column("household_id")
    model_ids = run.calculate("household_id")
    if dataset_ids is None:
        normalise_ids(model_ids, "household_id")
    elif not np.array_equal(dataset_ids, model_ids):
        raise ValueError("the engine's household order differs from the dataset's")
    region = regions(run)
    tenure = [
        TENURE_CATEGORIES.get(str(value), "other") for value in run.calculate("tenure_type")
    ]
    arrays = {
        name: np.asarray(run.calculate(variable), dtype=np.float64)
        for name, variable in BASELINE_VARIABLES.items()
    }
    arrays["council_tax"] = np.sum(
        [
            sign * np.asarray(run.calculate(variable), dtype=np.float64)
            for variable, sign in run.council_tax_terms(abolished=False).items()
        ],
        axis=0,
    )
    arrays.update(
        {
            "sdlt_annualised": sdlt_annualised(run),
            "constituency": normalise_ids(constituency, CONSTITUENCY_COLUMN),
            "region": region,
            "source_household_id": source_ids,
            "land_value": np.asarray(run.calculate(land_variable), dtype=np.float64),
            "head_age": head_ages(run),
            "tenure": np.array(tenure, dtype=object),
            "is_pension_age": np.asarray(run.calculate("is_SP_age"), dtype=np.float64) > 0,
        }
    )
    lengths = {len(values) for values in arrays.values()}
    if len(lengths) != 1:
        raise ValueError("engine returned household arrays of unequal length")
    return arrays


def modelled_change(baseline: EngineRun, reformed: EngineRun, moved: set[str]) -> np.ndarray:
    """Each household's net income change, added from the terms the swap moves.

    Subtracting the two net incomes would lose several pounds to 32-bit
    rounding for the largest incomes. Add the terms in double precision
    instead, and require every other term to be identical in both runs.
    """

    def values(run, variable, sign=1):
        array = np.asarray(run.calculate(variable), dtype=np.float64)
        if not np.isfinite(array).all():
            raise ValueError(f"'{variable}' must be finite")
        return sign * array

    before, after = baseline.budget_terms(), reformed.budget_terms()
    if missing := moved - {*before, *after}:
        raise ValueError(f"the engine has no budget terms {sorted(missing)}")
    change = np.zeros(len(baseline.calculate("household_id")))
    for variable in sorted({*before, *after}):
        # A term outside a run's totals counts as zero, whatever its raw value.
        old, new = (
            values(run, variable, terms[variable]) if variable in terms else np.zeros_like(change)
            for run, terms in ((baseline, before), (reformed, after))
        )
        if variable in moved:
            change += new - old
        elif not np.array_equal(old, new):
            raise ValueError(f"the reform must leave '{variable}' unchanged")
    for variable in _OTHER_INCOME:
        if not np.array_equal(values(baseline, variable), values(reformed, variable)):
            raise ValueError(f"the reform must leave '{variable}' unchanged")

    # The terms must also explain the engine's own total, up to its rounding.
    net = "household_net_income"
    totals = np.abs([values(run, name) for run in (baseline, reformed) for name in _TOTALS])
    step = np.spacing(totals.max(axis=0).astype(np.float32)).astype(np.float64)
    gap = np.abs(values(reformed, net) - values(baseline, net) - change)
    if (gap > np.maximum(CLOSED_FORM_TOLERANCE_GBP, _ROUNDING_STEPS * step)).any():
        raise ValueError("the budget terms do not add up to the change in household net income")
    return change


def closed_form_check(model_change, closed_form_change, weights) -> dict:
    """Refuse any household change outside the closed-form tolerance."""
    model = np.asarray(model_change, dtype=float)
    expected = np.asarray(closed_form_change, dtype=float)
    if model.ndim != 1 or model.shape != expected.shape or model.shape != np.shape(weights):
        raise ValueError("expected one change per household")
    gap = np.abs(model - expected)
    if not np.isfinite(gap).all():
        raise ValueError("expected one finite closed-form gap per household")
    maximum = float(gap.max(initial=0.0))
    if maximum > CLOSED_FORM_TOLERANCE_GBP:
        raise ValueError("household net income change exceeds the closed-form tolerance")
    return {
        "max_abs_gap_gbp": maximum,
        "share_households_gap_over_threshold": 0.0,
        "threshold_gbp": CLOSED_FORM_TOLERANCE_GBP,
    }


def check_swap_change(arrays: dict, swap: SwapResult) -> dict:
    """Recompute the closed form in the order of the arrays being checked."""
    expected = household_change(
        replaced_revenue(arrays, swap.scenario), arrays["land_value"], swap.rate
    )
    return closed_form_check(
        arrays["reform_net_income"] - arrays["baseline_net_income"], expected, arrays["weight"]
    )


def weighted_tenths(values, weights) -> np.ndarray:
    """Put a tie in the tenth containing the midpoint of its UK weight.

    A midpoint within 1e-12 of a boundary in relative terms goes up.
    Sort weights within ties so accumulation never follows record order.
    """
    values = np.asarray(values, dtype=float)
    weights = np.asarray(weights, dtype=float)
    if values.ndim != 1 or weights.shape != values.shape:
        raise ValueError("rank values and weights must have one entry per household")
    if not np.isfinite(values).all() or not np.isfinite(weights).all() or (weights < 0).any():
        raise ValueError("rank values and weights must be finite with non-negative weights")
    scale = weights.max(initial=0.0)
    if not scale:
        raise ValueError("ranking requires positive finite total weight")
    order = np.lexsort((weights, values))
    _, starts, inverse = np.unique(values[order], return_index=True, return_inverse=True)
    mass = np.add.reduceat(weights[order] / scale, starts)
    # Compensated summation keeps drift below the boundary tolerance
    # even for long runs of small weights following a large one.
    ends = np.empty_like(mass)
    total = correction = 0.0
    for i, weight in enumerate(map(float, mass)):
        increment = weight - correction
        end = total + increment
        correction = (end - total) - increment
        ends[i] = total = end
    boundaries = np.arange(1, 10) * (1 - 1e-12)
    midpoint = 10 * (ends - mass / 2) / total
    tenths = np.searchsorted(boundaries, midpoint, side="right") + 1
    result = np.empty(len(values), dtype=int)
    result[order] = tenths[inverse]
    return result


def simulate(
    release: VerifiedRelease,
    scenario: SwapScenario,
    *,
    year: int,
    engine: Engine | None = None,
    land_variable: str = DEFAULT_LAND_VARIABLE,
    northern_ireland: str = DEFAULT_NORTHERN_IRELAND,
) -> SimulationResult:
    """Run one scenario against a verified release. Tested on synthetic data only."""
    return simulate_scenarios(
        release, (scenario,), year=year, engine=engine, land_variable=land_variable,
        northern_ireland=northern_ireland,
    )[0]


def simulate_scenarios(
    release: VerifiedRelease,
    scenarios: tuple[SwapScenario, ...],
    *,
    year: int,
    engine: Engine | None = None,
    land_variable: str = DEFAULT_LAND_VARIABLE,
    northern_ireland: str = DEFAULT_NORTHERN_IRELAND,
) -> list[SimulationResult]:
    """Use one UK baseline for every reform and restrict both sides of each swap."""
    if northern_ireland == "replace_domestic_rates":
        raise NotImplementedError("replace_domestic_rates is not built yet")
    if northern_ireland != "exclude":
        raise ValueError("unknown Northern Ireland setting")
    engine = engine or PolicyEngineUKEngine()
    manifest = release.manifest
    run_args = {"year": year, "dataset_year": manifest.dataset_year or year}
    baseline = engine.run(release.dataset_path, **run_args, reform=None)
    uk = baseline_arrays(baseline, manifest.clone_id_multiplier, land_variable)
    # UK ranks include Northern Ireland even when the reform excludes it.
    uk["income_tenth"] = weighted_tenths(uk["equivalised_net_income"], uk["weight"])
    uk["wealth_tenth"] = weighted_tenths(uk["household_wealth"], uk["weight"])
    included = uk["region"] != MODEL_REGION_CODES["NORTHERN_IRELAND"]
    common = {name: values[included] for name, values in uk.items()}
    results = []
    for scenario in scenarios:
        arrays = common.copy()
        if STAMP_DUTY_LAND_TAX in scenario.replaces:
            arrays["residential_corporate_sdlt"] = residential_corporate_sdlt(baseline)[included]
        swap = revenue_neutral_swap(arrays, scenario)
        reformed = engine.run(
            release.dataset_path, **run_args,
            reform=reform_parameters(scenario, swap.rate, land_variable),
        )
        # Check the engine's entire run before selecting the modelled households.
        if not np.array_equal(baseline.calculate("household_id"), reformed.calculate("household_id")):
            raise ValueError("baseline and reform runs list households in different orders")
        _check_regions(uk["region"], regions(reformed), "baseline and reform 'region'")
        moved = {"LVT"}
        if COUNCIL_TAX in scenario.replaces:
            moved |= set(reformed.council_tax_terms(abolished=True))
        if STAMP_DUTY_LAND_TAX in scenario.replaces:
            check_sdlt_reform(baseline, reformed)
            moved |= {"expected_sdlt", "corporate_sdlt"}
        change = modelled_change(baseline, reformed, moved)[included]
        arrays["reform_net_income"] = arrays["baseline_net_income"] + change
        arrays["land_value_tax"] = np.asarray(reformed.calculate("LVT"), dtype=float)[included]
        swap = swap.with_modelled_revenue(arrays["weight"], arrays["land_value_tax"])
        check = check_swap_change(arrays, swap)
        results.append(SimulationResult(arrays, swap, check, land_variable, northern_ireland))
        # Free this run's arrays before the next one. The engine's objects
        # refer to each other, so only the collector can release them.
        del reformed
        gc.collect()
    return results
