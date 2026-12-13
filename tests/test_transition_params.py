"""Every transition design runs from its parameter file."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from synthetic_transition_households import synthetic_small_households

from uk_land_value_tax.transition import (
    DEFAULT_PARAMS_DIR,
    DESIGNS,
    AlternativeRatesResult,
    DeferralResult,
    PhaseInResult,
    load_params,
    run_from_file,
)

PARAMS_DIR = Path(__file__).resolve().parents[1] / "params" / "transition"
PARAM_FILES = sorted(PARAMS_DIR.glob("*.json"))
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


@pytest.mark.parametrize("path", PARAM_FILES, ids=lambda path: path.name)
def test_parameter_files_are_labelled_illustrative(path):
    data = json.loads(path.read_text())
    assert data["illustrative"] is True
    assert "illustrative" in data["description"].lower()


@pytest.mark.parametrize("path", PARAM_FILES, ids=lambda path: path.name)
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
    data.update({"replaces": "council_tax_and_sdlt", "schedule": [0.1, 0.4, 1.0]})
    del data["years"]
    path = tmp_path / "phase_in_front_loaded.json"
    path.write_text(json.dumps(data))
    result = run_from_file(synthetic_small_households(), path)
    np.testing.assert_allclose(result.shares, [0, 0.1, 0.4, 1.0])
    np.testing.assert_allclose(result.revenue, [10900] * 4)
