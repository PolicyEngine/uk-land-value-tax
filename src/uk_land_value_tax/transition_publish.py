"""Translate transition designs into household changes for the joint release.

Like the static component, each published .land_value_tax is a negative
change in household income. Only the national total is public.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path

import numpy as np

from .simulate import SimulationResult
from .swap import SCENARIOS
from .transition import (
    DeferralResult,
    DesignParams,
    PhaseInResult,
    params_from_dict,
    run_design,
)

TRANSITION_LEVELS = (
    "region",
    "national",
    "national_by_income",
    "national_by_income_group",
    "national_by_wealth",
    "national_by_wealth_group",
)


@dataclass(frozen=True)
class FileDesign:
    """Keep each design paired with the digest of the bytes we parsed."""

    params: DesignParams
    sha256: str


def load_transition_params(directory: Path) -> list[FileDesign]:
    """Apply a design to both swaps unless its file selects one scenario."""
    designs = []
    for path in sorted(Path(directory).glob("*.json")):
        raw = path.read_bytes()
        data = json.loads(raw)
        params = params_from_dict(data)
        digest = hashlib.sha256(raw).hexdigest()
        scenarios = [params.scenario] if "scenario" in data else [s.id for s in SCENARIOS.values()]
        for scenario in scenarios:
            designs.append(FileDesign(replace(params, scenario=scenario), digest))
    if not designs:
        raise ValueError(f"No transition parameter files in {directory}")
    return designs


def _factor_id(factor: float) -> str:
    """Use the round-trippable decimal form, without exponents or trailing zeros."""
    decimal = Decimal(str(float(factor))).normalize() if factor else Decimal(0)
    return format(decimal, "f").replace(".", "p")


@dataclass
class TransitionReforms:
    """Household changes and their additive relationships before disclosure."""

    net: dict[str, np.ndarray] = field(default_factory=dict)
    deferred: dict[str, np.ndarray] = field(default_factory=dict)
    receipts: dict[str, np.ndarray] = field(default_factory=dict)
    checks: dict[str, np.ndarray] = field(default_factory=dict)
    packages: list[tuple[str, list[str]]] = field(default_factory=list)
    aliases: dict[str, list[str]] = field(default_factory=dict)
    metadata: list[dict] = field(default_factory=list)

    def add(self, name: str, change: np.ndarray, tax: np.ndarray) -> None:
        if name in self.net:
            raise ValueError(f"Duplicate transition reform {name}")
        self.net[name] = change
        revenue = f"{name}.land_value_tax"
        self.receipts[revenue] = -tax
        # Make the national-only component the package so the layer only
        # needs the offset at that level. Net minus the pre-LVT gain is -tax.
        offset = f"{name}.reverse_pre_lvt_change"
        self.checks[offset] = -(change + tax)
        self.packages.append((revenue, [name, offset]))

    def at_level(self, level: str) -> dict[str, np.ndarray]:
        if level not in TRANSITION_LEVELS:
            return {}
        changes = {**self.net, **self.deferred}
        if level == "national":
            changes.update(self.receipts)
            changes.update(self.checks)
        return changes


def transition_reforms(
    results: Sequence[SimulationResult], params: Sequence[DesignParams | FileDesign]
) -> TransitionReforms:
    """Build reforms on the simulated household order, before the shared sort."""
    scenarios = {result.swap.scenario.id: result for result in results}
    reforms = TransitionReforms()
    for item in params:
        spec = item.params if isinstance(item, FileDesign) else item
        scenario = spec.scenario
        result = scenarios[scenario]
        arrays = result.arrays
        design = run_design(arrays, spec)
        names = []
        if isinstance(design, DeferralResult):
            kind = "deferral"
            if design.swap.rate != result.swap.rate:
                raise ValueError("Published deferral must use the static swap rate")
            name = f"{scenario}.deferral"
            amount = f"{name}.amount_deferred"
            # Preserve any modelled effects beyond the closed-form swap.
            static = arrays["reform_net_income"] - arrays["baseline_net_income"]
            reforms.add(name, static + design.amount_deferred, design.tax_due_now)
            reforms.deferred[amount] = design.amount_deferred
            reforms.packages.append((name, [amount, scenario]))
            due = f"{name}.land_value_tax"
            gross = f"{name}.gross_land_value_tax"
            reforms.checks[gross] = -design.tax_due_before_deferral
            reforms.packages.append((due, [gross, amount]))
            names.extend([name, amount, due])
        elif isinstance(design, PhaseInResult):
            kind = "phase_in"
            for year, share, change in zip(design.years, design.shares, design.net_change):
                if year == 0:
                    continue
                name = f"{scenario}.phase_in.year_{year}"
                # Phase-in payments also include the remaining original taxes.
                reforms.add(name, change, share * design.swap.land_value_tax)
                names.extend([name, f"{name}.land_value_tax"])
        else:
            kind = "alternative_rates"
            for factor, change, tax in zip(
                design.factors, design.net_change, design.land_value_tax
            ):
                name = f"{scenario}.rate_factor_{_factor_id(factor)}"
                reforms.add(name, change, tax)
                names.extend([name, f"{name}.land_value_tax"])
        reforms.aliases.setdefault(scenario, []).extend(names)
        reforms.metadata.append(
            {
                "design": kind,
                "scenario": scenario,
                "reforms": names,
                "params_sha256": item.sha256 if isinstance(item, FileDesign) else None,
            }
        )
    return reforms
