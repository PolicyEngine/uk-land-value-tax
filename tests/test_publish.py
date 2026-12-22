"""Joint release checks on illustrative synthetic households only."""

import json
import time
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

disclosure = pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.publish import A, B, _components, _levels, publish
from uk_land_value_tax.release import ReleaseManifest, sha256_of
from uk_land_value_tax.simulate import SimulationResult, weighted_tenths
from uk_land_value_tax.swap import SCENARIOS, revenue_neutral_swap

MANIFEST = ReleaseManifest(
    release="synthetic",
    files=(),
    policyengine_version="6.6.0",
    policyengine_uk_version="2.175.0",
    land_dataset_commit="0" * 40,
    illustrative=True,
)


def synthetic_results():
    """One thin seat and four with 84–90 sources, in two regions."""
    seat = np.repeat(np.arange(5), [6, 84, 90, 90, 90])
    n = len(seat)
    i = np.arange(n)
    rng = np.random.default_rng(43)
    income = rng.permutation(i)
    wealth = rng.permutation(i)
    weight = np.ones(n)
    # Just one residential SDLT payer in seat 2.
    duty = np.where((i == 8) | ((i >= 90) & (i < 149)), 60.0, 0.0)
    common = {
        "weight": weight,
        "constituency": np.array([f"E1400000{x + 1}" for x in seat]),
        "region": np.where(seat < 3, "E12000007", "E12000008"),
        "source_household_id": np.array([f"synthetic-source-{x}" for x in i]),
        "baseline_net_income": 20_000.0 + income * 50,
        "equivalised_net_income": income,
        "household_wealth": wealth,
        "income_tenth": weighted_tenths(income, weight),
        "wealth_tenth": weighted_tenths(wealth, weight),
        "land_value": np.full(n, 10_000.0),
        "direct_land_value": np.full(n, 7_500.0),
        "council_tax": np.where(i % 3 == 0, 60.0, 120.0),
        "sdlt_annualised": duty * 0.75,
        "residential_corporate_sdlt": duty * 0.25,
    }
    results = []
    for scenario in SCENARIOS.values():
        swap = revenue_neutral_swap(common, scenario)
        # Equal weights keep the total unchanged. The two errors count
        # as zero individually, even where their difference exceeds one.
        modelled_lvt = swap.land_value_tax.copy()
        offset = 1.0 if scenario.key == "A" else -0.5
        modelled_lvt[:2] += (offset, -offset)
        swap = swap.with_modelled_revenue(weight, modelled_lvt)
        arrays = dict(
            common,
            land_value_tax=modelled_lvt,
            reform_net_income=common["baseline_net_income"] + swap.net_change,
        )
        results.append(SimulationResult(arrays, swap, {}, "land_value", "exclude"))
    return results


def write_synthetic(directory, results, **options):
    return publish(
        results,
        MANIFEST,
        year=2026,
        output_dir=directory,
        constituency_names={"E14000001": "Synthetic East", "N05000001": "Synthetic NI"},
        built_at="2026-01-01T00:00:00Z",
        **options,
    )


@pytest.fixture(scope="module")
def published(tmp_path_factory):
    results = synthetic_results()
    paths = write_synthetic(tmp_path_factory.mktemp("synthetic"), results)
    return results, paths, pd.read_csv(paths["results"])


