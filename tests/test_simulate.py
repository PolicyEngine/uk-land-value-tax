"""simulate.py against a mocked engine on illustrative synthetic households."""

import importlib.util
import sys
from contextlib import nullcontext
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from synthetic_engine import (
    SYNTHETIC_CLONE_ID_MULTIPLIER,
    SyntheticEngine,
    SyntheticRun,
    expected_rate,
    synthetic_microcosm_households,
)

from uk_land_value_tax.constituency import build_internal_table
from uk_land_value_tax.release import DataFile, ReleaseManifest, VerifiedRelease
from uk_land_value_tax.simulate import (
    PolicyEngineUKEngine,
    _PolicyEngineUKRun,
    closed_form_check,
    modelled_change,
    simulate,
    source_household_ids,
    weighted_tenths,
)
from uk_land_value_tax.swap import SCENARIOS, reform_parameters, revenue_neutral_swap

HOUSEHOLD_ARRAY_FIELDS = {
    "weight",
    "constituency",
    "region",
    "source_household_id",
    "baseline_net_income",
    "council_tax",
    "sdlt_annualised",
    "land_value",
    "direct_land_value",
    "equivalised_net_income",
    "household_wealth",
    "income_tenth",
    "wealth_tenth",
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
    np.testing.assert_array_equal(arrays["land_value"], engine.households["land_value"])
    assert result.company_land_share == pytest.approx(
        (engine.households["corporate_land_value"] @ arrays["weight"]) / result.swap.land_base
    )
    np.testing.assert_array_equal(
        arrays["direct_land_value"], engine.households["household_land_value"].to_numpy()
    )
    # Council tax is everything abolish_council_tax removes, surcharge included.
    np.testing.assert_array_equal(
        arrays["council_tax"],
        engine.households["council_tax"].to_numpy()
        + engine.households["high_value_council_tax_surcharge"].to_numpy()
        + engine.households["scottish_high_value_council_tax"].to_numpy()
        - engine.households["council_tax_benefit"].to_numpy(),
    )


def test_replaced_revenue_counts_reduction_above_bill(tmp_path):
    households, persons = synthetic_microcosm_households()
    households = households.head(2).copy()
    persons = persons[persons.household_id.isin(households.household_id)]
    households["household_weight"] = 1.0
    households["council_tax"] = [1_800.0, 1_000.0]
    households["council_tax_benefit"] = [2_500.0, 0.0]
    households["high_value_council_tax_surcharge"] = 0.0
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026,
        engine=SyntheticEngine(households, persons),
    )
    np.testing.assert_array_equal(result.arrays["council_tax"], [-700.0, 1_000.0])
    assert result.swap.revenue_replaced == 300.0
    assert result.arrays["land_value_tax"].sum() == pytest.approx(300.0)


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
    reform = engine.calls[1]["reform"]
    assert reform["gov.contrib.abolish_council_tax"]
    assert "gov.hmrc.stamp_duty.abolish" not in reform
    assert reform["gov.contrib.ubi_center.land_value_tax.rate"] == pytest.approx(rate)
    np.testing.assert_allclose(
        result.arrays["land_value_tax"], rate * result.arrays["land_value"]
    )
    # The mocked engine has no benefit interactions, so the closed form holds.
    assert result.closed_form_check["max_abs_gap_gbp"] < 1e-6
    assert result.closed_form_check["share_households_gap_over_threshold"] == 0.0
    weights = result.arrays["weight"]
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    assert abs(float(np.dot(weights, change))) < 1e-6  # revenue neutral


@pytest.mark.parametrize("swap", ["A", "B"])
@pytest.mark.parametrize("net_income", [20_000.0, 100e6])
@pytest.mark.parametrize("pence", [2, -300])
def test_simulate_blocks_any_other_programme_that_moves(tmp_path, swap, net_income, pence):
    households, persons = synthetic_microcosm_households()
    households.loc[0, "household_net_income"] = net_income
    households["universal_credit"] = 4_000.0
    reform_households = households.copy()
    # Leave net income alone: the change in the programme itself is enough.
    reform_households.loc[0, "universal_credit"] += pence / 100
    engine = SyntheticEngine(households, persons, reform_households, single_precision=True)
    with pytest.raises(ValueError, match="must leave 'universal_credit' unchanged"):
        simulate(synthetic_release(tmp_path), SCENARIOS[swap], year=2026, engine=engine)


