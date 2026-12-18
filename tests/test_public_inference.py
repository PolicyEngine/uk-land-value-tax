"""Exercise public-file inference and the stronger case of known household weights."""

import json

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.publish import A, B, _components, _levels, publish
from uk_land_value_tax.release import ReleaseManifest
from uk_land_value_tax.simulate import SimulationResult, weighted_tenths
from uk_land_value_tax.swap import SCENARIOS, revenue_neutral_swap


def synthetic_world(seed, seats_per_region):
    """Three regions with cross-seat clones, thin groups and unequal LVT support."""
    rng = np.random.default_rng(seed)
    m = seats_per_region
    counts = rng.integers(55, 108, size=3 * m)
    counts[[0, m, -1]] = [30, 35, 300]
    targets = [m - 1, 2 * m - 1, 3 * m - 2]
    counts[targets] = 40
    seat = np.repeat(np.arange(3 * m), counts)
    n = len(seat)
    i = np.arange(n)
    slot = i - (counts.cumsum() - counts)[seat]
    clones = (slot == 0) & ~np.isin(seat, targets)
    ids = np.where(clones, 0, i)
    weight = np.ones(n)
    income = rng.permutation(i).astype(float)
    wealth = rng.permutation(i).astype(float)
    income[(seat == 1) & (slot >= 3)] = rng.uniform(0.4, 0.6, size=counts[1] - 3) * n
    council = np.full(n, 1000.0)
    duty = np.full(n, 500.0)
    tax = np.where(slot % 2 == 0, rng.uniform(1200, 1750, n), rng.uniform(200, 720, n))
    for values in (income, wealth, tax):
        values[clones] = values[0]
    # Ten households exceed the contribution threshold at B's rate,
    # but only eight, nine or six do at A's lower rate.
    for target, k in zip(targets, [8, 9, 6]):
        tax[seat == target] = np.r_[np.full(k, 24000 / k), np.full(10 - k, 0.9), np.zeros(30)]
    flex = ~np.isin(seat, targets) & (slot % 2 == 1)
    tax[flex] += (council.sum() - tax.sum()) / flex.sum()
    common = {
        "weight": weight,
        "constituency": np.array([f"E14{x + 1:06d}" for x in seat]),
        "region": np.array([f"E1200000{x // m + 1}" for x in seat]),
        "source_household_id": np.array([f"source-{x}" for x in ids]),
        "baseline_net_income": 30000 + income * 10,
        "equivalised_net_income": income,
        "household_wealth": wealth,
        "income_tenth": weighted_tenths(income, weight),
        "wealth_tenth": weighted_tenths(wealth, weight),
        "land_value": tax * 100,
        "direct_land_value": tax * 75,
        "council_tax": council,
        "sdlt_annualised": duty * 0.75,
        "residential_corporate_sdlt": duty * 0.25,
    }
    results = []
    for scenario in SCENARIOS.values():
        swap = revenue_neutral_swap(common, scenario)
        swap = swap.with_modelled_revenue(weight, swap.land_value_tax)
        arrays = dict(
            common,
            land_value_tax=swap.land_value_tax,
            reform_net_income=common["baseline_net_income"] + swap.net_change,
        )
        results.append(SimulationResult(arrays, swap, {}, "land_value", "exclude"))
    return results


def infer_public_cells(csv, meta):
    """Substitute across packages, proportional parts and shares without denominators."""
    scenarios = json.loads(meta.read_text())["scenarios"]
    rates = {s["reform"]: s["lvt_rate"] for s in scenarios}
    a, b = rates
    # Each equation sums to zero. Scaling one land charge by the ratio of
    # the public rates can unlock first the council tax, then the duty.
    equations = [
        {f"{a}.land_value_tax": rates[b], f"{b}.land_value_tax": -rates[a]},
        {f"{a}.council_tax": 1, f"{b}.council_tax": -1},
    ]
    for scenario in scenarios:
        equations.append({scenario["reform"]: -1, **dict.fromkeys(scenario["components"], 1)})
    rows = pd.read_csv(csv)
    means = rows[(rows.outcome == "average_change") & ~rows.level.str.contains("_by_")]
    guesses = {}
    for (level, area), cells in means.groupby(["level", "area_code"]):
        shown = cells[cells.tier != "withheld"]
        values = dict(zip(shown.reform, shown.value))
        while True:
            previous = len(values)
            for equation in equations:
                missing = equation.keys() - values.keys()
                if len(missing) == 1:
                    key = missing.pop()
                    total = sum(c * values[k] for k, c in equation.items() if k != key)
                    values[key] = -total / equation[key]
                    guesses[level, area, key, "average_change"] = values[key]
            if len(values) == previous:
                break
    shares = rows[rows.outcome.str.startswith("share_")]
    # A national share with an interval fixed at an endpoint gives that
    # same share in every constituent area, even without any weights.
    national = shares[shares.level == "national"]
    for row in national.itertuples():
        if row.value in (0, 1) and row.lo == row.value == row.hi:
            targets = shares[
                (shares.reform == row.reform)
                & (shares.outcome == row.outcome)
                & (shares.tier == "withheld")
            ]
            for target in targets.itertuples():
                guesses[target.level, target.area_code, row.reform, row.outcome] = row.value
    for key, cells in shares.groupby(["level", "area_code", "reform"]):
        hidden = cells.tier == "withheld"
        if len(cells) == 3 and hidden.sum() == 1:
            outcome = cells.loc[hidden, "outcome"].item()
            guesses[(*key, outcome)] = 1 - cells.loc[~hidden, "value"].sum()
    return guesses


