"""simulate.py against a mocked engine on illustrative synthetic households."""

import importlib.util

import numpy as np
import pytest
from synthetic_engine import (
    SYNTHETIC_CLONE_ID_MULTIPLIER,
    SyntheticEngine,
    expected_rate,
    synthetic_microcosm_households,
)

from uk_land_value_tax.constituency import build_tables_and_cells
from uk_land_value_tax.release import DataFile, ReleaseManifest, VerifiedRelease
from uk_land_value_tax.simulate import PolicyEngineUKEngine, simulate, source_household_ids
from uk_land_value_tax.swap import SCENARIOS

HOUSEHOLD_ARRAY_FIELDS = {
    "weight",
    "constituency",
    "region",
    "source_household_id",
    "baseline_net_income",
    "council_tax",
    "sdlt_annualised",
    "land_value",
    "household_income",
    "head_age",
    "tenure",
    "is_pension_age",
}


def synthetic_release(tmp_path, clone_id_multiplier=SYNTHETIC_CLONE_ID_MULTIPLIER):
    manifest = ReleaseManifest(
        release="synthetic-release-1",
        files=(DataFile(name="synthetic_households.h5", sha256="0" * 64, role="dataset"),),
        policyengine_version="9.9.9",
        policyengine_uk_version="8.8.8",
        land_dataset_commit="0" * 40,
        dataset_year=2023,
        clone_id_multiplier=clone_id_multiplier,
        illustrative=True,
    )
    path = tmp_path / "synthetic_households.h5"
    return VerifiedRelease(
        manifest=manifest, data_dir=tmp_path, paths={"synthetic_households.h5": path}
    )


def test_simulate_returns_the_shared_household_arrays_and_reform_fields(tmp_path):
    engine = SyntheticEngine()
    result = simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)
    arrays = result.arrays

    assert set(arrays) == HOUSEHOLD_ARRAY_FIELDS | {"reform_net_income", "land_value_tax"}
    assert {len(values) for values in arrays.values()} == {6}
    assert list(arrays["source_household_id"]) == ["1", "1", "2", "2", "3", "3"]
    assert list(arrays["region"]) == [
        "E12000007", "E12000007", "W92000004", "W92000004", "E12000007", "E12000007",
    ]
    assert list(arrays["tenure"]) == [
        "owner_outright", "owner_outright", "private_rent", "private_rent",
        "social_rent", "social_rent",
    ]
    assert list(arrays["head_age"]) == [70, 70, 30, 30, 45, 45]
    assert list(arrays["is_pension_age"]) == [True, True, False, False, False, False]
    # The land base is land the household owns directly, not company land.
    np.testing.assert_array_equal(
        arrays["land_value"], engine.households["household_land_value"].to_numpy()
    )
    # Council tax is everything abolish_council_tax removes, surcharge included.
    np.testing.assert_array_equal(
        arrays["council_tax"],
        engine.households["council_tax_less_benefit"].to_numpy()
        + engine.households["high_value_council_tax_surcharge"].to_numpy(),
    )


def test_simulate_solves_the_rate_and_runs_the_matching_reform(tmp_path):
    engine = SyntheticEngine()
    release = synthetic_release(tmp_path)
    result = simulate(release, SCENARIOS["B"], year=2026, engine=engine)

    rate = expected_rate(engine.households, replaces_sdlt=True)
    assert result.swap.rate == pytest.approx(rate)
    assert engine.calls[0] == {
        "dataset_path": release.dataset_path,
        "year": 2026,
        "dataset_year": 2023,
        "reform": None,
    }
    assert engine.calls[1]["reform"] == {
        "gov.contrib.abolish_council_tax": True,
        "gov.hmrc.stamp_duty.abolish": True,
        "gov.contrib.ubi_center.land_value_tax.household_rate": pytest.approx(rate),
    }
    np.testing.assert_allclose(
        result.arrays["land_value_tax"], rate * result.arrays["land_value"]
    )
    # The mocked engine has no benefit interactions, so the closed form holds.
    assert result.closed_form_check["max_abs_gap_gbp"] < 1e-6
    assert result.closed_form_check["share_households_gap_over_threshold"] == 0.0
    weights = result.arrays["weight"]
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    assert abs(float(np.dot(weights, change))) < 1e-6  # revenue neutral


