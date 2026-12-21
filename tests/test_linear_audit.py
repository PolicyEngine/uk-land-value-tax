"""Joint disclosure checks on small synthetic worlds with known weights."""

import numpy as np
import pytest

d = pytest.importorskip("policyengine.disclosure")

from test_public_inference import synthetic_world

from uk_land_value_tax.linear_audit import Cell, exposures, known_packages
from uk_land_value_tax.publish import A, B, _components, _levels
from uk_land_value_tax.release_checks import (
    _aliases,
    _revenue_identities,
    read_prior,
    resolve,
)


@pytest.mark.parametrize("seed", [3, 8, 19, 42])
def test_atom_projection_agrees_with_dense_household_span(seed):
    rng = np.random.default_rng(seed)
    seat = np.repeat(np.arange(4), 15)
    # Repeated intersections with unequal record weights and sparse margins.
    data = {
        "constituency": np.array([f"s{i}" for i in seat]),
        "region": np.where(seat < 2, "r0", "r1"),
        "income_tenth": np.repeat(rng.integers(1, 11, 20), 3),
        "wealth_tenth": np.repeat(rng.integers(1, 11, 20), 3),
        "weight": rng.uniform(0.5, 2, len(seat)),
    }
    labels, _ = _levels(data)
    areas = {l: d.AreaWeights.from_labels(v, data["weight"]) for l, v in labels.items()}
    council, land, stamp = np.eye(3)
    changes = {
        A: council + land,
        B: council + 1.5 * land + stamp,
        A + ".council_tax": council,
        B + ".council_tax": council,
        A + ".land_value_tax": land,
        B + ".land_value_tax": 1.5 * land,
        B + ".stamp_duty": stamp,
        A + ".other": np.zeros(3),
        B + ".other": np.zeros(3),
    }
    packages = [(s, [p for p in changes if p.startswith(s + ".")]) for s in (A, B)]
    packages.append((B, [A, B + ".stamp_duty", "difference.other", "difference.land_value_tax"]))
    aliases = _aliases(set(changes) | {"difference.land_value_tax"}, {A: 0.01, B: 0.015})
    shares = {"share_gaining": [1, 0], "share_losing": [0, 1], "share_no_change": [-1, -1]}
    actual = set()
    expected = set()
    selectors = {}
    hidden = set()
    for scenario in (None, A, B):
        system = {}
        for level, geography in areas.items():
            for code in geography.area_codes:
                row = (labels[level] == code) * data["weight"]
                if scenario is None:
                    for reform, v in changes.items():
                        if "_by_" not in level or reform in (A, B):
                            system[Cell(level, code, reform, 2026, "change")] = np.kron(row, v)
                else:
                    for family, v in shares.items():
                        system[Cell(level, code, scenario, 2026, family)] = np.kron(row, v)
        selectors.update(system)
        mask = rng.random(len(system)) < 0.45
        hidden.update(c for c, hide in zip(system, mask) if hide)
        dense = np.array(list(system.values()))
        gram = dense @ dense.T
        cross = gram[mask][:, ~mask]
        coef = cross @ np.linalg.pinv(gram[~mask][:, ~mask], hermitian=True, rcond=1e-10)
        residual = gram.diagonal()[mask] - (coef * cross).sum(axis=1)
        targets = [c for c in system if c in hidden]
        expected.update(
            c
            for c, err in zip(targets, residual)
            if abs(err) < 1e-6 and not c.reform.endswith(".other")
        )

    for cell, witness in exposures(areas, selectors, hidden, packages, aliases):
        actual.add(cell)
        assert not hidden.intersection(witness)
        reconstructed = sum(selectors[key] * value for key, value in witness.items())
        np.testing.assert_allclose(reconstructed, selectors[cell], atol=1e-7)
    assert actual == expected
    assert 0 < len(actual) < len(hidden)


