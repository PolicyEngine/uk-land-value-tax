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
   ``baseline_net_income``, ``council_tax`` net of council tax reduction,
   ``sdlt_annualised``, ``land_value``, ``household_income``, ``head_age``,
   ``tenure``, ``is_pension_age``).
2. Solve the revenue-neutral rate on those arrays (``swap``).
3. Run the reform (the replaced taxes abolished, the land value tax at that
   rate) and add ``reform_net_income`` and ``land_value_tax``.
4. Compare each household's modelled change with the closed form and report
   the largest gap, which should be float rounding only.

Geography and lineage come from Microcosm UK's household table:
``constituency_code_oa`` is carried through from the dataset (as in
policyengine.py's UK geography outputs), and the source survey household is
either an explicit ``source_household_id`` column or recovered from
Microcosm's clone ids, ``household_id = source_id + clone_index * multiplier``,
with the multiplier pinned in the release manifest.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Protocol

import numpy as np
import pandas as pd

from .constituency import MODEL_REGION_CODES
from .release import VerifiedRelease
from .swap import (
    DEFAULT_LAND_VARIABLE,
    SwapResult,
    SwapScenario,
    reform_parameters,
    revenue_neutral_swap,
)

CONSTITUENCY_COLUMN = "constituency_code_oa"
SOURCE_ID_COLUMN = "source_household_id"
CLONE_INDEX_COLUMN = "clone_index"

# Shared household array -> policyengine-uk household variable.
BASELINE_VARIABLES = {
    "weight": "household_weight",
    "baseline_net_income": "household_net_income",
    "council_tax": "council_tax_less_benefit",
    "sdlt_annualised": "expected_sdlt",
    "household_income": "household_gross_income",
}

TENURE_CATEGORIES = {
    "OWNED_OUTRIGHT": "owner_outright",
    "OWNED_WITH_MORTGAGE": "owner_mortgage",
    "RENT_PRIVATELY": "private_rent",
    "RENT_FROM_COUNCIL": "social_rent",
    "RENT_FROM_HA": "social_rent",
}

# Closed-form gaps above this are reported, not refused: the tables use the
# modelled reform income either way.
REPORTING_THRESHOLD_GBP = 1.0


class EngineRun(Protocol):
    """One finished engine run over every household in the dataset."""

    def calculate(self, variable: str, map_to: str = "household") -> np.ndarray: ...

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
        return _PolicyEngineUKRun(Microsimulation(**kwargs), year, household)


@dataclass(frozen=True)
class SimulationResult:
    arrays: dict[str, np.ndarray]
    swap: SwapResult
    closed_form_check: dict


def source_household_ids(run: EngineRun, clone_id_multiplier: int | None) -> np.ndarray:
    """Source survey household id per household, as strings."""
    explicit = run.household_column(SOURCE_ID_COLUMN)
    if explicit is not None:
        return np.array([str(value) for value in explicit], dtype=object)
    clone_index = run.household_column(CLONE_INDEX_COLUMN)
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
    household_id = run.household_column("household_id")
    if household_id is None:
        household_id = run.calculate("household_id")
    household_id = np.asarray(household_id, dtype=np.int64)
    clone_index = np.asarray(clone_index, dtype=np.int64)
    source = household_id - clone_index * np.int64(clone_id_multiplier)
    if np.any(clone_index < 0) or np.any(source < 0) or np.any(source >= clone_id_multiplier):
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


def baseline_arrays(run: EngineRun, clone_id_multiplier: int | None, land_variable: str) -> dict:
    """The shared household arrays from a finished baseline run."""
    constituency = run.household_column(CONSTITUENCY_COLUMN)
    if constituency is None:
        raise ValueError(
            f"the dataset has no '{CONSTITUENCY_COLUMN}' column; constituency "
            "runs need Microcosm UK's local-area household data"
        )
    # Dataset columns line up with model output by position, so check the
    # engine kept the dataset's household order.
    dataset_ids = run.household_column("household_id")
    if dataset_ids is not None and not np.array_equal(
        np.asarray(dataset_ids), np.asarray(run.calculate("household_id"))
    ):
        raise ValueError("the engine's household order differs from the dataset's")
    model_regions = [str(value) for value in run.calculate("region")]
    unknown = sorted(set(model_regions) - set(MODEL_REGION_CODES))
    if unknown:
        raise ValueError(f"unknown policyengine-uk regions: {unknown}")
    tenure = [
        TENURE_CATEGORIES.get(str(value), "other") for value in run.calculate("tenure_type")
    ]
    arrays = {
        name: np.asarray(run.calculate(variable), dtype=np.float64)
        for name, variable in BASELINE_VARIABLES.items()
    }
    arrays.update(
        {
            "constituency": np.array([str(code) for code in constituency], dtype=object),
            "region": np.array([MODEL_REGION_CODES[r] for r in model_regions], dtype=object),
            "source_household_id": source_household_ids(run, clone_id_multiplier),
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


def closed_form_check(model_change, closed_form_change, weights) -> dict:
    """How far the modelled change is from the closed form, per household."""
    gap = np.abs(np.asarray(model_change) - np.asarray(closed_form_change))
    total_weight = float(np.sum(weights))
    over = gap > REPORTING_THRESHOLD_GBP
    return {
        "max_abs_gap_gbp": float(gap.max()) if gap.size else 0.0,
        "share_households_gap_over_threshold": (
            float(np.dot(weights, over)) / total_weight if total_weight > 0 else 0.0
        ),
        "threshold_gbp": REPORTING_THRESHOLD_GBP,
    }


def simulate(
    release: VerifiedRelease,
    scenario: SwapScenario,
    *,
    year: int,
    engine: Engine | None = None,
    land_variable: str = DEFAULT_LAND_VARIABLE,
) -> SimulationResult:
    """Run the baseline and the revenue-neutral reform; return household arrays.

    Not yet run on real data. ``release`` must come from ``release.verify``.
    The returned arrays hold every field of the shared household arrays plus
    ``reform_net_income`` and ``land_value_tax``, ready for
    ``constituency.build_tables_and_cells``.
    """
    engine = engine or PolicyEngineUKEngine()
    manifest = release.manifest
    dataset_year = manifest.dataset_year or year

    baseline = engine.run(
        release.dataset_path, year=year, dataset_year=dataset_year, reform=None
    )
    arrays = baseline_arrays(baseline, manifest.clone_id_multiplier, land_variable)
    swap_result = revenue_neutral_swap(arrays, scenario)

    reformed = engine.run(
        release.dataset_path,
        year=year,
        dataset_year=dataset_year,
        reform=reform_parameters(scenario, swap_result.rate, land_variable),
    )
    if not np.array_equal(
        np.asarray(baseline.calculate("household_id")),
        np.asarray(reformed.calculate("household_id")),
    ):
        raise ValueError("baseline and reform runs list households in different orders")
    arrays["reform_net_income"] = np.asarray(
        reformed.calculate("household_net_income"), dtype=np.float64
    )
    arrays["land_value_tax"] = np.asarray(reformed.calculate("LVT"), dtype=np.float64)

    check = closed_form_check(
        arrays["reform_net_income"] - arrays["baseline_net_income"],
        swap_result.net_change,
        arrays["weight"],
    )
    return SimulationResult(arrays=arrays, swap=swap_result, closed_form_check=check)