def test_valid_public_files(published):
    results, paths, frame = published
    assert disclosure.validate_public(paths["results"]) == []
    meta = json.loads(paths["meta"].read_text())
    assert meta["illustrative"] is True
    assert meta["schema_version"] == "2"
    assert meta["results_sha256"] == sha256_of(paths["results"])
    assert meta["company_land_share"] == 0.25
    assert meta["northern_ireland"] == "exclude"
    counts = meta["disclosure"].pop("protection_counts")
    assert counts and counts[-1]["primary"] > 0
    for step in counts:
        assert step["primary"] == sum(
            step[k]
            for k in (
                "arithmetic_failed",
                "allocations_passed",
                "solver_passed",
                "solver_failed",
                "unresolved",
            )
        )
        assert step["solver_calls"] <= 2048
        assert 0 <= step["fallbacks"] <= step["primary"]
    assert counts[-1]["primary"] == counts[-1]["allocations_passed"] + counts[-1]["solver_passed"]
    assert meta["disclosure"] == {
        "min_sources": 10,
        "min_n_eff": 10.0,
        "max_top_share": 0.5,
        "min_rest_share": 0.1,
        "interval": 0.9,
        "noise": False,
        "protection_households": 10,
        "time_budget_s": 1200,
        "node_limit": 128,
        "solver_call_limit": 2048,
        "solver_record_limit": 5000,
        "allocation_step_limit": 10000,
        "candidate_limit": 8,
        "stalled_rounds": 4,
    }
    assert not frame.area_code.str.startswith("N").any()
    other = frame.loc[frame.reform.str.endswith(".other") & (frame.tier != "withheld")]
    assert not other.empty
    assert (other[["value", "lo", "hi"]] == 0).all().all()
    national = frame[frame.level.str.startswith("national")]
    assert set(national.area_name) == {"Great Britain"}
    assert set(national[national.level == "national"].area_code) == {"K03000001"}
    for axis in ("income", "wealth"):
        tenths = national[national.level == f"national_by_{axis}"]
        assert set(tenths.area_code) == {f"K03000001|{i}" for i in range(1, 11)}
        groups = national[national.level == f"national_by_{axis}_group"]
        assert set(groups.area_code) == {f"K03000001|{g}" for g in ("lower", "middle", "upper")}
    assert set(frame.loc[frame.area_code == "E14000001", "area_name"]) == {"Synthetic East"}
    assert "constituency_by_wealth" not in set(frame.level)
    assert "constituency_by_income" in set(frame.level)
    assert set(frame.level) == set(_levels(results[0].arrays)[0])
    assert set(frame.loc[frame.level.str.contains("_by_"), "outcome"]) == {
        "average_change",
        "share_gaining",
        "share_losing",
    }
    assert set(frame.loc[~frame.reform.isin([A, B]), "outcome"]) == {"average_change"}
    assert {p.name for p in paths["results"].parent.iterdir()} == {
        "results.csv",
        "results.meta.json",
    }
    assert "n_sources" not in frame.columns
    assert '"n_sources"' not in paths["meta"].read_text()
    for path in paths.values():
        public = path.read_text()
        for private in (
            "synthetic-source-",
            "household_id",
            '"n_eff"',
            "exact_value",
            "private_reason",
            "distinct_survey_households",
            "withheld_by_level",
        ):
            assert private not in public
    for result, info in zip(results, meta["scenarios"]):
        assert info["revenue_neutral"] is True
        assert info["revenue_relative_gap"] == result.swap.revenue_relative_gap
        assert info["revenue_relative_gap"] <= info["revenue_relative_tolerance"] == 1e-6
        assert info["max_abs_other_gbp"] == {A: 1.0, B: 0.5}[info["reform"]]
        components = _components(result)
        assert info["components"] == list(components)
        np.testing.assert_allclose(
            sum(components.values()),
            result.arrays["reform_net_income"] - result.arrays["baseline_net_income"],
        )


@pytest.mark.parametrize("index", [0, 1])
def test_publish_requires_revenue_neutral_swaps(tmp_path, index):
    results = synthetic_results()
    swap = replace(results[index].swap, revenue_relative_gap=0.01)
    results[index] = replace(results[index], swap=swap)
    with pytest.raises(ValueError, match="revenue-neutral"):
        write_synthetic(tmp_path, results)
    assert not list(tmp_path.iterdir())