def synthetic_release(labels, changes, prior=()):
    settings = d.DisclosureSettings(n_replicates=200)
    release = d.Release(settings, prior_public=prior)
    areas = {}
    for level, codes in labels.items():
        n = len(codes)
        areas[level] = d.AreaWeights.from_labels(codes, np.ones(n))
        for name, change in changes.items():
            release.add(
                d.estimate_change(
                    level=level,
                    reform=name,
                    year=2026,
                    areas=areas[level],
                    source_ids=np.arange(n),
                    baseline=np.full(n, 1000.0),
                    reformed=np.full(n, 1000.0) + change,
                    settings=settings,
                )
            )
    return release, areas


def test_only_an_exact_copy_of_the_national_area_shares_its_known_package():
    weights = [1, 3, 2]
    areas = {
        "national": d.AreaWeights.from_labels(["gb"] * 3, weights),
        "region": d.AreaWeights.from_labels(["r"] * 3, weights),
        "constituency": d.AreaWeights.from_labels(["x", "x", "y"], weights),
        "partial": d.AreaWeights.from_labels(["p"] * 3, [1, 3, 0]),
    }
    parts = [f"{A}.{name}" for name in ("council_tax", "land_value_tax", "other")]
    cells = {Cell("national", "gb", reform, 2026, "change") for reform in [A, *parts]}
    identities = _revenue_identities(areas, cells)
    region = Cell("region", "r", A, 2026, "change")
    assert known_packages(identities, [(A, parts)], areas) == {
        Cell("national", "gb", A, 2026, "change"),
        region,
    }
    del areas["partial"]
    assert not list(exposures(areas, cells | {region}, {region}, [(A, parts)], [], identities))


@pytest.mark.parametrize("swap, target", [(A, "council_tax"), (B, "stamp_duty")])
def test_only_national_revenue_determines_withheld_tax_part(swap, target):
    weights = [1, 3, 2]
    areas = {
        "national": d.AreaWeights.from_labels(["gb"] * 3, weights),
        "constituency": d.AreaWeights.from_labels(["x", "x", "y"], weights),
    }
    parts = [f"{swap}.council_tax", f"{swap}.land_value_tax", f"{swap}.other"]
    if swap == B:
        parts.append(f"{swap}.stamp_duty")
    packages = [(swap, parts)]
    aliases = _aliases(set(parts), {A: 0.01, B: 0.015})
    cells = set()
    withheld = set()
    expected = set()
    for year in (2026, 2027):
        for reform in [swap, *parts]:
            cell = Cell("national", "gb", reform, year, "change")
            cells.add(cell)
            if reform in {swap, f"{swap}.other", f"{swap}.{target}"}:
                withheld.add(cell)
            if reform == f"{swap}.{target}":
                expected.add(cell)
        # The national identity does not apply to individual seats.
        seat = Cell("constituency", "x", f"{swap}.{target}", year, "change")
        cells.add(seat)
        withheld.add(seat)

    assert not list(exposures(areas, cells, withheld, packages, aliases))
    identities = _revenue_identities(areas, cells)
    found = dict(exposures(areas, cells, withheld, packages, aliases, identities))
    assert found.keys() == expected
    for cell, witness in found.items():
        (identity,) = identities.keys() & witness.keys()
        assert identity.year == cell.year
        assert witness[identity] == pytest.approx(1)
        for published in cells - withheld:
            if published.year == cell.year:
                assert witness[published] == pytest.approx(-1)


@pytest.mark.parametrize("locked", [False, True])
def test_revenue_identity_requires_another_withheld_part_or_stops(locked):
    council, land = f"{A}.council_tax", f"{A}.land_value_tax"
    prior = []
    if locked:
        prior.append(
            d.PriorPublic(name="earlier", cells=[("national", "gb", land, 2026, "average_change")])
        )
    release, areas = synthetic_release({"national": ["gb"] * 30}, {council: 75, land: -75}, prior)
    release.withhold(
        level="national", area_code="gb", year=2026, reform=council, outcome="average_change"
    )
    assert release.check() == []
    rates = {A: 0.01, B: 0.015}
    if locked:
        with pytest.raises(d.DisclosureError, match="prior"):
            resolve(release, areas, [], prior, rates=rates)
        return
    frame = resolve(release, areas, [], prior, rates=rates)
    assert (frame.loc[frame.outcome == "average_change", "tier"] == "withheld").all()


