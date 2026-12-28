"""simulate.py against a mocked engine on illustrative synthetic households."""

import importlib.util
import sys
import weakref
from dataclasses import replace
from types import ModuleType, SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from synthetic_engine import (
    ABOLISH_COUNCIL_TAX,
    BUDGET_TERMS,
    SYNTHETIC_CLONE_ID_MULTIPLIER,
    SyntheticEngine,
    SyntheticRun,
    council_tax_removed,
    expected_rate,
    synthetic_microcosm_households,
    with_northern_ireland,
)

from uk_land_value_tax.constituency import build_internal_table
from uk_land_value_tax.release import DataFile, ReleaseManifest, VerifiedRelease
from uk_land_value_tax.simulate import (
    PolicyEngineUKEngine,
    _PolicyEngineUKRun,
    closed_form_gap,
    modelled_change,
    regions,
    simulate,
    simulate_scenarios,
    source_household_ids,
    weighted_tenths,
)
from uk_land_value_tax.swap import SCENARIOS, revenue_neutral_swap
from uk_land_value_tax.transition import DEFAULT_PARAMS_DIR, run_from_file

HOUSEHOLD_ARRAY_FIELDS = {
    "weight",
    "constituency",
    "region",
    "source_household_id",
    "baseline_net_income",
    "council_tax",
    "sdlt_annualised",
    "main_home_sdlt_in_income",
    "land_value",
    "direct_land_value",
    "supplied_home_land",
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


def assert_revenue_neutral(result):
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    assert abs(result.arrays["weight"] @ change) < 1e-6 * result.swap.revenue_replaced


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
    np.testing.assert_array_equal(arrays["council_tax"], council_tax_removed(engine.households))


def test_each_array_and_tenth_uses_its_own_variable(tmp_path):
    engine = SyntheticEngine()
    # A different order for each, so a mix-up changes values and tenths.
    engine.households["equiv_household_net_income"] = [30.0, 10.0, 50.0, 20.0, 60.0, 40.0]
    engine.households["total_wealth"] = [6.0, 5.0, 1.0, 2.0, 4.0, 3.0]
    engine.households["household_gross_income"] = [3.0, 1.0, 2.0, 6.0, 5.0, 4.0]
    arrays = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine
    ).arrays
    run = SyntheticRun(engine.households, engine.persons, None)
    for name, variable in [
        ("weight", "household_weight"),
        ("baseline_net_income", "household_net_income"),
        ("equivalised_net_income", "equiv_household_net_income"),
        ("household_wealth", "total_wealth"),
        ("household_income", "household_gross_income"),
    ]:
        np.testing.assert_array_equal(arrays[name], run.calculate(variable), err_msg=name)
    # Weights of 10, 10, 20, 20, 30 and 30 out of 120.
    assert list(arrays["income_tenth"]) == [3, 1, 7, 2, 9, 5]
    assert list(arrays["wealth_tenth"]) == [10, 9, 1, 3, 8, 5]


def test_each_tenure_has_its_own_label(tmp_path):
    engine = SyntheticEngine()
    engine.households["tenure_type"] = [
        "OWNED_OUTRIGHT", "OWNED_WITH_MORTGAGE", "RENT_PRIVATELY",
        "RENT_FROM_COUNCIL", "RENT_FROM_HA", "SOMETHING_ELSE",
    ]
    result = simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)
    assert list(result.arrays["tenure"]) == [
        "owner_outright", "owner_mortgage", "private_rent", "social_rent", "social_rent", "other",
    ]


def test_simulate_solves_the_rate_and_runs_the_matching_reform(tmp_path):
    engine = SyntheticEngine()
    release = synthetic_release(tmp_path)
    result = simulate(release, SCENARIOS["B"], year=2026, engine=engine, sdlt_method="drawn")

    rate = expected_rate(engine.households, replaces_sdlt=True)
    assert result.swap.rate == pytest.approx(rate)
    assert engine.calls[0] == {
        "dataset_path": release.dataset_path,
        "year": 2026,
        "dataset_year": 2023,
        "reform": None,
        "home_land_factor": 1.0,
    }
    reform = engine.calls[1]["reform"]
    assert reform["gov.contrib.abolish_council_tax"]
    assert "gov.hmrc.stamp_duty.abolish" not in reform
    assert reform["gov.contrib.ubi_center.land_value_tax.rate"] == pytest.approx(rate)
    np.testing.assert_allclose(
        result.arrays["land_value_tax"], rate * result.arrays["land_value"]
    )
    assert result.closed_form_gap < 0.01
    assert_revenue_neutral(result)


def test_each_run_is_freed_before_the_next_starts(tmp_path):
    runs = []

    class TrackingEngine(SyntheticEngine):
        def run(self, *args, **kwargs):
            assert not any(earlier() for earlier in runs)
            run = super().run(*args, **kwargs)
            run.link = run  # like the real engine's reference cycles
            runs.append(weakref.ref(run))
            return run

    scenarios = tuple(SCENARIOS.values())
    simulate_scenarios(
        synthetic_release(tmp_path), scenarios, year=2026, engine=TrackingEngine()
    )
    assert len(runs) == 1 + len(scenarios) == 3


@pytest.mark.parametrize("keys", ["AB", "BA"])
def test_scenarios_run_together_match_each_run_alone(tmp_path, keys):
    release = synthetic_release(tmp_path)
    scenarios = tuple(SCENARIOS[key] for key in keys)
    together = simulate_scenarios(release, scenarios, year=2026, engine=SyntheticEngine())
    for scenario, result in zip(scenarios, together):
        alone = simulate(release, scenario, year=2026, engine=SyntheticEngine())
        assert result.swap.rate == alone.swap.rate
        assert result.arrays.keys() == alone.arrays.keys()
        # The council tax swap alone never works out the drawn charge, so nothing
        # is added back to the income it ranks households on.
        ranking = {"equivalised_net_income", "income_tenth"} if scenario is SCENARIOS["A"] else set()
        for name in alone.arrays.keys() - ranking:
            np.testing.assert_array_equal(result.arrays[name], alone.arrays[name], err_msg=name)
    for name in ("equivalised_net_income", "income_tenth"):
        np.testing.assert_array_equal(together[0].arrays[name], together[1].arrays[name])