def test_publish_rechecks_household_changes_even_if_the_run_was_checked(tmp_path):
    results = synthetic_results()
    # Keep the engine's total and .other unchanged so only the closed form fails.
    results[1].arrays["reform_net_income"][2:4] += (25, -25)
    results[1].arrays["land_value_tax"][2:4] += (-25, 25)
    with pytest.raises(ValueError, match="closed-form tolerance"):
        write_synthetic(tmp_path, results)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("index", [0, 1])
def test_publish_checks_other_even_when_engine_revenue_matches(tmp_path, index):
    results = synthetic_results()
    result = results[index]
    # Keep the closed-form income changes and move tax between households.
    result.arrays["land_value_tax"][2:5] += (-8, 5, 3)
    swap = result.swap.with_modelled_revenue(
        result.arrays["weight"], result.arrays["land_value_tax"]
    )
    assert swap.revenue_relative_gap == 0
    results[index] = replace(result, swap=swap)
    with pytest.raises(ValueError, match=rf"{swap.scenario.id}\.other.*8\.0 GBP.*3 households"):
        write_synthetic(tmp_path, results)
    assert not list(tmp_path.iterdir())


def test_publish_requires_change_tolerance_to_cover_other(tmp_path, monkeypatch):
    # Simulate a release with a lower floor than the current layer allows.
    release = disclosure.Release()
    release.settings = release.settings.model_copy(update={"change_tolerance": 0.5})
    monkeypatch.setattr("uk_land_value_tax.publish.Release", lambda **kwargs: release)
    with pytest.raises(ValueError, match="change_tolerance must be at least"):
        write_synthetic(tmp_path, synthetic_results())
    assert not list(tmp_path.iterdir())


def test_scenario_means_equal_their_signed_components(published):
    results, _, frame = published
    national = frame.loc[(frame.level == "national") & (frame.outcome == "average_change")]
    means = national.set_index("reform").value
    for result in results:
        reform = result.swap.scenario.id
        parts = _components(result)
        # The synthetic national means fall exactly on the layer's rounding grid.
        for name, values in parts.items():
            assert means[name] == pytest.approx(np.average(values, weights=result.arrays["weight"]))
        assert means[reform] == pytest.approx(sum(means[name] for name in parts))
        assert means[f"{reform}.land_value_tax"] < 0
        assert means[f"{reform}.council_tax"] > 0
        assert means[f"{reform}.other"] == 0
    assert means[f"{B}.stamp_duty"] > 0


def test_seat_groups_are_withheld_as_a_whole_per_family(published):
    _, _, frame = published
    groups = frame.loc[frame.level == "constituency_by_income"]
    seat = groups.area_code.str.partition("|")[0]
    hidden = groups.tier == "withheld"
    for _, family in hidden.groupby([seat, groups.reform, groups.outcome]):
        assert family.all() or not family.any()
    for outcome in ("share_gaining", "share_losing"):
        assert hidden[groups.outcome == outcome].any()


def test_two_margins_and_total_do_not_recover_hidden_changes(published):
    results, _, frame = published
    labels, _ = _levels(results[0].arrays)
    determined = []
    for reform in (A, B):
        for outcome in ("average_change", "share_gaining", "share_losing"):
            rows = frame[(frame.outcome == outcome) & (frame.reform == reform)]
            # Give the reader exact sums and denominators. A hidden sum is
            # recoverable iff its selector lies in the row space of the
            # public sums. Include all geographic totals and both margins.
            selectors = np.array([labels[r.level] == r.area_code for r in rows.itertuples()], float)
            hidden = rows.tier.to_numpy() == "withheld"
            assert hidden.any() and (~hidden).any()
            known = selectors[~hidden]
            unknown = selectors[hidden]
            residual = unknown - unknown @ np.linalg.pinv(known) @ known
            recovered = np.linalg.norm(residual, axis=1) < 1e-7
            for row in rows[hidden][recovered].itertuples():
                determined.append((reform, outcome, row.level, row.area_code))
    assert not determined, str(determined)