@pytest.mark.parametrize("withheld", [A, f"{A}.other"])
def test_national_package_and_zero_other_are_independently_known(withheld):
    council, land, other = f"{A}.council_tax", f"{A}.land_value_tax", f"{A}.other"
    release, areas = synthetic_release(
        {"national": ["gb"] * 30}, {A: 0, council: 75, land: -75, other: 0}
    )
    packages = [(A, [council, land, other])]
    release.add_package(*packages[0])
    release.withhold(
        level="national", area_code="gb", year=2026, reform=withheld, outcome="average_change"
    )
    frame = resolve(release, areas, packages, [], rates={A: 0.01, B: 0.015})
    means = frame[frame.outcome == "average_change"]
    # If the package is withheld, the layer requires a withheld part.
    # Either tax part determines the other through the revenue identity.
    expected = {A, council, land} if withheld == A else {other}
    assert set(means.loc[means.tier == "withheld", "reform"]) == expected


@pytest.mark.parametrize(
    "seed, size, targets",
    [
        (
            42,
            10,
            {
                "national_by_income_group": "K03000001|upper",
                "national_by_wealth_group": "K03000001|middle",
            },
        ),
        (67, 12, {"region": "E12000002"}),
        (
            101,
            11,
            {
                "national_by_income_group": "K03000001|upper",
                "national_by_wealth_group": "K03000001|lower",
                "region": "E12000003",
                "region_by_income": "E12000003|upper",
            },
        ),
    ],
)
def test_revenue_and_zero_other_protect_each_withheld_margin(seed, size, targets):
    # Replay the affected margins of the three synthetic revenue examples.
    # The selection omits all parts and both national package averages.
    results = synthetic_world(seed, size)
    data = results[0].arrays
    labels, nestings = _levels(data)
    weights = data["weight"]
    areas = {
        level: d.AreaWeights.from_labels(labels[level], weights) for level in ("national", *targets)
    }
    release = d.Release(d.DisclosureSettings(n_replicates=200), acknowledge=["unchecked_overlap"])
    packages = []
    rates = {}
    for result in results:
        name = result.swap.scenario.id
        rates[name] = result.swap.rate
        parts = _components(result)
        packages.append((name, list(parts)))
        for level, geography in areas.items():
            changes = {name: result.swap.net_change}
            if level == "national":
                changes.update(parts)
            for reform, delta in changes.items():
                release.add(
                    d.estimate_change(
                        level=level,
                        reform=reform,
                        year=2026,
                        areas=geography,
                        source_ids=data["source_household_id"],
                        baseline=data["baseline_net_income"],
                        reformed=data["baseline_net_income"] + delta,
                        settings=release.settings,
                    )
                )
            if level in targets:
                release.withhold(
                    level=level,
                    area_code=targets[level],
                    reform=name,
                    year=2026,
                    outcome="average_change",
                )
    for child, parent in nestings:
        if child in areas and parent in areas:
            release.add_nesting(child, parent)

    def averages():
        rows = release.to_public().to_frame()
        return rows[(rows.outcome == "average_change") & (rows.level != "national")]

    def determined(selectors, mask):
        # With no parts in the selection, the two swaps have independent
        # margins. Each has a known national total even without a CSV row.
        shown = np.vstack([weights, selectors[~mask]])
        hidden = selectors[mask]
        # Several sets of margins add to the same total.
        residual = hidden - hidden @ np.linalg.pinv(shown, rcond=1e-10) @ shown
        return np.linalg.norm(residual, axis=1) < 1e-7

    frame = resolve(release, areas, packages, [], rates=rates, select=averages)
    for name in (A, B):
        rows = frame[frame.reform == name]
        selectors = np.array(
            [weights * (labels[r.level] == r.area_code) for r in rows.itertuples()]
        )

        before = (rows.area_code == rows.level.map(targets)).to_numpy()
        assert before.sum() == len(targets)
        assert determined(selectors, before).all()
        after = (rows.tier == "withheld").to_numpy()
        assert after[before].all()
        assert not determined(selectors, after).any()


