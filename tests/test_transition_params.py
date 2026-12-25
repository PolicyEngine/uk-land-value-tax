"""Every transition design runs from its parameter file."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest
from synthetic_transition_households import (
    synthetic_small_households,
    synthetic_threshold_households,
)

from uk_land_value_tax.transition import (
    DEFAULT_PARAMS_DIR,
    DESIGNS,
    AlternativeRatesResult,
    DeferralResult,
    PhaseInResult,
    load_deferral,
    load_params,
    params_from_dict,
    run_deferral,
    run_from_file,
)

PARAMS_DIR = Path(__file__).resolve().parents[1] / "params" / "transition"
PARAM_FILES = sorted(PARAMS_DIR.rglob("*.json"))
RESULT_TYPES = {
    "deferral": DeferralResult,
    "phase_in": PhaseInResult,
    "alternative_rates": AlternativeRatesResult,
}


def test_the_module_finds_the_parameter_folder():
    assert DEFAULT_PARAMS_DIR == PARAMS_DIR


def test_every_design_has_a_parameter_file():
    designs = {json.loads(path.read_text())["design"] for path in PARAM_FILES}
    assert designs == set(DESIGNS)


@pytest.mark.parametrize("path", PARAM_FILES, ids=str)
def test_parameter_files_are_labelled_illustrative(path):
    data = json.loads(path.read_text())
    assert data["illustrative"] is True
    assert "illustrative" in data["description"].lower()


@pytest.mark.parametrize("path", PARAM_FILES, ids=str)
def test_each_design_runs_from_its_parameter_file(path):
    households = synthetic_small_households()
    design = json.loads(path.read_text())["design"]
    result = run_from_file(households, path)
    assert isinstance(result, RESULT_TYPES[design])
    assert result.params == load_params(path)
    n = len(households["weight"])
    if isinstance(result, DeferralResult):
        assert result.tax_due_now.shape == (n,)
        assert result.amount_deferred.shape == (n,)
        assert result.eligible.dtype == bool
        assert (
            result.totals["first_year_revenue_effect"]
            == -result.totals["total_deferred"]
        )
    elif isinstance(result, PhaseInResult):
        assert result.net_change.shape == (result.params.years + 1, n)
        np.testing.assert_array_equal(result.net_change[0], np.zeros(n))
    else:
        assert result.net_change.shape == (len(result.params.factors), n)


def test_a_copied_file_with_changed_values_runs(tmp_path):
    data = json.loads((PARAMS_DIR / "phase_in.json").read_text())
    data.update({"scenario": "council_tax_sdlt_swap", "schedule": [0.1, 0.4, 1.0]})
    del data["years"]
    path = tmp_path / "phase_in_front_loaded.json"
    path.write_text(json.dumps(data))
    result = run_from_file(synthetic_small_households(), path)
    np.testing.assert_allclose(result.shares, [0, 0.1, 0.4, 1.0])
    np.testing.assert_allclose(result.revenue, [10900] * 4)


@pytest.mark.parametrize("mode", ["all", "above_share_of_income"])
def test_decimal_tax_share_tie_is_ineligible_at_both_weights(mode):
    params = dataclasses.replace(
        load_params(PARAMS_DIR / "deferral.json"), deferred_amount_mode=mode
    )
    for weight in (1.0, 1.1):
        households = synthetic_threshold_households([weight], income=13000)
        result = run_deferral(households, params)
        assert result.eligible.tolist() == [False]
        assert result.tax_due_now[0] == result.tax_due_before_deferral[0]
        assert result.tax_due_now[0] == pytest.approx(1300)
        assert result.amount_deferred[0] == 0
        assert result.totals["first_year_revenue_effect"] == 0
        assert result.totals["weighted_eligible_households"] == 0
        assert result.totals["weighted_deferring_households"] == 0


def test_disabling_the_eligibility_share_in_the_deferral_file():
    data = json.loads((PARAMS_DIR / "deferral.json").read_text())
    data["eligibility"]["tax_above_share_of_income"] = None
    with pytest.raises(ValueError, match=r"needs deferred_amount\.share_of_income"):
        params_from_dict(data)

    data["deferred_amount"]["share_of_income"] = 0.05
    assert params_from_dict(data).amount_share_of_income == 0.05

    data["deferred_amount"] = {"mode": "all", "share_of_income": None}
    assert params_from_dict(data).amount_share_of_income is None


def test_the_folder_holds_one_design_to_publish():
    design = load_deferral(PARAMS_DIR)
    assert design.contents["illustrative"] is True
    assert design.params.scenario == "council_tax_swap"
    assert design.params.amount_share_of_income == 0.1
    assert design.run(synthetic_small_households()).params == design.params


def test_the_pension_age_file_cannot_be_published(tmp_path):
    pension_age = PARAMS_DIR / "d13_pension_age"
    with pytest.raises(ValueError, match="pension age, stay internal"):
        load_deferral(pension_age)
    for name, folder in (("one.json", PARAMS_DIR), ("two.json", pension_age)):
        (tmp_path / name).write_text((folder / "deferral.json").read_text())
    with pytest.raises(ValueError, match="found 2"):
        load_deferral(tmp_path)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"rate": 0.01}, "revenue-neutral rate"),
        ({"scenario": "council_tax_sdlt_swap"}, "council_tax_swap only"),
        ({"deferred_amount": {"mode": "all"}}, "stay internal"),
        ({"deferred_amount": {"mode": "above_share_of_income", "share_of_income": 0.2}},
         "stay internal"),
        ({"eligibility": {"tax_above_share_of_income": 0.1}}, "stay internal"),
        ({"eligibility": {
            "owner_occupier": True, "tax_above_share_of_income": 0.1,
            "age_or_income": {"pension_age": True},
        }}, "stay internal"),
        ({"eligibility": {
            "owner_occupier": True, "tax_above_share_of_income": 0.1, "land_value_floor": 1,
        }}, "stay internal"),
    ],
)
def test_only_the_tax_share_design_can_be_published(tmp_path, change, message):
    with pytest.raises(ValueError, match="found 0"):
        load_deferral(tmp_path)
    data = json.loads((PARAMS_DIR / "deferral.json").read_text())
    (tmp_path / "deferral.json").write_text(json.dumps({**data, **change}))
    with pytest.raises(ValueError, match=message):
        load_deferral(tmp_path)