@pytest.fixture(scope="module", params=[(42, 10), (67, 12), (101, 11)])
def synthetic_release(request, tmp_path_factory):
    seed, size = request.param
    results = synthetic_world(seed, size)
    manifest = ReleaseManifest("synthetic", (), "6.6.0", "2.175.0", "0" * 40, illustrative=True)
    paths = publish(results, manifest, year=2026, output_dir=tmp_path_factory.mktemp("synthetic"))
    return results, paths, size


def synthetic_changes(results):
    truth = {r.swap.scenario.id: r.swap.net_change for r in results}
    for result in results:
        truth.update(_components(result))
    return truth


def test_public_files_do_not_reveal_withheld_cells(synthetic_release, tmp_path):
    results, paths, size = synthetic_release
    guesses = infer_public_cells(paths["results"], paths["meta"])

    # Only the scorer has access to the underlying illustrative households.
    data = results[0].arrays
    labels, _ = _levels(data)
    truth = synthetic_changes(results)
    inferred = {}
    for (level, area, reform, outcome), guess in guesses.items():
        mask = labels[level] == area
        change = truth[reform][mask]
        values = {
            "average_change": np.where(abs(change) > 1, change, 0),
            "share_gaining": change > 1,
            "share_losing": change < -1,
            "share_no_change": abs(change) <= 1,
        }
        actual = np.average(values[outcome], weights=data["weight"][mask])
        if np.isclose(guess, actual, rtol=0.1, atol=1e-9):
            inferred[level, area, reform, outcome] = (guess, actual)
    assert not inferred

    # Positive control. Replay the exposed combination on one synthetic
    # seat and verify the same reader can follow the entire chain.
    rows = pd.read_csv(paths["results"])
    code = f"E14{2 * size:06d}"
    means = rows[(rows.area_code == code) & (rows.outcome == "average_change")].copy()
    assert means.set_index("reform").loc[f"{A}.land_value_tax", "tier"] == "withheld"
    exposed = {A: 400, B: 600, f"{A}.other": 0, f"{B}.other": 0, f"{B}.land_value_tax": -900}
    means["value"] = means.reform.map(exposed)
    means["tier"] = np.where(means.value.isna(), "withheld", "reported")
    shares = rows[
        (rows.area_code == code) & (rows.reform == A) & rows.outcome.str.startswith("share_")
    ].copy()
    shares["value"] = shares.outcome.map({"share_losing": 0.225, "share_no_change": 0})
    shares["tier"] = np.where(shares.value.isna(), "withheld", "reported")
    control = tmp_path / "synthetic_exposure.csv"
    pd.concat([means, shares]).to_csv(control, index=False)
    guesses = infer_public_cells(control, paths["meta"])
    assert guesses["constituency", code, f"{A}.land_value_tax", "average_change"] == pytest.approx(
        -600
    )
    assert guesses["constituency", code, f"{A}.council_tax", "average_change"] == pytest.approx(
        1000
    )
    assert guesses["constituency", code, f"{B}.stamp_duty", "average_change"] == pytest.approx(500)
    assert guesses["constituency", code, A, "share_gaining"] == pytest.approx(0.775)

    parent = rows[
        (rows.level == "national") & (rows.reform == A) & (rows.outcome == "share_no_change")
    ].copy()
    parent[["value", "lo", "hi"]] = 0.0
    parent["tier"] = "reported"
    child = shares[shares.outcome == "share_no_change"].copy()
    child["tier"] = "withheld"
    child[["value", "lo", "hi"]] = np.nan
    pd.concat([parent, child]).to_csv(control, index=False)
    assert (
        infer_public_cells(control, paths["meta"])["constituency", code, A, "share_no_change"] == 0
    )