def test_simulate_reports_a_closed_form_gap(tmp_path):
    households, persons = synthetic_microcosm_households()
    reform_households = households.copy()
    reform_households.loc[0, "household_net_income"] += 25.0  # a benefit interaction
    engine = SyntheticEngine(households, persons, reform_households=reform_households)
    result = simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)
    assert result.closed_form_check["max_abs_gap_gbp"] == pytest.approx(25.0)
    assert result.closed_form_check["share_households_gap_over_threshold"] == pytest.approx(
        10 / households["household_weight"].sum()
    )


def test_simulated_arrays_feed_the_constituency_tables(tmp_path):
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=SyntheticEngine()
    )
    rows, cells = build_tables_and_cells(result.arrays)
    by_key = {(row["table"], row["code"]): row for row in rows}
    # Two clones of survey household 2 sit in W07000001: counted once.
    assert by_key[("constituency", "W07000001")]["distinct_survey_households"] == 1
    assert by_key[("constituency", "E14000001")]["distinct_survey_households"] == 2
    assert by_key[("uk", "K02000001")]["distinct_survey_households"] == 3
    assert by_key[("uk", "K02000001")]["mean_net_change_gbp"] == pytest.approx(0.0, abs=1e-9)
    assert {cell["key"] for cell in cells if cell["table"] == "region"} == {
        "E12000007", "W92000004",
    }


def test_an_explicit_source_id_column_wins(tmp_path, monkeypatch):
    households, persons = synthetic_microcosm_households()
    households["source_household_id"] = [f"survey-{i % 3}" for i in range(len(households))]
    monkeypatch.setattr(
        "synthetic_engine.DATASET_COLUMNS",
        ("household_id", "constituency_code_oa", "clone_index", "source_household_id"),
    )
    result = simulate(
        synthetic_release(tmp_path, clone_id_multiplier=None),
        SCENARIOS["A"],
        year=2026,
        engine=SyntheticEngine(households, persons),
    )
    assert list(result.arrays["source_household_id"]) == list(households["source_household_id"])


def test_simulate_refuses_data_without_constituencies(tmp_path):
    households, persons = synthetic_microcosm_households()
    engine = SyntheticEngine(households.drop(columns="constituency_code_oa"), persons)
    with pytest.raises(ValueError, match="no 'constituency_code_oa' column"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)


def test_simulate_refuses_clones_it_cannot_trace(tmp_path):
    households, persons = synthetic_microcosm_households()
    engine = SyntheticEngine(households.drop(columns="clone_index"), persons)
    with pytest.raises(ValueError, match="cannot be traced"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)

    with pytest.raises(ValueError, match="must pin 'clone_id_multiplier'"):
        simulate(
            synthetic_release(tmp_path, clone_id_multiplier=None),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(),
        )

    with pytest.raises(ValueError, match="do not match the pinned clone_id_multiplier"):
        simulate(
            synthetic_release(tmp_path, clone_id_multiplier=10),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(),
        )


def test_simulate_refuses_reform_runs_in_a_different_order(tmp_path):
    households, persons = synthetic_microcosm_households()
    reordered = households.iloc[::-1].reset_index(drop=True)
    engine = SyntheticEngine(households, persons, reform_households=reordered)
    with pytest.raises(ValueError, match="different orders"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)


def test_simulate_refuses_an_engine_that_reorders_households(tmp_path):
    class ReorderingEngine(SyntheticEngine):
        def run(self, *args, **kwargs):
            synthetic_run = super().run(*args, **kwargs)
            original = synthetic_run.calculate

            def calculate(variable, map_to="household"):
                values = original(variable, map_to)
                return values[::-1] if variable == "household_id" and map_to == "household" else values

            synthetic_run.calculate = calculate
            return synthetic_run

    with pytest.raises(ValueError, match="household order differs"):
        simulate(
            synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=ReorderingEngine()
        )


def test_simulate_refuses_a_household_without_a_head(tmp_path):
    households, persons = synthetic_microcosm_households()
    persons = persons.copy()
    persons.loc[0, "is_household_head"] = False
    with pytest.raises(ValueError, match="no head"):
        simulate(
            synthetic_release(tmp_path),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(households, persons),
        )