def test_primary_and_manual_aliases_close_before_first_check(monkeypatch):
    land = np.r_[np.full(8, 100), np.full(22, 0.8)]
    amounts = {
        A + ".land_value_tax": -land,
        B + ".land_value_tax": -4 * land,
        "difference.land_value_tax": -3 * land,
        A + ".council_tax": 100,
        B + ".council_tax": 100,
    }
    release, areas = synthetic_release({"constituency": ["x"] * 30}, amounts)
    release.withhold(
        level="constituency",
        area_code="x",
        year=2026,
        reform=B + ".council_tax",
        outcome="average_change",
    )
    check = release.check
    observed = []

    def checked():
        findings = check()
        observed.append(
            {
                r.reform
                for r in release.to_public().rows
                if r.outcome == "average_change" and r.tier == "withheld"
            }
        )
        return findings

    monkeypatch.setattr(release, "check", checked)
    resolve(release, areas, [], [], rates={A: 0.01, B: 0.04})
    assert observed == [set(amounts)]


def test_joint_secondary_withholds_the_identical_part_too():
    first = A + ".council_tax"
    second = B + ".council_tax"
    release, areas = synthetic_release(
        {"national": ["n"] * 30}, {first: 75, second: 75, A: 50, "loss": -25}
    )
    packages = [(A, [first, "loss"])]
    release.add_package(*packages[0])
    release.withhold(
        level="national", area_code="n", year=2026, reform="loss", outcome="average_change"
    )
    assert release.check() == []
    frame = resolve(release, areas, packages, [])
    hidden = frame[(frame.outcome == "average_change") & (frame.tier == "withheld")]
    assert set(hidden.reform) == {"loss", first, second}


def test_withhold_the_package_total_before_unrelated_seat_parts():
    # The region's package minus y's determines x's. Hiding a tax part of
    # y instead leaves both package averages published and the sum intact.
    council, land, other = (f"{A}.{part}" for part in ("council_tax", "land_value_tax", "other"))
    release, areas = synthetic_release(
        {"constituency": np.repeat(["x", "y"], 30), "region": ["r"] * 60},
        {A: 30, council: 80, land: -50, other: 0},
    )
    packages = [(A, [council, land, other])]
    release.add_nesting("constituency", "region")
    release.add_package(*packages[0])
    for level, area, names in [
        ("constituency", "x", [A, council, land]),
        ("region", "r", [council, land]),
    ]:
        for name in names:
            release.withhold(
                level=level, area_code=area, reform=name, year=2026, outcome="average_change"
            )
    assert not release.check()
    frame = resolve(release, areas, packages, [], rates={A: 0.01, B: 0.015}, max_rounds=1)
    means = frame[frame.outcome == "average_change"]
    assert means.loc[(means.area_code == "r") & (means.reform == A), "tier"].item() == "withheld"
    assert (means.loc[means.area_code == "y", "tier"] != "withheld").all()


def test_prior_proportional_part_blocks_primary_protection():
    land = np.r_[np.full(8, 100), np.full(22, 0.8)]
    first = A + ".land_value_tax"
    second = B + ".land_value_tax"
    prior = [
        d.PriorPublic(name="earlier", cells=[("national", "n", second, 2026, "average_change")])
    ]
    release, areas = synthetic_release(
        {"national": ["n"] * 30}, {first: -land, second: -4 * land}, prior
    )
    with pytest.raises(d.DisclosureError, match="prior"):
        resolve(release, areas, [], prior, rates={A: 0.01, B: 0.04})


@pytest.mark.parametrize("locked", [False, True])
def test_joint_gate_breaks_package_identity_or_refuses_prior(locked):
    prior = (
        [
            d.PriorPublic(
                name="earlier",
                cells=[
                    ("national", "n", reform, 2026, "relative_change")
                    for reform in ("swap", "visible")
                ],
            )
        ]
        if locked
        else []
    )
    release, areas = synthetic_release(
        {"national": ["n"] * 30}, {"swap": 75, "hidden": 50, "visible": 25}, prior
    )
    packages = [("swap", ["hidden", "visible"])]
    release.add_package(*packages[0])
    release.withhold(
        level="national", area_code="n", year=2026, reform="hidden", outcome="average_change"
    )
    # A secondary with adequate support passes the layer's remainder check.
    assert release.check() == []
    if locked:
        with pytest.raises(d.DisclosureError, match="prior"):
            resolve(release, areas, packages, prior)
        return
    with pytest.raises(d.DisclosureError, match="round limit"):
        resolve(release, areas, packages, prior, max_rounds=0)
    frame = resolve(release, areas, packages, prior)
    means = frame[frame.outcome == "average_change"]
    assert (means.tier == "withheld").sum() == 2
    assert release.findings == []