def dense_projection(weighted, directions, withheld):
    # Each selector is the outer product of household weights and the
    # component coefficients. Its dot products factor the same way.
    gram = (weighted @ weighted.T) * (directions @ directions.T)
    shown = gram[~withheld][:, ~withheld]
    cross = gram[withheld][:, ~withheld]
    coefficients = cross @ np.linalg.pinv(shown, hermitian=True, rcond=1e-10)
    residual = np.diag(gram)[withheld] - (coefficients * cross).sum(axis=1)
    assert np.all(residual >= -1e-6)
    return abs(residual) < 1e-6, coefficients


def test_no_withheld_selector_in_dense_public_span(synthetic_release):
    """Also grant exact weights and memberships across every published breakdown."""
    results, paths, _ = synthetic_release
    data = results[0].arrays
    labels, _ = _levels(data)
    rows = pd.read_csv(paths["results"])
    rates = {s["reform"]: s["lvt_rate"] for s in json.loads(paths["meta"].read_text())["scenarios"]}
    council, land, duty, other_a, other_b = np.eye(5)
    land_b = land * rates[B] / rates[A]
    changes = {
        A: council + land + other_a,
        B: council + land_b + duty + other_b,
        f"{A}.council_tax": council,
        f"{B}.council_tax": council,
        f"{A}.land_value_tax": land,
        f"{B}.land_value_tax": land_b,
        f"{B}.stamp_duty": duty,
        f"{A}.other": other_a,
        f"{B}.other": other_b,
    }
    weights = data["weight"]
    truth = synthetic_changes(results)

    def check_averages(cells):
        selectors = np.array([labels[r.level] == r.area_code for r in cells.itertuples()])
        weighted = selectors * weights
        directions = np.array([changes[name] for name in cells.reform])
        withheld = (cells.tier == "withheld").to_numpy()
        assert withheld.any() and (~withheld).any()
        # Add two known GB totals of zero. Neither includes the other part,
        # so the national package averages remain ordinary table rows.
        in_span, coefficients = dense_projection(
            np.vstack([weighted, weights, weights]),
            np.vstack([directions, council + land, council + land_b + duty]),
            np.r_[withheld, False, False],
        )

        # Apply each determining combination to the rounded published figures.
        denominators = weighted.sum(axis=1)
        totals = (cells.value.to_numpy() * denominators)[~withheld]
        estimates = coefficients @ np.r_[totals, 0.0, 0.0] / denominators[withheld]
        determined, close = set(), set()
        for cell, estimate in zip(cells[withheld][in_span].itertuples(), estimates[in_span]):
            key = (cell.level, cell.area_code, cell.reform)
            determined.add(key)
            mask = labels[cell.level] == cell.area_code
            delta = truth[cell.reform][mask]
            actual = np.average(np.where(abs(delta) > 1, delta, 0), weights=weights[mask])
            if np.isclose(estimate, actual, rtol=0.1, atol=1e-9):
                close.add(key)
        return determined, close

    # A relative change and its mean give the same numerator.
    means = rows[rows.outcome == "average_change"]
    determined, close = check_averages(means)
    assert not close
    assert not determined

    # Positive control. A's national land charge alone determines both
    # council tax parts, B's land charge and stamp duty, but neither package.
    national = means[means.level == "national"].copy()
    published = national.reform == f"{A}.land_value_tax"
    national["tier"] = np.where(published, "reported", "withheld")
    national["value"] = np.where(published, -1000.0, np.nan)
    determined, close = check_averages(national)
    expected = (f"{A}.council_tax", f"{B}.council_tax", f"{B}.land_value_tax", f"{B}.stamp_duty")
    assert determined == close == {("national", "K03000001", name) for name in expected}

    # The constant in 1 - gaining - losing drops out of the span test.
    shares = {"share_gaining": [1, 0], "share_losing": [0, 1], "share_no_change": [-1, -1]}
    for reform in (A, B):
        cells = rows[(rows.reform == reform) & rows.outcome.isin(shares)]
        directions = np.array([shares[name] for name in cells.outcome])
        selectors = np.array([labels[r.level] == r.area_code for r in cells.itertuples()])
        withheld = cells.tier.to_numpy() == "withheld"
        assert withheld.any() and (~withheld).any()
        in_span, _ = dense_projection(selectors * weights, directions, withheld)
        assert cells[withheld][in_span].empty