def test_a_region_minus_public_seats_does_not_reveal_the_thin_seat(published):
    results, _, frame = published
    # Give the reader exact values and denominators, without rounding.
    data = results[0].arrays
    means = frame[(frame.outcome == "average_change") & (frame.reform == f"{A}.council_tax")]
    thin = "E14000001"
    region = "E12000007"
    assert means.loc[means.area_code == thin, "tier"].item() == "withheld"
    assert means.loc[means.area_code == region, "tier"].item() != "withheld"
    public = means.loc[(means.level == "constituency") & (means.tier != "withheld"), "area_code"]
    inside = data["region"] == region
    shown = inside & np.isin(data["constituency"], public)
    total = data["weight"] * data["council_tax"]
    remainder = total[inside].sum() - total[shown].sum()
    assert remainder > total[data["constituency"] == thin].sum()


def test_thin_component_cannot_be_recovered_by_subtracting_other_parts(published):
    _, _, frame = published
    rows = frame[(frame.outcome == "average_change") & (frame.area_code == "E14000002")]
    hidden = set(rows.loc[rows.tier == "withheld", "reform"])
    assert f"{B}.stamp_duty" in hidden
    assert {B, f"{B}.council_tax", f"{B}.land_value_tax", f"{B}.other"} & hidden
    if f"{B}.council_tax" in hidden:
        assert f"{A}.council_tax" in hidden


def test_a_slower_clock_gives_the_same_csv_or_stops_publication(published, tmp_path, monkeypatch):
    results, paths, _ = published
    now = 0.0
    tick = 0.01

    def slow_clock():
        nonlocal now
        now += tick
        return now

    monkeypatch.setattr(time, "monotonic", slow_clock)
    repeated = write_synthetic(tmp_path / "slow", results)
    assert repeated["results"].read_bytes() == paths["results"].read_bytes()
    tick = 1300.0
    with pytest.raises(disclosure.DisclosureError, match="time limit during setup"):
        write_synthetic(tmp_path / "stopped", results)
    assert not (tmp_path / "stopped" / "results.csv").exists()


def test_record_order_and_prior_publication(published, tmp_path):
    results, paths, frame = published
    from uk_land_value_tax.release_checks import read_prior

    prior = read_prior(paths["results"])
    assert len(prior[0].cells) == (frame.tier != "withheld").sum()
    order = np.random.default_rng(5).permutation(len(results[0].arrays["weight"]))
    shuffled = [
        replace(r, arrays={key: value[order] for key, value in r.arrays.items()}) for r in results
    ]
    again = write_synthetic(tmp_path, shuffled, prior_public=paths["results"])
    for key in paths:
        assert paths[key].read_bytes() == again[key].read_bytes()


def test_real_flag_and_private_audit_guard(tmp_path):
    out = tmp_path / "public"
    with pytest.raises(ValueError, match="confirm-public"):
        publish([], replace(MANIFEST, illustrative=False), year=2026, output_dir=out)
    with pytest.raises(ValueError, match="separate"):
        write_synthetic(out, [], audit_dir=out / "audit")
    assert not out.exists()


def test_private_summary_is_by_level_and_reform(published, tmp_path, monkeypatch):
    from uk_land_value_tax.publish import _write_audit

    _, _, frame = published
    directory = tmp_path / "private"
    directory.mkdir()
    (directory / ".git").mkdir()
    release = disclosure.Release()
    with pytest.raises(disclosure.DisclosureError, match="git repository"):
        _write_audit(release, frame, directory)
    assert not list(directory.glob("*.csv"))

    # The test workspace itself can be a worktree. Stub only the writer
    # after testing its real refusal above.
    monkeypatch.setattr(release, "write_audit", lambda folder: folder / "disclosure_audit.csv")
    _write_audit(release, frame, directory)
    summary = pd.read_csv(directory / "withheld_by_level_and_reform.csv")
    assert list(summary.columns) == ["level", "reform", "withheld"]
    assert summary.withheld.sum() == (frame.tier == "withheld").sum()