def test_joint_gate_breaks_recoverable_group_shares():
    seat = "constituency_by_income"
    region = "region_by_income"
    labels = {
        seat: np.repeat(["a|lower", "a|upper", "b|lower", "b|upper"], 60),
        region: np.tile(np.repeat(["r|lower", "r|upper"], 60), 2),
    }
    release, areas = synthetic_release(labels, {"swap": np.tile([0, -30, 50], 80)})
    release.add_nesting(seat, region)
    release.withhold(
        level=seat, area_code="a|lower", reform="swap", year=2026, outcome="share_gaining"
    )
    assert release.check() == []
    frame = resolve(release, areas, [], [])
    gain = frame[frame.outcome == "share_gaining"].set_index("area_code")
    for suffix in ("lower", "upper"):
        assert gain.loc[f"a|{suffix}", "tier"] == "withheld"
        assert "withheld" in {gain.loc[f"{code}|{suffix}", "tier"] for code in ("b", "r")}


def test_zero_no_change_share_cannot_disclose_a_withheld_seat_zero():
    labels = {
        "constituency": np.repeat(["a", "b", "c"], 40),
        "national": ["all"] * 120,
    }
    release, areas = synthetic_release(labels, {"swap": np.tile([100, -30], 60)})
    release.add_nesting("constituency", "national")
    for code in ("a", "b"):
        release.withhold(
            level="constituency", area_code=code, reform="swap", year=2026, outcome="share_losing"
        )
    assert release.check() == []
    before = release.to_public().to_frame()
    parent = (before.level == "national") & (before.outcome == "share_no_change")
    assert (before.loc[parent, ["value", "lo", "hi"]] == 0).all().all()
    frame = resolve(release, areas, [], [])
    assert frame.loc[parent, "tier"].item() == "withheld"


@pytest.mark.parametrize("level, code", [("constituency", "s"), ("region", "r")])
def test_joint_projection_at_equal_and_widely_different_rates(level, code):
    areas = {
        "constituency": d.AreaWeights.from_labels(["s", "t"], [1, 2]),
        "region": d.AreaWeights.from_labels(["r", "r"], [1, 2]),
    }
    council = [f"{swap}.council_tax" for swap in (A, B)]
    land = [f"{swap}.land_value_tax" for swap in (A, B)]
    stamp = f"{B}.stamp_duty"
    packages = [
        (A, [council[0], land[0], f"{A}.other"]),
        (B, [council[1], land[1], stamp, f"{B}.other"]),
        (B, [A, stamp, "difference.land_value_tax", "difference.other"]),
    ]
    names = {name for _, parts in packages for name in parts} | {A, B}
    cells = {name: Cell(level, code, name, 2026, "change") for name in names}
    taxes = {cells[name] for name in council + land}
    withheld = {cells[name] for name in land}
    wide = _aliases(names, {A: 0.00001, B: 0.01})
    # Only the council tax parts are published. A's small land charge is independent.
    assert not list(exposures(areas, taxes, withheld, packages, wide))
    # Publishing B's charge does determine A's in its original units.
    first, second = (cells[name] for name in land)
    found = dict(exposures(areas, taxes, {first}, packages, wide))
    assert found[first] == {second: pytest.approx(0.001)}

    # With both scenarios and their remaining parts published, only distinct
    # rates let us separate the council tax and land charges.
    shown_and_withheld = {
        cell for name, cell in cells.items() if not name.startswith("difference.")
    }
    equal = _aliases(names, {A: 0.01, B: 0.01 * (1 + 5e-10)})
    assert equal[1]["difference.land_value_tax"] == 0
    assert not list(exposures(areas, shown_and_withheld, taxes, packages, equal))
    distinct = _aliases(names, {A: 0.01, B: 0.015})
    assert dict(exposures(areas, shown_and_withheld, taxes, packages, distinct)).keys() == taxes