@pytest.mark.skipif(
    importlib.util.find_spec("policyengine_uk") is not None,
    reason="checks the message shown when policyengine-uk is absent",
)
def test_the_real_engine_explains_a_missing_policyengine_uk(tmp_path):
    with pytest.raises(RuntimeError, match="requires policyengine-uk"):
        PolicyEngineUKEngine().run(
            tmp_path / "absent.h5", year=2026, dataset_year=2023, reform=None
        )


def test_scenario_a_stays_revenue_neutral_with_the_high_value_surcharge(tmp_path):
    engine = SyntheticEngine()
    assert engine.households["high_value_council_tax_surcharge"].sum() > 0
    result = simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2028, engine=engine)
    assert result.swap.rate == pytest.approx(expected_rate(engine.households, replaces_sdlt=False))
    weights = result.arrays["weight"]
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    assert abs(float(np.dot(weights, change))) < 1e-6
    assert result.closed_form_check["max_abs_gap_gbp"] < 1e-6


class _Columns:
    """A finished run that only answers dataset columns (illustrative)."""

    def __init__(self, columns):
        self.columns = columns

    def household_column(self, column):
        return self.columns.get(column)

    def calculate(self, variable, map_to="household"):
        return self.columns[variable]


@pytest.mark.parametrize(
    "values, message",
    [
        (np.array([1.0, np.nan, np.nan, 4.0]), "missing values"),
        (np.array(["a", None, "c"], dtype=object), "missing values"),
        (np.array(["a", " ", "c"], dtype=object), "blank values"),
    ],
)
def test_explicit_source_ids_must_all_be_present(values, message):
    with pytest.raises(ValueError, match=message):
        source_household_ids(_Columns({"source_household_id": values}), None)


def test_float_stored_source_ids_read_as_integers():
    ids = source_household_ids(_Columns({"source_household_id": np.array([7.0, 8.0])}), None)
    assert list(ids) == ["7", "8"]


def test_pooled_survey_years_keep_their_households_apart():
    # Microcosm's own key wins when present.
    keyed = _Columns(
        {
            "source_household_id": np.array([7, 7]),
            "source_year": np.array([2022, 2023]),
            "source_household_key": np.array(["2022:7", "2023:7"], dtype=object),
        }
    )
    assert list(source_household_ids(keyed, None)) == ["2022:7", "2023:7"]

    # Without the key, the year prefixes the explicit id the same way.
    unkeyed = _Columns(
        {"source_household_id": np.array([7, 7]), "source_year": np.array([2022, 2023])}
    )
    assert list(source_household_ids(unkeyed, None)) == ["2022:7", "2023:7"]

    # And it prefixes an id recovered from the clone numbering.
    cloned = _Columns(
        {
            "household_id": np.array([7, 107]),
            "clone_index": np.array([0, 1]),
            "source_year": np.array([2022, 2022]),
        }
    )
    assert list(source_household_ids(cloned, 100)) == ["2022:7", "2022:7"]


def test_a_missing_source_year_is_refused():
    run = _Columns(
        {"source_household_id": np.array([7, 8]), "source_year": np.array([2022.0, np.nan])}
    )
    with pytest.raises(ValueError, match="'source_year' column has missing values"):
        source_household_ids(run, None)


def test_the_area_region_column_wins_over_the_model_region(tmp_path):
    households, persons = synthetic_microcosm_households()
    # Place every clone by its area's region, with Microcosm's pseudo code for
    # Wales; the model's region column would say the same here, so change one
    # English clone's survey region to show the area column wins.
    households["region_code_oa"] = [
        "E12000007" if code.startswith("E") else "W99999999"
        for code in households["constituency_code_oa"]
    ]
    households.loc[households["constituency_code_oa"].str.startswith("E"), "region"] = "SOUTH_EAST"
    result = simulate(
        synthetic_release(tmp_path),
        SCENARIOS["A"],
        year=2026,
        engine=SyntheticEngine(households, persons),
    )
    assert list(result.arrays["region"]) == [
        "E12000007", "E12000007", "W92000004", "W92000004", "E12000007", "E12000007",
    ]


def test_an_unknown_area_region_code_is_refused(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["region_code_oa"] = "X99999999"
    with pytest.raises(ValueError, match="unknown 'region_code_oa' codes"):
        simulate(
            synthetic_release(tmp_path),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(households, persons),
        )