def test_the_target_counts_the_whole_reduction_even_above_the_bill(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["household_weight"] = 1.0
    households[["high_value_council_tax_surcharge", "council_tax", "council_tax_benefit"]] = 0.0
    households.loc[0, ["council_tax", "council_tax_benefit"]] = [1_800.0, 2_500.0]
    households.loc[1, "council_tax"] = 1_000.0
    engine = SyntheticEngine(households, persons)
    result = simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)
    # Abolition costs 1,800 - 2,500 + 1,000. Stopping the first bill at zero gives 1,000.
    assert result.swap.revenue_replaced == 300
    np.testing.assert_array_equal(result.arrays["council_tax"], [-700, 1_000, 0, 0, 0, 0])
    assert result.arrays["land_value_tax"].sum() == pytest.approx(300)


@pytest.mark.parametrize("sign", [-1, 1])
def test_the_target_follows_the_terms_the_abolition_switch_removes(tmp_path, monkeypatch, sign):
    release = synthetic_release(tmp_path)
    before = simulate(release, SCENARIOS["A"], year=2026, engine=SyntheticEngine())
    # A later engine release adds a tax or benefit that goes with council tax.
    monkeypatch.setitem(BUDGET_TERMS, "added_later", (sign, ABOLISH_COUNCIL_TAX))
    engine = SyntheticEngine()
    engine.households["added_later"] = 50.0
    after = simulate(release, SCENARIOS["A"], year=2026, engine=engine)
    np.testing.assert_array_equal(
        after.arrays["council_tax"], before.arrays["council_tax"] - sign * 50
    )
    assert after.closed_form_gap < 0.01


@pytest.mark.parametrize("region", ["LONDON", "NORTHERN_IRELAND"])
@pytest.mark.parametrize(
    "column, variable",
    [
        ("universal_credit", "universal_credit"),
        ("income_tax", "income_tax"),
        ("household_market_income", "household_market_income"),
        ("pension_contributions", "pension_contributions"),
        # Scenario A keeps stamp duty.
        ("stamp_duty_land_tax", "expected_sdlt"),
        ("corporate_sdlt", "corporate_sdlt"),
    ],
)
def test_nothing_the_swap_leaves_alone_may_change(tmp_path, region, column, variable):
    households, persons = synthetic_microcosm_households()
    households.loc[0, "region"] = region  # Northern Ireland is checked, then left out
    reform_households = households.copy()
    reform_households.loc[0, column] += 0.004  # one household, by under half a penny
    engine = SyntheticEngine(households, persons, reform_households=reform_households)
    with pytest.raises(ValueError, match=f"must leave '{variable}' unchanged"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)


def test_a_tax_that_drops_out_of_net_income_has_changed(tmp_path, monkeypatch):
    # The reform run still reports the same income tax, but no longer deducts it.
    switch = "gov.contrib.ubi_center.land_value_tax.rate"
    monkeypatch.setitem(BUDGET_TERMS, "income_tax", (-1, switch))
    with pytest.raises(ValueError, match="must leave 'income_tax' unchanged"):
        simulate(
            synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=SyntheticEngine()
        )


def add_to_net_income(monkeypatch, household, amount):
    """Move one household's net income in the reform by an amount no term explains."""
    formula = SyntheticRun._formula

    def with_an_unlisted_part(self, variable):
        values = formula(self, variable)
        if variable == "household_net_income" and self.reform:
            values = values + amount * (np.arange(len(values)) == household)
        return values

    monkeypatch.setattr(SyntheticRun, "_formula", with_an_unlisted_part)


@pytest.mark.parametrize("region", ["LONDON", "NORTHERN_IRELAND"])
def test_the_terms_must_explain_the_change_in_net_income(tmp_path, monkeypatch, region):
    engine = SyntheticEngine()
    engine.households.loc[0, "region"] = region
    add_to_net_income(monkeypatch, 0, -25)
    with pytest.raises(ValueError, match="do not add up to the change in net income"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)


AMOUNTS = (
    "household_market_income", "pension_contributions", "income_tax", "universal_credit",
    "council_tax", "council_tax_benefit", "land_value",
)


def swap_runs(rows, **columns):
    """One household per row of ``AMOUNTS``, before and after a swap with a rate of 1."""
    households = pd.DataFrame(rows, columns=AMOUNTS, dtype=float).assign(
        region="WALES", **columns
    )
    zeros = ("household_land_value", "high_value_council_tax_surcharge",
             "stamp_duty_land_tax", "non_residential_sdlt", "corporate_sdlt")
    households = households.assign(**dict.fromkeys(zeros, 0.0))
    reform = {ABOLISH_COUNCIL_TAX: True, "gov.contrib.ubi_center.land_value_tax.rate": 1.0}
    return SyntheticRun(households, None, None), SyntheticRun(households, None, reform)


MOVED = {"council_tax", "council_tax_benefit", "high_value_council_tax_surcharge", "LVT"}


@settings(max_examples=200, deadline=None)
@given(
    st.lists(
        st.tuples(*[st.floats(0, 2**26, width=32) for _ in AMOUNTS]), min_size=1, max_size=20
    )
)
def test_rounding_never_stops_a_swap_that_moves_only_its_own_terms(rows):
    change = modelled_change(*swap_runs(rows), MOVED)
    expected = [council_tax - reduction - land for *_, council_tax, reduction, land in rows]
    np.testing.assert_allclose(change, expected, rtol=1e-12, atol=1e-6)