@pytest.mark.parametrize("level, ratio", [("constituency", 1.0000001), ("region", 1.0001)])
def test_close_rates_stop_the_release_and_name_both_rates(level, ratio):
    rates = {A: 0.01, B: 0.01 * ratio}
    costs = 2000.0 * (np.arange(40) < 8)
    council = 1000.0 * ((np.arange(40) >= 8) & (np.arange(40) < 16))
    changes = {}
    for swap, factor in ((A, 1), (B, ratio)):
        changes[swap] = council - costs * factor
        changes[f"{swap}.council_tax"] = council
        changes[f"{swap}.land_value_tax"] = -costs * factor
        changes[f"{swap}.other"] = 0
    changes[f"{B}.stamp_duty"] = 0
    release, areas = synthetic_release({level: ["x"] * 40}, changes)
    packages = [(s, [p for p in changes if p.startswith(s + ".")]) for s in (A, B)]
    for package in packages:
        release.add_package(*package)
    with pytest.raises(d.DisclosureError, match="rates too close") as error:
        resolve(release, areas, packages, [], rates=rates)
    for name, rate in rates.items():
        assert f"{name}={rate}" in str(error.value)


@pytest.mark.parametrize("endpoint", ["share_gaining", "share_losing", "share_no_change"])
def test_fixed_share_names_its_source_across_seats_and_groups(endpoint):
    areas = {
        "constituency": d.AreaWeights.from_labels(["s", "s", "t", "t"], [1, 2, 1, 3]),
        "region": d.AreaWeights.from_labels(["r"] * 4, [1, 2, 1, 3]),
        "region_by_income": d.AreaWeights.from_labels(["l", "h", "l", "h"], [1, 2, 1, 3]),
    }
    parent = Cell("region", "r", A, 2026, endpoint)
    group = {
        Cell("region_by_income", "l", A, 2026, outcome)
        for outcome in ("share_gaining", "share_losing", "share_no_change")
    }
    cells = group | {parent}
    found = dict(exposures(areas, cells, group, [], [], fixed={parent: 1}))
    assert found.keys() == group
    assert all(set(witness) == {parent} for witness in found.values())

    # A zero fixes only this category. A second group share determines the third.
    found = dict(exposures(areas, cells, group, [], [], fixed={parent: 0}))
    assert {c.family for c in found} == {endpoint}
    first, second = sorted(group - found.keys())
    reduced = {parent, first, second}
    assert not list(exposures(areas, reduced, {first}, [], []))
    found = dict(exposures(areas, reduced, {first}, [], [], fixed={parent: 0}))
    assert set(found[first]) == {parent, second}


def test_prior_endpoint_requires_another_withholding_when_the_new_csv_omits_it(tmp_path):
    level = "region_by_income"
    labels = {"region": ["r"] * 120, level: np.repeat(["r|lower", "r|upper"], 60)}
    changes = {"swap": np.tile([100, -30], 60)}
    release, _ = synthetic_release(labels, changes)
    release.add_nesting(level, "region")
    assert not release.check()
    earlier = release.to_public().to_frame()
    path = tmp_path / "synthetic_prior.csv"
    earlier[earlier.level == "region"].to_csv(path, index=False)
    prior = read_prior(path)
    release, areas = synthetic_release(labels, changes, prior)
    release.add_nesting(level, "region")
    for code in areas[level].area_codes:
        release.withhold(
            level=level, area_code=code, year=2026, reform="swap", outcome="share_gaining"
        )

    def groups():
        frame = release.to_public().to_frame()
        return frame[(frame.level == level) & frame.outcome.isin(["share_gaining", "share_losing"])]

    assert not release.check()
    assert (groups().tier == "withheld").sum() == 2
    frame = resolve(release, areas, [], prior, select=groups)
    assert (frame.tier == "withheld").all()
    assert release.findings == []