def test_simulate_blocks_an_income_change_no_programme_explains(tmp_path):
    households, persons = synthetic_microcosm_households()
    reform_households = households.copy()
    reform_households.loc[0, "household_net_income"] += 3.0
    engine = SyntheticEngine(households, persons, reform_households, single_precision=True)
    with pytest.raises(ValueError, match="do not add up to the change"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)


@pytest.mark.parametrize("swap", ["A", "B"])
def test_rounding_in_very_large_incomes_does_not_change_the_result(tmp_path, swap):
    households, persons = synthetic_microcosm_households()
    # At these sizes 32-bit floats move in steps of £2, £8 and £32.
    large = np.array([20e6 + 1, 100e6 + 3, 500e6 + 5])
    households.loc[:2, "household_net_income"] = large
    engine = SyntheticEngine(households, persons, single_precision=True)
    release = synthetic_release(tmp_path)
    result = simulate(release, SCENARIOS[swap], year=2026, engine=engine)
    arrays = result.arrays

    args = dict(year=2026, dataset_year=2023)
    before, after = (
        engine.run(release.dataset_path, reform=reform, **args).calculate("household_net_income")
        for reform in (None, engine.calls[1]["reform"])
    )
    rounded = after.astype(float) - before.astype(float)
    change = arrays["reform_net_income"] - arrays["baseline_net_income"]
    assert np.abs(rounded - result.swap.net_change).max() > 1  # the old comparison
    np.testing.assert_allclose(change, result.swap.net_change, rtol=0, atol=1e-3)
    assert result.closed_form_check["max_abs_gap_gbp"] < 1e-3


def test_modelled_change_rejects_missing_and_nonfinite_terms():
    households, persons = synthetic_microcosm_households()
    engine = SyntheticEngine(households, persons)
    runs = [engine.run(None, year=2026, dataset_year=2023, reform=None) for _ in range(2)]
    np.testing.assert_array_equal(modelled_change(*runs, {"LVT"}), 0)
    with pytest.raises(ValueError, match="no budget terms"):
        modelled_change(*runs, {"LVT", "window_tax"})
    households.loc[0, "universal_credit"] = np.nan
    with pytest.raises(ValueError, match="'universal_credit' must be finite"):
        modelled_change(*runs, {"LVT"})


def test_closed_form_includes_the_boundary_and_rejects_nonfinite_gaps():
    assert closed_form_check([1.0], [0.0], [1.0])["max_abs_gap_gbp"] == 1.0
    with pytest.raises(ValueError, match="one change per household"):
        closed_form_check([0.0, 0.0], [0.0], [1.0, 1.0])
    with pytest.raises(ValueError, match="finite closed-form gap"):
        closed_form_check([np.nan], [0.0], [1.0])


