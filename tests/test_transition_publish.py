"""Illustrative synthetic releases with transition designs."""

import json

import numpy as np
import pandas as pd
import pytest

disclosure = pytest.importorskip("policyengine.disclosure")

from test_publish import write_synthetic

from uk_land_value_tax.publish import GROUP_OUTCOMES, OUTCOMES, A, B, _estimates
from uk_land_value_tax.release import sha256_of
from uk_land_value_tax.release_checks import resolve
from uk_land_value_tax.simulate import SimulationResult
from uk_land_value_tax.swap import SCENARIOS, revenue_neutral_swap
from uk_land_value_tax.transition import (
    DEFAULT_PARAMS_DIR,
    AlternativeRatesParams,
    DeferralParams,
    PhaseInParams,
)
from uk_land_value_tax.transition_publish import (
    load_transition_params,
    transition_reforms,
)


def synthetic_designs(*, thin=False):
    """In the thin case, deferral leaves only five households with a change."""
    n = 20 if thin else 240
    i = np.arange(n)
    first = i < 15 if thin else i % 3 == 0
    common = {
        "source_household_id": np.array([f"synthetic-{x}" for x in i]),
        "weight": np.full(n, 5.0),
        "constituency": np.where(i < 120, "E14000001", "E14000002"),
        "region": np.where(i < 120, "E12000007", "E12000008"),
        "income_tenth": 1 + i // 24,
        "wealth_tenth": np.ones(n, int) if thin else 1 + (i // 6) % 10,
        "baseline_net_income": np.full(n, 20_000.0),
        "household_income": np.full(n, 25_000.0),
        "tenure": np.full(n, "owner_outright"),
        "is_pension_age": np.ones(n, bool),
        "council_tax": np.where(first, 80.0, 160.0) if thin else np.where(first, 60.0, 120.0),
        "sdlt_annualised": np.full(n, 15.0),
        "land_value": np.full(n, 1000.0),
        "direct_land_value": np.where(first, 200.0, 0.0) if thin else (i % 2) * 500.0,
    }
    results = []
    for scenario in SCENARIOS.values():
        arrays = common.copy()
        if scenario.id == B:
            arrays["residential_corporate_sdlt"] = np.full(n, 5.0)
        swap = revenue_neutral_swap(arrays, scenario)
        arrays["land_value_tax"] = swap.land_value_tax
        arrays["reform_net_income"] = arrays["baseline_net_income"] + swap.net_change
        swap = swap.with_modelled_revenue(arrays["weight"], swap.land_value_tax)
        results.append(SimulationResult(arrays, swap, {}, "land_value", "exclude"))
    return results


def test_designs_are_published_only_at_the_requested_levels(tmp_path):
    params = [
        design
        for scenario in (A, B)
        for design in (
            DeferralParams(scenario=scenario),
            PhaseInParams(scenario=scenario, years=2),
            AlternativeRatesParams(scenario=scenario, factors=(0.75, 1)),
        )
    ]
    results = synthetic_designs()
    plain = write_synthetic(tmp_path / "plain", results)
    paths = write_synthetic(tmp_path / "joint", results, transition_params=params)
    assert paths["results"].read_bytes() == plain["results"].read_bytes()
    assert paths["transitions"].name == "transitions.csv"
    assert disclosure.validate_public(paths["results"]) == []
    assert disclosure.validate_public(paths["transitions"]) == []
    frame = pd.read_csv(paths["results"])
    extra = pd.read_csv(paths["transitions"])
    meta = json.loads(paths["meta"].read_text())
    assert meta.pop("transitions_sha256") == sha256_of(paths["transitions"])
    designs = meta.pop("transitions")
    assert meta == json.loads(plain["meta"].read_text())
    assert {(d["scenario"], d["design"]) for d in designs} == {
        (scenario, design)
        for scenario in (A, B)
        for design in ("deferral", "phase_in", "alternative_rates")
    }
    assert all(d["params_sha256"] is None for d in designs)
    assert {name for d in designs for name in d["reforms"]} == set(extra.reform)
    levels = {
        "region",
        "national",
        "national_by_income",
        "national_by_wealth",
        "national_by_income_group",
        "national_by_wealth_group",
    }
    expected = {}
    for scenario in (A, B):
        names = [
            f"{scenario}.deferral",
            f"{scenario}.rate_factor_0p75",
            f"{scenario}.rate_factor_1",
            *(f"{scenario}.phase_in.year_{year}" for year in (1, 2)),
        ]
        for name in names:
            for level in levels:
                expected[name, level] = set(
                    OUTCOMES if level in ("national", "region") else GROUP_OUTCOMES
                )
            expected[f"{name}.land_value_tax", "national"] = {"total_change"}
        for level in levels:
            expected[f"{scenario}.deferral.amount_deferred", level] = {
                "average_change",
                "share_gaining",
            }
    static = {
        f"{scenario}{suffix}"
        for scenario in (A, B)
        for suffix in ("", ".council_tax", ".land_value_tax", ".other")
    } | {f"{B}.stamp_duty"}
    assert set(frame.reform) == static
    assert not extra.level.str.startswith("constituency").any()
    assert extra.groupby(["reform", "level"]).outcome.agg(set).to_dict() == expected
    national = extra[extra.level == "national"].set_index(["reform", "outcome"]).value
    assert national[f"{A}.deferral.amount_deferred", "share_gaining"] == 0.5
    assert national[f"{A}.deferral.amount_deferred", "average_change"] == 25
    assert national[f"{A}.deferral.land_value_tax", "total_change"] == -90_000
    assert national[f"{A}.phase_in.year_1.land_value_tax", "total_change"] == -60_000
    assert national[f"{A}.rate_factor_0p75.land_value_tax", "total_change"] == -90_000


def test_packages_hold_before_disclosure_including_modelled_effects():
    results = synthetic_designs()
    static = {}
    for result in results:
        arrays = result.arrays
        arrays["household_income"] = np.zeros_like(arrays["household_income"])
        arrays["reform_net_income"][1] += 7.25
        static[result.swap.scenario.id] = (
            arrays["reform_net_income"] - arrays["baseline_net_income"]
        )
    designs = transition_reforms(results, load_transition_params(DEFAULT_PARAMS_DIR))
    changes = static | designs.at_level("national")
    for scenario in (A, B):
        name = f"{scenario}.deferral"
        assert (name, [f"{name}.amount_deferred", scenario]) in designs.packages
        assert (
            f"{name}.land_value_tax",
            [f"{name}.gross_land_value_tax", f"{name}.amount_deferred"],
        ) in designs.packages
        assert changes[f"{name}.amount_deferred"][1] > 0
    assert all((tax <= 0).all() for tax in designs.receipts.values())
    for name, parts in designs.packages:
        np.testing.assert_allclose(
            changes[name], sum(changes[part] for part in parts), atol=1e-9, rtol=0
        )


def test_withheld_deferral_cannot_be_reconstructed_from_static_and_amount():
    # Fifteen losses of 20 cancel against deferrals. The five gains remain.
    # Static change and amount each pass alone, exposing the withheld sum.
    release = disclosure.Release(acknowledge=["unchecked_overlap"])
    areas, packages, runs, designs = _estimates(
        synthetic_designs(thin=True), 2026, release, [DeferralParams()]
    )
    name = f"{A}.deferral"
    assert any(
        f.code == "recoverable_parent"
        and f.relation == "package"
        and f.level == "national"
        and f.reform == name
        for f in release.check()
    )
    resolve(release, areas, packages, [], runs=runs, aliases=designs.aliases)
    frame = release.to_public().to_frame()
    assert not frame[frame.reform.str.startswith(name)].level.str.startswith("constituency").any()
    changes = frame[frame.outcome.isin(["average_change", "relative_change", "total_change"])]
    assert (changes.loc[changes.reform == name, "tier"] == "withheld").all()
    assert (changes.loc[changes.reform == f"{name}.amount_deferred", "tier"] == "withheld").all()
    national = changes[changes.level == "national"]
    assert (national.loc[national.reform == A, "tier"] == "withheld").all()
    assert (national.loc[national.reform == f"{name}.land_value_tax", "tier"] == "withheld").all()


def test_conflicting_design_cannot_replace_static_files(tmp_path):
    results = synthetic_designs(thin=True)
    paths = write_synthetic(tmp_path, results)
    original = {key: path.read_bytes() for key, path in paths.items()}
    with pytest.raises(disclosure.DisclosureError, match="would change the static"):
        write_synthetic(tmp_path, results, transition_params=[DeferralParams()])
    assert {key: path.read_bytes() for key, path in paths.items()} == original
    assert not (tmp_path / "transitions.csv").exists()


def test_both_csvs_must_validate_before_replacement(tmp_path, monkeypatch):
    checked = []

    def validate(path):
        checked.append(path.name)
        assert path.parent != tmp_path
        return ["synthetic failure"] if path.name == "transitions.csv" else []

    monkeypatch.setattr("uk_land_value_tax.publish.validate_public", validate)
    for name in ("results.csv", "results.meta.json", "transitions.csv"):
        (tmp_path / name).write_text("original")
    with pytest.raises(disclosure.DisclosureError, match="synthetic failure"):
        write_synthetic(tmp_path, synthetic_designs(), transition_params=[PhaseInParams(years=1)])
    assert checked == ["results.csv", "transitions.csv"]
    assert all(path.read_text() == "original" for path in tmp_path.iterdir())


def test_parameter_directory_and_factor_ids(tmp_path):
    with pytest.raises(ValueError, match="No transition"):
        load_transition_params(tmp_path)
    (tmp_path / "rates.json").write_text(
        json.dumps(
            {
                "illustrative": True,
                "design": "alternative_rates",
                "scenario": B,
                "factors": [0, 1e-7, 1, 1.0000000000000002],
            }
        )
    )
    designs = transition_reforms(synthetic_designs(), load_transition_params(tmp_path))
    assert designs.metadata == [
        {
            "design": "alternative_rates",
            "scenario": B,
            "reforms": [name for net in designs.net for name in (net, f"{net}.land_value_tax")],
            "params_sha256": sha256_of(tmp_path / "rates.json"),
        }
    ]
    assert set(designs.net) == {
        f"{B}.rate_factor_{suffix}" for suffix in ("0", "0p0000001", "1", "1p0000000000000002")
    }
    with pytest.raises(ValueError, match="Duplicate"):
        transition_reforms(synthetic_designs(), [AlternativeRatesParams(factors=(0, -0.0))])
    with pytest.raises(ValueError, match="static swap rate"):
        transition_reforms(synthetic_designs(), [DeferralParams(rate=0.5)])