SMALL = (50_000, 0, 0, 0, 1_000, 0, 500)
LARGE = (2**26, 0, 0, 0, 1_024, 0, 512)  # 32-bit steps of £8


@pytest.mark.parametrize("row, allowed, refused", [(SMALL, 0.9, 1.1), (LARGE, 40, 48)])
def test_each_household_has_its_own_net_income_limit(monkeypatch, row, allowed, refused):
    # The large household beside it adds up exactly and must not widen the limit.
    with monkeypatch.context() as patch:
        add_to_net_income(patch, 1, allowed)
        modelled_change(*swap_runs([LARGE, row]), MOVED)
    add_to_net_income(monkeypatch, 1, refused)
    with pytest.raises(ValueError, match="do not add up to the change in net income"):
        modelled_change(*swap_runs([LARGE, row]), MOVED)


@pytest.mark.parametrize(
    "row",
    [
        # Little income and much land, so only the reform run has large amounts.
        (55_563.61328125, 558.0181884765625, 1_566.0146484375, 1_642.3616943359375,
         83.21778106689453, 469.3644714355469, 45_684_796),
        # A large trading loss, so every large amount is negative.
        (-59_127_572, 8_910, 4_214.80908203125, 88.96501922607422,
         1_734.66552734375, 297.310546875, 70_827.546875),
    ],
)
def test_rounding_is_allowed_in_either_run_and_for_losses(row):
    before, after = swap_runs([row])
    (change,) = modelled_change(before, after, MOVED)
    assert change == pytest.approx(row[4] - row[5] - row[6], abs=1e-3)
    net = [float(run.calculate("household_net_income")[0]) for run in (before, after)]
    assert abs(net[1] - net[0] - change) > 5


@pytest.mark.parametrize("key", ["A", "B"])
def test_very_large_incomes_do_not_round_the_result(tmp_path, key):
    engine = SyntheticEngine()
    engine.households.loc[:2, "household_market_income"] = [20e6 + 2, 100e6 + 8, 500e6 + 32]
    result = simulate(synthetic_release(tmp_path), SCENARIOS[key], year=2026, engine=engine)
    before, after = (
        SyntheticRun(engine.households, engine.persons, call["reform"])
        .calculate("household_net_income").astype(float)
        for call in engine.calls
    )
    assert np.abs(after - before - result.swap.net_change).max() > 1
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    np.testing.assert_allclose(change, result.swap.net_change, rtol=0, atol=1e-3)


@pytest.mark.parametrize("variable", ["household_net_income", "council_tax", "income_tax"])
def test_a_missing_amount_stops_the_run(monkeypatch, variable):
    formula = SyntheticRun._formula
    monkeypatch.setattr(
        SyntheticRun, "_formula",
        lambda self, name: np.array([np.nan]) if name == variable else formula(self, name),
    )
    with pytest.raises(ValueError, match="must be finite"):
        modelled_change(*swap_runs([SMALL]), MOVED)


def test_the_rounding_allowance_uses_the_largest_running_total(monkeypatch):
    # Each amount puts a sum on a tie, so the engine's own change is £11 out.
    # Every total it reports is below 2**25, where five steps make only £10,
    # but market income plus benefits is above it.
    monkeypatch.setitem(BUDGET_TERMS, "second_benefit", (1, None))
    row = (33_000_002, 15_000_000, 8_000_000, 10_000_000, 1_000_002.5, 2_000_002, 3_000_005.5)
    before, after = swap_runs([row], second_benefit=10_000_001.0)
    (change,) = modelled_change(before, after, MOVED)
    assert change == -4_000_005
    net = [float(run.calculate("household_net_income")[0]) for run in (before, after)]
    assert abs(net[1] - net[0] - change) == 11


def very_large_landowner():
    households, persons = synthetic_microcosm_households()
    households.loc[0, "land_value"] = 3e9
    households.loc[1, "council_tax"] = 3.1e7
    return SyntheticEngine(households, persons)


def test_rounding_in_a_very_large_land_value_tax_is_allowed(tmp_path):
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=very_large_landowner()
    )
    assert result.arrays["land_value_tax"][0] > 2**24
    assert result.closed_form_gap > 1


@pytest.mark.parametrize(
    "columns, amounts",
    [
        (["stamp_duty_land_tax", "non_residential_sdlt"], [30_000_002, 10_000_000]),
        (["corporate_sdlt"], [300_000_080]),
    ],
)
def test_rounding_in_very_large_stamp_duty_is_allowed(tmp_path, columns, amounts):
    engine = very_large_landowner()
    engine.households.loc[4, columns] = amounts
    engine.households.loc[4, "tenure_type"] = "OWNED_OUTRIGHT"
    engine.households.loc[4, "main_residence_purchase_probability"] = 0.8
    result = simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    gap = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    gap -= result.swap.net_change
    assert abs(gap[4]) > 1


@pytest.mark.parametrize(
    "tax, sdlt, allowed, refused",
    [
        (500.0, {}, 1.0, 1.01),
        (2.0**24, {}, 4.0, 4.5),
        # Two steps of £2 and three of £4, and next to none for the land value tax.
        (500.0, {"expected_sdlt": 2.0**24, "corporate_sdlt": 2.0**25}, 16.0, 16.5),
    ],
)
def test_the_closed_form_limit_follows_the_rounding_of_each_tax(tax, sdlt, allowed, refused):
    arrays = {"weight": np.ones(1), "council_tax": np.array([tax]), "land_value": np.array([tax])}
    swap = revenue_neutral_swap(arrays, SCENARIOS["A"])
    sdlt = {term: np.array([amount]) for term, amount in sdlt.items()}
    assert closed_form_gap(swap.net_change + allowed, swap, sdlt) == allowed
    with pytest.raises(ValueError, match="does not match the replaced taxes"):
        closed_form_gap(swap.net_change - refused, swap, sdlt)