def test_simulated_arrays_feed_the_constituency_tables(tmp_path):
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=SyntheticEngine()
    )
    rows = build_internal_table(result.arrays)
    by_key = {(row["table"], row["code"]): row for row in rows}
    # Two clones of survey household 2 sit in W07000001: counted once.
    assert by_key[("constituency", "W07000001")]["distinct_survey_households"] == 1
    assert by_key[("constituency", "E14000001")]["distinct_survey_households"] == 2
    assert by_key[("uk", "K02000001")]["distinct_survey_households"] == 3
    assert by_key[("uk", "K02000001")]["mean_net_change_gbp"] == pytest.approx(0.0, abs=1e-9)
    assert {row["code"] for row in rows if row["table"] == "region"} == {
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


def test_area_regions_match_the_model_after_mapping_pseudo_codes(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["region_code_oa"] = [
        "E12000007" if code.startswith("E") else "W99999999"
        for code in households["constituency_code_oa"]
    ]
    result = simulate(
        synthetic_release(tmp_path),
        SCENARIOS["A"],
        year=2026,
        engine=SyntheticEngine(households, persons),
    )
    assert list(result.arrays["region"]) == [
        "E12000007", "E12000007", "W92000004", "W92000004", "E12000007", "E12000007",
    ]


@pytest.mark.parametrize("region", ["WALES", "SOUTH_EAST"])
def test_mismatched_area_and_model_regions_report_only_columns_and_count(tmp_path, region):
    households, persons = synthetic_microcosm_households()
    english = households["constituency_code_oa"].str.startswith("E")
    households["region_code_oa"] = np.where(english, "E12000007", "W99999999")
    households.loc[english, "region"] = region
    engine = SyntheticEngine(households, persons)
    with pytest.raises(ValueError) as error:
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    assert str(error.value) == "'region' and 'region_code_oa' disagree in 4 rows"
    assert len(engine.calls) == 1
    assert (households.loc[english, "region"] == region).all()


def test_reform_cannot_use_a_different_region(tmp_path):
    households, persons = synthetic_microcosm_households()
    reform = households.copy()
    reform.loc[0:1, "region"] = "WALES"
    engine = SyntheticEngine(households, persons, reform_households=reform)
    with pytest.raises(ValueError) as error:
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)
    assert str(error.value) == "baseline and reform 'region' disagree in 2 rows"


def test_an_unknown_area_region_code_is_refused(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["region_code_oa"] = "X99999999"
    with pytest.raises(ValueError, match="unknown 'region_code_oa' codes") as error:
        simulate(
            synthetic_release(tmp_path),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(households, persons),
        )
    assert "X99999999" not in str(error.value)


@pytest.mark.parametrize("column", ["household_id", "clone_index"])
@pytest.mark.parametrize("invalid", [1.5, np.inf, np.nan, -1])
def test_simulate_rejects_invalid_lineage_before_conversion(tmp_path, column, invalid):
    households, persons = synthetic_microcosm_households()
    households[column] = households[column].astype(float)
    households.loc[1, column] = invalid
    with pytest.raises(ValueError, match=column):
        simulate(
            synthetic_release(tmp_path),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(households, persons),
        )


def test_explicit_source_ids_do_not_bypass_lineage_checks():
    run = _Columns({"source_household_id": [" a "], "clone_index": [1.5]})
    with pytest.raises(ValueError, match="clone_index"):
        source_household_ids(run, None)
    run.columns["clone_index"] = [1.0]
    assert list(source_household_ids(run, None)) == ["a"]


def test_model_only_household_ids_are_checked_even_with_source_keys(tmp_path, monkeypatch):
    households, persons = synthetic_microcosm_households()
    households["source_household_key"] = "2023:7"
    households["household_id"] = households["household_id"].astype(float)
    households.loc[1, "household_id"] = 1.5
    monkeypatch.setattr(
        "synthetic_engine.DATASET_COLUMNS", ("constituency_code_oa", "source_household_key")
    )
    with pytest.raises(ValueError, match="household_id.*finite integers"):
        simulate(
            synthetic_release(tmp_path),
            SCENARIOS["A"],
            year=2026,
            engine=SyntheticEngine(households, persons),
        )


def test_large_clone_numbers_cannot_wrap_to_valid_sources():
    run = _Columns({"household_id": [1], "clone_index": [2**62]})
    with pytest.raises(ValueError, match="do not match"):
        source_household_ids(run, 4)


def test_non_residential_only_owner_is_in_both_the_rate_and_the_reform(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["residential_property_value"] = 0.0
    households["non_residential_property_value"] = 0.0
    households.loc[0, "non_residential_property_value"] = 4000.0
    households["owned_land"] = 0.0
    households.loc[1, "owned_land"] = 500.0
    households["household_land_value"] = 0.5 * (
        households["residential_property_value"] + households["non_residential_property_value"]
    ) + households["owned_land"]
    households["land_value"] = (
        households["household_land_value"] + households["corporate_land_value"]
    )
    result = simulate(
        synthetic_release(tmp_path),
        SCENARIOS["A"],
        year=2026,
        engine=SyntheticEngine(households, persons),
        land_variable="household_land_value",
    )
    assert result.company_land_share == 0.0
    expected_base = 10 * 2000 + 10 * 500
    assert result.swap.land_base == expected_base
    rate = result.swap.revenue_replaced / expected_base
    assert result.swap.rate == pytest.approx(rate)
    np.testing.assert_allclose(
        result.arrays["land_value_tax"], [2000 * rate, 500 * rate, 0, 0, 0, 0]
    )


def test_household_sdlt_is_unscaled_and_corporate_sdlt_is_counted_once(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["stamp_duty_land_tax"] = [0.0, 80.0, 0.0, 0.0, 0.0, 0.0]
    households["corporate_sdlt"] = [5.0, 3.0, 0.0, 0.0, 0.0, 0.0]
    engine = SyntheticEngine(households, persons)
    a, b = [
        simulate(synthetic_release(tmp_path), SCENARIOS[key], year=2026, engine=engine)
        for key in ("A", "B")
    ]
    np.testing.assert_array_equal(b.arrays["sdlt_annualised"], [0, 80, 0, 0, 0, 0])
    assert b.swap.revenue_replaced - a.swap.revenue_replaced == 10 * (80 + 0.75 * (5 + 3))
    assert revenue_neutral_swap(b.arrays, SCENARIOS["B"]).rate == b.swap.rate
    assert b.closed_form_check["max_abs_gap_gbp"] < 1e-6


def test_simulate_refuses_an_engine_that_includes_corporate_sdlt(tmp_path, monkeypatch):
    calculate = SyntheticRun.calculate

    def legacy_sdlt(self, variable, map_to="household"):
        values = calculate(self, variable, map_to)
        if variable == "expected_sdlt":
            return values + self.calculate("corporate_sdlt")
        return values

    monkeypatch.setattr(SyntheticRun, "calculate", legacy_sdlt)
    engine = SyntheticEngine()
    engine.households["corporate_sdlt"] = 3.0
    with pytest.raises(ValueError, match="expected_sdlt must equal"):
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    assert len(engine.calls) == 1


@pytest.mark.parametrize(
    "ignored, message",
    [
        ("gov.contrib.ubi_center.land_value_tax.rate", "does not match replaced revenue"),
        ("gov.contrib.abolish_council_tax", "has not removed council tax"),
        ("gov.hmrc.stamp_duty.residential.purchase.main.first.rate[0].rate", "must zero"),
        ("gov.hmrc.stamp_duty.statistics.residential.corporate.revenue", "must zero"),
    ],
)
def test_ignored_reform_parameters_prevent_output(tmp_path, ignored, message):
    class IgnoringEngine(SyntheticEngine):
        def run(self, *args, reform, **kwargs):
            if reform:
                reform = {key: value for key, value in reform.items() if key != ignored}
            return super().run(*args, reform=reform, **kwargs)

    with pytest.raises(ValueError, match=message):
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=IgnoringEngine())


@pytest.mark.parametrize("baseline_first", [True, False])
@pytest.mark.parametrize("has_payment", [True, False])
def test_uk_adapter_keeps_the_baseline_energy_payment_in_both_swaps(
    tmp_path, monkeypatch, has_payment, baseline_first
):
    payment = "household_energy_payment"
    inner_baselines = []

    class SyntheticMicrosimulation:
        def __init__(self, dataset, reform=None):
            variables = {payment: object()} if has_payment else {}
            self.tax_benefit_system = SimpleNamespace(variables=variables)
            self.abolished = bool(reform and reform["gov.contrib.abolish_council_tax"])
            self.dataset = dataset
            self.inputs = {}

        @property
        def baseline(self):
            assert self.abolished
            inner_baselines.append(self)
            return SyntheticMicrosimulation(self.dataset)

        def set_input(self, variable, period, values):
            assert self.abolished and variable in self.tax_benefit_system.variables
            self.inputs[variable, period] = values

        def calculate(self, variable, period, map_to="household"):
            assert period == 2026
            if variable == payment:
                assert has_payment
                # Only the Welsh band F household qualifies, through Council Tax Reduction.
                formula = np.array([0.0 if self.abolished else 100.0, 0.0])
                return self.inputs.get((variable, period), formula)
            assert variable == "household_net_income"
            net = np.array([20_000.0, 30_000.0])
            if self.abolished:
                net += [-1_000.0, 1_000.0]
            if has_payment:
                net += self.calculate(payment, period)
            return net

    uk = ModuleType("policyengine_uk")
    uk.Microsimulation = SyntheticMicrosimulation
    uk.data = ModuleType("policyengine_uk.data")
    uk.data.UKSingleYearDataset = SimpleNamespace
    monkeypatch.setitem(sys.modules, "policyengine_uk", uk)
    monkeypatch.setitem(sys.modules, "policyengine_uk.data", uk.data)
    tables = dict.fromkeys(["person", "benunit", "household"])
    monkeypatch.setattr("pandas.HDFStore", lambda path, mode: nullcontext(tables))

    engine = PolicyEngineUKEngine()
    args = {"dataset_path": tmp_path / "synthetic.h5", "year": 2026, "dataset_year": 2023}
    baseline = engine.run(**args, reform=None).calculate("household_net_income")
    reform_engine = engine if baseline_first else PolicyEngineUKEngine()
    for scenario in SCENARIOS.values():
        reformed = reform_engine.run(**args, reform=reform_parameters(scenario, 0.01))
        change = reformed.calculate("household_net_income") - baseline
        np.testing.assert_array_equal(change, [-1_000.0, 1_000.0])
    # Only a reform with no baseline run before it simulates the baseline again.
    assert len(inner_baselines) == (2 if has_payment and not baseline_first else 0)


def test_uk_adapter_lists_every_budget_term_in_effect_with_its_sign(monkeypatch):
    parameters = SimpleNamespace(abolished=False)
    system = SimpleNamespace(parameters=lambda year: parameters)
    run = _PolicyEngineUKRun(SimpleNamespace(tax_benefit_system=system), 2028, None)
    programs = ModuleType("policyengine_uk.programs")
    programs.budget_variables_in_effect = lambda kind, params: {
        "tax": ["income_tax"] if params.abolished else ["income_tax", "council_tax"],
        "benefit": ["child_benefit"],
    }[kind]
    monkeypatch.setitem(sys.modules, "policyengine_uk.programs", programs)
    assert run.budget_terms() == {"income_tax": -1, "council_tax": -1, "child_benefit": 1}
    parameters.abolished = True
    assert run.budget_terms() == {"income_tax": -1, "child_benefit": 1}


def test_uk_adapter_matches_the_terms_dropped_from_household_totals(monkeypatch):
    # Synthetic parameter state and programme list, without importing a real engine.
    contrib = SimpleNamespace(abolish_council_tax=False)
    parameters = SimpleNamespace(gov=SimpleNamespace(contrib=contrib))
    system = SimpleNamespace(parameters=lambda year: parameters)
    run = _PolicyEngineUKRun(SimpleNamespace(tax_benefit_system=system), 2028, None)
    before = {
        "tax": ["council_tax", "synthetic_surcharge", "other_tax"],
        "benefit": ["council_tax_benefit", "synthetic_reduction", "other_benefit"],
    }
    after = {"tax": ["other_tax"], "benefit": ["other_benefit"]}
    expected = {
        variable: sign
        for kind, sign in [("tax", 1), ("benefit", -1)]
        for variable in set(before[kind]) - set(after[kind])
    }
    programs = ModuleType("policyengine_uk.programs")
    programs.budget_programs = lambda: [
        SimpleNamespace(
            variable=name, budget=kind,
            dropped_when="gov.contrib.other" if name.startswith("other")
            else "gov.contrib.abolish_council_tax",
        )
        for kind, names in before.items()
        for name in names
    ]
    programs.budget_variables_in_effect = lambda kind, params: (
        after if params.gov.contrib.abolish_council_tax else before
    )[kind]
    monkeypatch.setitem(sys.modules, "policyengine_uk.programs", programs)
    assert run.council_tax_terms(abolished=False) == expected
    with pytest.raises(ValueError, match="council tax"):
        run.council_tax_terms(abolished=True)
    contrib.abolish_council_tax = True
    assert run.council_tax_terms(abolished=True) == expected
    for kind, name in [("tax", "synthetic_surcharge"), ("benefit", "synthetic_reduction")]:
        after[kind].append(name)
        with pytest.raises(ValueError, match=name):
            run.council_tax_terms(abolished=True)
        after[kind].remove(name)


def test_northern_ireland_is_excluded_from_both_sides_of_the_swap(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[0, ["region", "constituency_code_oa"]] = [
        "NORTHERN_IRELAND", "N05000001"
    ]
    engine.households.loc[0, "corporate_sdlt"] = 500
    release = synthetic_release(tmp_path)
    with pytest.raises(NotImplementedError, match="not built yet"):
        simulate(release, SCENARIOS["B"], year=2026, engine=engine,
                 northern_ireland="replace_domestic_rates")
    assert not engine.calls
    result = simulate(release, SCENARIOS["B"], year=2026, engine=engine,
                      northern_ireland="exclude")
    remaining = engine.households.iloc[1:]
    assert result.swap.rate == pytest.approx(expected_rate(remaining, replaces_sdlt=True))
    assert result.swap.land_base == remaining["household_weight"] @ remaining["land_value"]
    assert list(result.arrays["constituency"]) == list(remaining["constituency_code_oa"])

    for field, variable in [
        ("income_tenth", "equiv_household_net_income"), ("wealth_tenth", "total_wealth")
    ]:
        uk = weighted_tenths(engine.households[variable], engine.households["household_weight"])
        np.testing.assert_array_equal(result.arrays[field], uk[1:])


def test_uk_tenths_use_household_weight_and_keep_ties_together():
    values = np.array([1, 2, 3, 2, 4])
    weights = np.array([1, 4, 1, 3, 1])
    expected = np.array([1, 5, 9, 5, 10])
    for order in [np.arange(5), np.array([4, 3, 2, 0, 1])]:
        np.testing.assert_array_equal(
            weighted_tenths(values[order], weights[order]), expected[order]
        )
    assert list(weighted_tenths([0, 1], [2, 8])) == [2, 7]


@pytest.mark.parametrize("scale", [1, 0.7, 1e-3, 1e6])
def test_weighted_midpoints_on_tenth_boundaries_go_up(scale):
    assert list(weighted_tenths(range(1, 6), [scale] * 5)) == [2, 4, 6, 8, 10]
    # A midpoint just below the boundary, outside the tolerance, stays below.
    assert weighted_tenths([1, 2], [2 - 1e-8, 8])[0] == 1


@settings(deadline=None)
@given(
    rows=st.lists(
        st.tuples(st.integers(-5, 5), st.floats(1e-6, 1e4)), min_size=1, max_size=50
    ),
    scale=st.floats(1e-6, 1e6),
    data=st.data(),
)
def test_weighted_tenths_ignore_weight_units_and_row_order(rows, scale, data):
    values, weights = np.array(rows).T
    order = np.array(data.draw(st.permutations(range(len(rows)))))
    expected = weighted_tenths(values, weights)
    np.testing.assert_array_equal(weighted_tenths(values, weights * scale), expected)
    np.testing.assert_array_equal(weighted_tenths(values[order], weights[order]), expected[order])
