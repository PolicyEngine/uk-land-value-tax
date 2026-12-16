"""Translate transition designs into household changes for the joint release."""

from __future__ import annotations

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


def load_transition_params(directory: Path) -> list[DesignParams]:
    """Apply a design to both swaps unless its file selects one scenario."""
    designs = []
    for path in sorted(Path(directory).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        params = params_from_dict(data)
        if "scenario" in data:
            designs.append(params)
        else:
            designs.extend(replace(params, scenario=s.id) for s in SCENARIOS.values())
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

    def add(self, name: str, change: np.ndarray, tax: np.ndarray) -> None:
        if name in self.net:
            raise ValueError(f"Duplicate transition reform {name}")
        self.net[name] = change
        revenue = f"{name}.land_value_tax"
        self.receipts[revenue] = tax
        # A reader can subtract receipts from the change before LVT.
        # This package exists only at the level where we publish receipts.
        gross = f"{name}.before_land_value_tax"
        self.checks[gross] = change + tax
        self.packages.append((gross, [revenue, name]))

    def at_level(self, level: str) -> dict[str, np.ndarray]:
        if level not in TRANSITION_LEVELS:
            return {}
        changes = {**self.net, **self.deferred}
        if level == "national":
            changes.update(self.receipts)
            changes.update(self.checks)
        return changes


def transition_reforms(
    results: Sequence[SimulationResult], params: Sequence[DesignParams]
) -> TransitionReforms:
    """Build reforms on the simulated household order, before the shared sort."""
    scenarios = {result.swap.scenario.id: result for result in results}
    reforms = TransitionReforms()
    for spec in params:
        scenario = spec.scenario
        result = scenarios[scenario]
        arrays = result.arrays
        design = run_design(arrays, spec)
        tax_aliases = reforms.aliases.setdefault("land_value_tax", [])
        net_aliases = reforms.aliases.setdefault(scenario, [])
        if isinstance(design, DeferralResult):
            if design.swap.rate != result.swap.rate:
                raise ValueError("Published deferral must use the static swap rate")
            name = f"{scenario}.deferral"
            amount = f"{name}.amount_deferred"
            # Preserve any modelled effects beyond the closed-form swap.
            static = arrays["reform_net_income"] - arrays["baseline_net_income"]
            reforms.add(name, static + design.amount_deferred, design.tax_due_now)
            reforms.deferred[amount] = design.amount_deferred
            reforms.packages.append((name, [amount, scenario]))
            # Gross LVT can also reveal the deferred part by subtraction.
            gross = f"{name}.gross_land_value_tax"
            due = f"{name}.land_value_tax"
            reforms.checks[gross] = design.tax_due_before_deferral
            reforms.packages.append((gross, [due, amount]))
            tax_aliases.append(gross)
            reforms.aliases[amount] = [due]
        elif isinstance(design, PhaseInResult):
            for year, share, change in zip(design.years, design.shares, design.net_change):
                name = f"{scenario}.phase_in.year_{year}"
                # Phase-in payments also include the remaining original taxes.
                reforms.add(name, change, share * design.swap.land_value_tax)
                if share:
                    tax_aliases.append(f"{name}.land_value_tax")
                    if design.swap.rate == result.swap.rate:
                        net_aliases.append(name)
        else:
            for factor, change, tax in zip(
                design.factors, design.net_change, design.land_value_tax
            ):
                name = f"{scenario}.rate_factor_{_factor_id(factor)}"
                reforms.add(name, change, tax)
                if factor:
                    tax_aliases.append(f"{name}.land_value_tax")
                if factor == 1:
                    net_aliases.append(name)
    return reforms