@pytest.mark.parametrize("household, error", [(0, 8.0), (4, 1.5)])
def test_every_household_must_match_the_closed_form(tmp_path, monkeypatch, household, error):
    # Too small to show up in the total revenue, but wrong for one household.
    lvt = SyntheticRun._lvt

    def with_an_error(self):
        wrong = np.arange(len(self.households)) == household
        return lvt(self) + (error * wrong if self.reform else 0)

    monkeypatch.setattr(SyntheticRun, "_lvt", with_an_error)
    engine = very_large_landowner()
    engine.households.loc[4, "household_weight"] = 0.01
    with pytest.raises(ValueError, match="does not match the replaced taxes"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)


def test_simulated_arrays_feed_the_constituency_tables(tmp_path):
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=SyntheticEngine()
    )
    rows = build_internal_table(result.arrays)
    by_key = {(row["table"], row["code"]): row for row in rows}
    # Two clones of survey household 2 sit in W07000001: counted once.
    assert by_key[("constituency", "W07000001")]["distinct_survey_households"] == 1
    assert by_key[("constituency", "E14000001")]["distinct_survey_households"] == 2
    national = by_key[("national", "K03000001")]
    assert national["distinct_survey_households"] == 3
    assert national["mean_net_change_gbp"] == pytest.approx(0.0, abs=0.01)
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
    assert_revenue_neutral(result)
    assert result.closed_form_gap < 0.01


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


def test_each_region_has_its_ons_code():
    codes = {
        "NORTH_EAST": "E12000001", "NORTH_WEST": "E12000002", "YORKSHIRE": "E12000003",
        "EAST_MIDLANDS": "E12000004", "WEST_MIDLANDS": "E12000005",
        "EAST_OF_ENGLAND": "E12000006", "LONDON": "E12000007", "SOUTH_EAST": "E12000008",
        "SOUTH_WEST": "E12000009", "WALES": "W92000004", "SCOTLAND": "S92000003",
        "NORTHERN_IRELAND": "N92000002",
    }
    # Microcosm's pseudo codes outside England.
    pseudo = {"W92000004": "W99999999", "S92000003": "S99999999", "N92000002": "N99999999"}
    area = [pseudo.get(code, code) for code in codes.values()]
    run = _Columns({"region": list(codes), "region_code_oa": area})
    assert list(regions(run)) == list(codes.values())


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


def test_drawn_household_sdlt_is_unscaled_and_corporate_sdlt_is_counted_once(tmp_path):
    households, persons = synthetic_microcosm_households()
    households["stamp_duty_land_tax"] = [0.0, 80.0, 0.0, 0.0, 0.0, 0.0]
    households["corporate_sdlt"] = [5.0, 3.0, 0.0, 0.0, 0.0, 0.0]
    engine = SyntheticEngine(households, persons)
    a, b = [
        simulate(
            synthetic_release(tmp_path), SCENARIOS[key], year=2026, engine=engine,
            sdlt_method="drawn",
        )
        for key in ("A", "B")
    ]
    np.testing.assert_array_equal(b.arrays["sdlt_annualised"], [0, 80, 0, 0, 0, 0])
    assert b.swap.revenue_replaced - a.swap.revenue_replaced == pytest.approx(
        10 * (80 + 0.75 * (5 + 3))
    )
    assert b.closed_form_gap < 0.01


def change_in(result):
    return result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]


def test_annualised_sdlt_replaces_the_drawn_charge_in_income_and_in_the_target(tmp_path):
    engine = SyntheticEngine()
    engine.households["stamp_duty_land_tax"] = [8_000.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    engine.households["non_residential_sdlt"] = [30.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    release = synthetic_release(tmp_path)
    drawn, annualised = [
        simulate(release, SCENARIOS["B"], year=2026, engine=engine, sdlt_method=method)
        for method in ("drawn", "annualised")
    ]
    # 0.8 x (0.25 x half the tax + 0.75 x the tax), on taxes of £8,000 and £500.
    charge = [5_600.0, 350.0, 0, 0, 0, 0]
    assert annualised.main_home_sdlt_totals == pytest.approx(
        {"annualised": 10 * 5_950, "drawn": 10 * 8_000}
    )
    assert drawn.main_home_sdlt_totals is None
    np.testing.assert_allclose(annualised.arrays["sdlt_annualised"], charge)
    np.testing.assert_allclose(
        annualised.arrays["baseline_net_income"] - drawn.arrays["baseline_net_income"],
        [8_000 - 5_600, -350, 0, 0, 0, 0],
    )
    weight, land = annualised.arrays["weight"], annualised.arrays["land_value"]
    replaced = council_tax_removed(engine.households).to_numpy() + charge
    rate = weight @ replaced / (weight @ land)
    assert annualised.swap.rate == pytest.approx(rate)
    np.testing.assert_allclose(change_in(annualised), replaced - rate * land, atol=0.01)
    assert_revenue_neutral(annualised)
    assert annualised.closed_form_gap < 0.01
    assert (drawn.sdlt_method, annualised.sdlt_method) == ("drawn", "annualised")
    # Households rank on income before the drawn charge, spread over a scale of 1.2.
    np.testing.assert_allclose(
        annualised.arrays["equivalised_net_income"] - drawn.arrays["equivalised_net_income"],
        [8_000 / 1.2, 0, 0, 0, 0, 0],
    )


def test_this_years_buyers_rank_on_income_before_the_drawn_charge(tmp_path):
    engine = SyntheticEngine()
    engine.households["stamp_duty_land_tax"] = [60_000.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    # The buyer has the highest income before the charge and the lowest after it.
    engine.households["equiv_household_net_income"] = [5.0, 10.0, 20.0, 30.0, 40.0, 50.0]
    release = synthetic_release(tmp_path)

    def tenths(scenarios, method):
        results = simulate_scenarios(
            release, scenarios, year=2026, engine=engine, sdlt_method=method, allow_sdlt_gap=True
        )
        return [list(result.arrays["income_tenth"]) for result in results]

    both = list(SCENARIOS.values())
    first, second = tenths(both, "annualised")
    assert first == second and first[0] == 10
    # Nothing is added back where the drawn charge stays, or isn't replaced.
    assert tenths(both, "drawn")[1][0] == tenths(both[:1], "annualised")[0][0] == 1


def test_income_after_the_reform_has_neither_stamp_duty_charge(tmp_path):
    engine = SyntheticEngine()
    result = simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    reformed = SyntheticRun(engine.households, engine.persons, engine.calls[1]["reform"])
    np.testing.assert_allclose(
        result.arrays["reform_net_income"], reformed.calculate("household_net_income"), atol=0.01
    )


PURCHASE_INPUTS = ("main_residence_purchase_probability", "main_residence_first_purchase_share")


@pytest.mark.parametrize("column", PURCHASE_INPUTS)
def test_annualised_sdlt_needs_both_purchase_inputs(tmp_path, column):
    engine, release = SyntheticEngine(), synthetic_release(tmp_path)
    # A synthetic run answers None for a column the dataset lacks.
    engine.households = engine.households.drop(columns=column)
    with pytest.raises(ValueError, match=f"{column}.*dataset lacks.*'drawn'"):
        simulate(release, SCENARIOS["B"], year=2026, engine=engine)
    assert len(engine.calls) == 1
    assert simulate(
        release, SCENARIOS["B"], year=2026, engine=engine, sdlt_method="drawn"
    ).sdlt_method == "drawn"


def test_most_owners_need_a_chance_even_if_the_totals_match(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[1, ["household_weight", "stamp_duty_land_tax"]] = [40.0, 0.0]
    # An owner outside the area stamp duty covers doesn't count.
    engine.households.loc[2, "tenure_type"] = "OWNED_OUTRIGHT"
    engine.households["main_residence_purchase_probability"] = [1.0, 0.0, 0.5, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="only 20.0% of owners.*at least 50%.*'drawn'"):
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)


def test_no_first_time_buyers_is_a_valid_share(tmp_path):
    engine = SyntheticEngine()
    engine.households["main_residence_first_purchase_share"] = 0.0
    result = simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    np.testing.assert_allclose(result.arrays["sdlt_annualised"], [400, 400, 0, 0, 0, 0])


def test_annualised_sdlt_needs_an_owner_where_it_applies(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[[0, 1], "region"] = "WALES"
    with pytest.raises(ValueError, match="no owner in the swap lives where stamp duty applies"):
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)


@pytest.mark.parametrize("chance, ratio", [(0.05, "0.044"), (0.8, "3.5")])
def test_annualised_and_drawn_totals_must_be_close(tmp_path, chance, ratio):
    engine = SyntheticEngine()
    engine.households["main_residence_purchase_probability"] = [chance, chance, 0, 0, 0, 0]
    if chance > 0.5:
        # The one buyer drawn stands for few households.
        engine.households.loc[1, ["household_weight", "stamp_duty_land_tax"]] = [40.0, 0.0]
    release = synthetic_release(tmp_path)
    with pytest.raises(ValueError, match=f"is {ratio} times the drawn charge, outside 0.5 to 2.0"):
        simulate(release, SCENARIOS["B"], year=2026, engine=engine)
    result = simulate(
        release, SCENARIOS["B"], year=2026, engine=engine, allow_sdlt_gap=True
    )
    totals = result.main_home_sdlt_totals
    assert totals["annualised"] / totals["drawn"] == pytest.approx(float(ratio), rel=0.02)


def test_a_draw_without_buyers_only_warns(tmp_path):
    engine = SyntheticEngine()
    engine.households["stamp_duty_land_tax"] = 0.0
    with pytest.warns(UserWarning, match="no owner was drawn"):
        result = simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    assert result.main_home_sdlt_totals == pytest.approx({"annualised": 7_000, "drawn": 0})


def test_a_tenant_with_a_chance_is_not_charged(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[4, "main_residence_purchase_probability"] = 0.8
    result = simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)
    np.testing.assert_allclose(result.arrays["sdlt_annualised"], [350, 350, 0, 0, 0, 0])


def test_a_tenant_drawn_as_a_buyer_stops_only_the_annualised_swap(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[4, "stamp_duty_land_tax"] = 100.0
    release = synthetic_release(tmp_path)
    with pytest.raises(ValueError, match="isn't an owner"):
        simulate(release, SCENARIOS["B"], year=2026, engine=engine)
    # The dense build in use draws buyers at random, tenants included.
    for scenario in SCENARIOS.values():
        result = simulate(release, scenario, year=2026, engine=engine, sdlt_method="drawn")
        np.testing.assert_allclose(
            result.arrays["main_home_sdlt_in_income"], [500, 500, 0, 0, 100, 0]
        )


@pytest.mark.parametrize("scenario", ["A", "B"])
def test_a_charge_that_does_not_split_stops_every_run(tmp_path, monkeypatch, scenario):
    calculate = SyntheticRun.calculate

    def with_a_lower_charge(run, variable, *args, **kwargs):
        values = calculate(run, variable, *args, **kwargs)
        return values * 0.5 if variable == "main_residence_sdlt_if_other_purchase" else values

    monkeypatch.setattr(SyntheticRun, "calculate", with_a_lower_charge)
    with pytest.raises(ValueError, match="doesn't split"):
        simulate(
            synthetic_release(tmp_path), SCENARIOS[scenario], year=2026,
            engine=SyntheticEngine(), sdlt_method="drawn",
        )


def test_owners_left_out_with_northern_ireland_cannot_supply_the_inputs(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[0, ["region", "constituency_code_oa"]] = [
        "NORTHERN_IRELAND", "N05000001"
    ]
    engine.households.loc[1, "main_residence_purchase_probability"] = 0.0
    with pytest.raises(ValueError, match="only 0.0% of owners"):
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)


@pytest.mark.parametrize("value", [-0.1, 1.1, float("nan")])
def test_purchase_inputs_must_be_shares(tmp_path, value):
    engine = SyntheticEngine()
    engine.households.loc[5, "main_residence_purchase_probability"] = value
    with pytest.raises(ValueError, match="main_residence_purchase_probability.* must be"):
        simulate(synthetic_release(tmp_path), SCENARIOS["B"], year=2026, engine=engine)


def test_an_unknown_sdlt_method_is_refused_before_any_run(tmp_path):
    engine = SyntheticEngine()
    with pytest.raises(ValueError, match="unknown stamp duty method"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine,
                 sdlt_method="average")
    assert not engine.calls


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
        ("gov.contrib.abolish_council_tax", "does not match the replaced taxes"),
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


def test_uk_adapter_reads_the_programme_registry(monkeypatch):
    # A synthetic programme registry, without importing a real engine.
    system = SimpleNamespace(parameters=lambda year: year)
    run = _PolicyEngineUKRun(SimpleNamespace(tax_benefit_system=system), 2028, None, 2023)
    programs = ModuleType("policyengine_uk.programs")
    programs.budget_programs = lambda: [
        SimpleNamespace(variable=variable, budget=budget, dropped_when=switch)
        for variable, budget, switch in [
            ("income_tax", "tax", None),
            ("council_tax", "tax", ABOLISH_COUNCIL_TAX),
            ("window_tax", "tax", "gov.contrib.abolish_window_tax"),
            ("council_tax_benefit", "benefit", ABOLISH_COUNCIL_TAX),
        ]
    ]
    in_effect = {"tax": ["income_tax", "council_tax"], "benefit": ["council_tax_benefit"]}

    def budget_variables_in_effect(kind, parameters):
        assert parameters == "2028"  # the stand-in tax system returns the period
        return in_effect[kind]

    programs.budget_variables_in_effect = budget_variables_in_effect
    monkeypatch.setitem(sys.modules, "policyengine_uk.programs", programs)
    dropped = {"council_tax": -1, "council_tax_benefit": 1}
    assert run.terms_dropped_by(ABOLISH_COUNCIL_TAX) == dropped
    assert run.budget_terms() == {"income_tax": -1, "council_tax": -1, "council_tax_benefit": 1}
    in_effect["tax"].remove("council_tax")
    assert run.budget_terms() == {"income_tax": -1, "council_tax_benefit": 1}


def test_uk_adapter_reads_variables_and_corporate_revenues_for_its_year():
    asked = []

    def parameters(period):
        asked.append(period)
        revenue = {
            use: SimpleNamespace(corporate=SimpleNamespace(revenue=amount))
            for use, amount in [("residential", 3.0), ("non_residential", 8.0)]
        }
        duty = SimpleNamespace(statistics=SimpleNamespace(**revenue))
        return SimpleNamespace(gov=SimpleNamespace(hmrc=SimpleNamespace(stamp_duty=duty)))

    def calculate(variable, year, map_to):
        asked.append((variable, year, map_to))
        return pd.Series([1.0])

    run = _PolicyEngineUKRun(
        SimpleNamespace(
            tax_benefit_system=SimpleNamespace(parameters=parameters), calculate=calculate
        ),
        2028,
        None,
        2023,
    )
    assert run.corporate_sdlt_revenues() == (3.0, 8.0)
    assert list(run.calculate("pension_contributions")) == [1.0]
    run.calculate("age", map_to="person")
    assert asked == ["2028", ("pension_contributions", 2028, "household"), ("age", 2028, "person")]


def fake_engine_package(monkeypatch, household):
    """Stand-ins for the engine package and its file loader."""
    package, data = ModuleType("policyengine_uk"), ModuleType("policyengine_uk.data")
    simulations, paths = [], []

    def load(file_path):
        paths.append(file_path)
        return SimpleNamespace(time_period="2023", household=household.copy())

    package.Microsimulation = lambda **kwargs: simulations.append(kwargs)
    data.UKSingleYearDataset = load
    isa_income = ModuleType("policyengine_uk.data.isa_income")
    isa_income.MISSING_CONTRACT = object()
    isa_income.read_h5_contract = lambda path: {}
    monkeypatch.setitem(sys.modules, "policyengine_uk", package)
    monkeypatch.setitem(sys.modules, "policyengine_uk.data", data)
    monkeypatch.setitem(sys.modules, "policyengine_uk.data.isa_income", isa_income)
    return simulations, paths


def test_the_real_engine_loads_the_file_and_reforms_the_analysis_year(monkeypatch):
    simulations, paths = fake_engine_package(monkeypatch, pd.DataFrame({"household_id": [1]}))
    for dataset_year, reform in ((None, None), (2023, {"a.b": 0.01})):
        PolicyEngineUKEngine().run("x.h5", year=2026, dataset_year=dataset_year, reform=reform)
    baseline, reformed = simulations
    assert paths == ["x.h5", "x.h5"]
    assert "reform" not in baseline
    assert reformed["reform"] == {"a.b": {"2026-01-01.2026-12-31": 0.01}}


def test_the_real_engine_refuses_a_year_that_differs_from_the_file(monkeypatch):
    simulations, _ = fake_engine_package(monkeypatch, pd.DataFrame({"household_id": [1]}))
    with pytest.raises(ValueError, match="dataset_year is 2024, but the file holds 2023"):
        PolicyEngineUKEngine().run("x.h5", year=2026, dataset_year=2024, reform=None)
    assert not simulations


def test_a_manifest_without_a_dataset_year_leaves_the_year_to_the_file(tmp_path):
    release = synthetic_release(tmp_path)
    release = replace(release, manifest=replace(release.manifest, dataset_year=None))
    engine = SyntheticEngine()
    simulate(release, SCENARIOS["A"], year=2026, engine=engine)
    assert [call["dataset_year"] for call in engine.calls] == [None, None]


def test_the_supplied_share_counts_only_flagged_home_land(tmp_path):
    engine = SyntheticEngine()
    # An amount without the flag isn't used by the model, so it doesn't count.
    engine.households.loc[2, "main_residence_land_value"] = 90_000.0
    result = simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine)
    # Two clones of weight 10, each with £200,000 supplied.
    assert result.supplied_home_land_share == pytest.approx(
        2 * 10 * 200_000 / result.swap.land_base
    )


def test_the_home_land_factor_reaches_every_run(tmp_path):
    engine = SyntheticEngine()
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine,
        home_land_factor=0.933,
    )
    assert result.home_land_factor == 0.933
    assert [call["home_land_factor"] for call in engine.calls] == [0.933, 0.933]


@pytest.mark.parametrize("factor", [0.0, -1.0, float("nan"), float("inf")])
def test_an_unusable_home_land_factor_is_refused(tmp_path, factor):
    engine = SyntheticEngine()
    with pytest.raises(ValueError, match="home land factor"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026, engine=engine,
                 home_land_factor=factor)
    assert not engine.calls


def test_northern_ireland_is_excluded_from_both_sides_of_the_swap(tmp_path):
    engine = SyntheticEngine()
    engine.households.loc[0, ["region", "constituency_code_oa"]] = [
        "NORTHERN_IRELAND", "N05000001"
    ]
    engine.households.loc[0, "corporate_sdlt"] = 500
    release = synthetic_release(tmp_path)
    result = simulate(release, SCENARIOS["B"], year=2026, engine=engine,
                      northern_ireland="exclude", sdlt_method="drawn")
    remaining = engine.households.iloc[1:]
    assert result.swap.rate == pytest.approx(expected_rate(remaining, replaces_sdlt=True))
    assert result.swap.land_base == remaining["household_weight"] @ remaining["land_value"]
    assert list(result.arrays["constituency"]) == list(remaining["constituency_code_oa"])

    # Ranked over the UK's weight of 120. Over the 110 left, 7 would be 8 and 6 be 7.
    assert list(result.arrays["income_tenth"]) == [10, 7, 7, 3, 3]
    assert list(result.arrays["wealth_tenth"]) == [10, 2, 2, 6, 6]


def replace_rates(tmp_path, households, scenario="A", engine=SyntheticEngine, **kwargs):
    engine = engine(households)
    result = simulate(
        synthetic_release(tmp_path), SCENARIOS[scenario], year=2026, engine=engine,
        northern_ireland="replace_domestic_rates", **kwargs,
    )
    return result, engine


@pytest.mark.parametrize(
    "scenario, method", [("A", "annualised"), ("B", "annualised"), ("B", "drawn")]
)
def test_replacing_domestic_rates_keeps_northern_ireland_on_both_sides(
    tmp_path, scenario, method
):
    households = with_northern_ireland(synthetic_microcosm_households()[0])
    result, engine = replace_rates(tmp_path, households, scenario, sdlt_method=method)
    arrays, weights = result.arrays, households["household_weight"].to_numpy()
    assert list(arrays["constituency"]) == list(households["constituency_code_oa"])
    np.testing.assert_array_equal(arrays["domestic_rates"], [900, 900, 0, 0, 0, 0])
    # £1,200 and -£200 of council tax for the other two sources. The one owner is
    # in Northern Ireland, so stamp duty is all from there: £500 drawn, or £350.
    duty = {"A": 0, "B": 500 if method == "drawn" else 350}[scenario]
    replaced = np.array([900 + duty] * 2 + [1_200] * 2 + [-200] * 2)
    assert result.swap.revenue_replaced == pytest.approx(weights @ replaced)
    assert result.swap.land_base == weights @ households["land_value"]
    np.testing.assert_allclose(
        arrays["reform_net_income"] - arrays["baseline_net_income"],
        replaced - result.swap.rate * households["land_value"], atol=0.01,
    )
    assert_revenue_neutral(result)
    [national] = [row for row in build_internal_table(arrays) if row["table"] == "national"]
    assert (national["code"], national["name"]) == ("K02000001", "United Kingdom")
    assert national["mean_net_change_gbp"] == pytest.approx(0, abs=0.01)
    assert result.swap.scenario.id == SCENARIOS[scenario].id
    assert result.swap.scenario.replaces == (*SCENARIOS[scenario].replaces, "domestic_rates")
    assert result.swap.scenario.label.endswith("and domestic rates in Northern Ireland")


def test_leaving_northern_ireland_out_ignores_its_rates(tmp_path):
    households = with_northern_ireland(synthetic_microcosm_households()[0])
    release = synthetic_release(tmp_path)
    with_rates, without = (
        simulate(release, SCENARIOS["B"], year=2026, engine=SyntheticEngine(each),
                 sdlt_method="drawn")
        for each in (households, households.drop(columns="domestic_rates"))
    )
    assert with_rates.swap.rate == without.swap.rate
    assert with_rates.swap.scenario == SCENARIOS["B"]
    assert "domestic_rates" not in with_rates.arrays
    for name in ("land_value", "constituency", "land_value_tax"):
        np.testing.assert_array_equal(with_rates.arrays[name], without.arrays[name])


@pytest.mark.parametrize(
    "rates, message",
    [
        ([900, 900, 0, 0, 1, 0], "1 households outside Northern Ireland"),
        ([900, -1, 0, 0, 0, 0], "non-negative"),
        ([0] * 6, "no household in Northern Ireland pays"),
        (None, "no 'domestic_rates' column"),
    ],
)
def test_unusable_domestic_rates_stop_the_run_after_the_baseline(tmp_path, rates, message):
    households = with_northern_ireland(synthetic_microcosm_households()[0])
    if rates is None:
        households = households.drop(columns="domestic_rates")
    else:
        households["domestic_rates"] = np.array(rates, dtype=float)
    engine = SyntheticEngine(households)
    with pytest.raises(ValueError, match=message):
        replace_rates(tmp_path, households, engine=lambda _: engine)
    assert len(engine.calls) == 1


def test_a_household_with_both_taxes_in_northern_ireland_is_refused(tmp_path):
    households = with_northern_ireland(synthetic_microcosm_households()[0])
    households.loc[households["region"] == "NORTHERN_IRELAND", "council_tax"] = 100.0
    with pytest.raises(ValueError, match="have council tax too"):
        replace_rates(tmp_path, households)


def test_an_engine_that_keeps_domestic_rates_is_refused(tmp_path):
    class KeepingEngine(SyntheticEngine):
        def run(self, *args, zero_domestic_rates=False, **kwargs):
            return super().run(*args, **kwargs)

    households = with_northern_ireland(synthetic_microcosm_households()[0])
    with pytest.raises(ValueError, match="must zero 'domestic_rates'"):
        replace_rates(tmp_path, households, engine=KeepingEngine)


def test_every_transition_design_uses_the_same_rate_with_domestic_rates(tmp_path):
    households = with_northern_ireland(synthetic_microcosm_households()[0])
    result, _ = replace_rates(tmp_path, households)
    for name in ("deferral", "phase_in", "alternative_rates"):
        design = run_from_file(result.arrays, DEFAULT_PARAMS_DIR / f"{name}.json")
        assert design.swap.rate == result.swap.rate


def test_an_unknown_northern_ireland_setting_is_refused(tmp_path):
    with pytest.raises(ValueError, match="unknown Northern Ireland setting"):
        simulate(synthetic_release(tmp_path), SCENARIOS["A"], year=2026,
                 engine=SyntheticEngine(), northern_ireland="include")


def test_uk_tenths_use_household_weight_and_keep_ties_together():
    values = np.array([1, 2, 3, 2, 4])
    weights = np.array([1, 4, 1, 3, 1])
    expected = np.array([1, 5, 9, 5, 10])
    for order in [np.arange(5), np.array([4, 3, 2, 0, 1])]:
        np.testing.assert_array_equal(
            weighted_tenths(values[order], weights[order]), expected[order]
        )
    assert list(weighted_tenths([0, 1], [2, 8])) == [2, 7]


@pytest.mark.parametrize("weight", [1, 0.7, 5e-324, 1e308])
def test_equal_weights_give_the_same_tenths_at_any_scale(weight):
    assert list(weighted_tenths([1, 2, 3, 4, 5], [weight] * 5)) == [2, 4, 6, 8, 10]


@settings(max_examples=200, deadline=None)
@given(
    households=st.lists(
        st.tuples(st.integers(0, 9), st.integers(0, 1_000)), min_size=1, max_size=40
    ).filter(lambda rows: any(weight for _, weight in rows)),
    scale=st.floats(1e-3, 1e3),
    dtype=st.sampled_from([np.float32, np.float64]),
)
# Midpoints on a boundary that rounding would put just below it.
@example([(0, 1), (1, 3), (2, 1)], 1.0, np.float64)
@example([(0, 1), (1, 1), (2, 3)], 0.1, np.float32)
# A midpoint that rescaling in 32-bit floats moves by more than 2**-26 of the
# total, and one that really is just below a boundary.
@example([(0, 407), (1, 37), (2, 319), (3, 88)], 713.4782284854995, np.float32)
@example([(0, 19_998), (1, 80_002)], 1.0, np.float64)
def test_tenths_match_whole_number_arithmetic_at_any_scale(households, scale, dtype):
    values, weights = zip(*households)
    total = sum(weights)
    expected = []
    for value in values:
        below = sum(weight for other, weight in households if other < value)
        tied = sum(weight for other, weight in households if other == value)
        expected.append(min(10 * (2 * below + tied) // (2 * total) + 1, 10))
    scaled = (np.array(weights) * scale).astype(dtype)
    assert list(weighted_tenths(values, scaled)) == expected


def test_tenths_of_many_households_match_whole_number_arithmetic():
    count = 150_000
    # With this seed no midpoint is close enough to a boundary to count as on it,
    # but adding the weights up in 32-bit floats would move some households.
    weights = np.random.default_rng(145).integers(1, 1_000, count)
    midpoints = 2 * np.cumsum(weights) - weights
    expected = 10 * midpoints // (2 * weights.sum()) + 1
    np.testing.assert_array_equal(weighted_tenths(np.arange(count), weights * 0.7), expected)


@pytest.mark.parametrize(
    "values, weights", [([1, np.nan], [1, 1]), ([1, 2], [1, np.nan]), ([1, 2], [1, np.inf])]
)
def test_tenths_need_finite_values_and_weights(values, weights):
    with pytest.raises(ValueError, match="must be finite"):
        weighted_tenths(values, weights)


@pytest.mark.parametrize("weights", [[], [0.0, 0.0]])
def test_tenths_need_some_weight(weights):
    with pytest.raises(ValueError, match="positive total weight"):
        weighted_tenths(range(len(weights)), weights)
