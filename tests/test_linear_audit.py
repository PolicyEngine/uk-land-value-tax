"""Joint disclosure checks on small synthetic worlds with known weights."""

import numpy as np
import pytest

d = pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.linear_audit import Cell, exposures
from uk_land_value_tax.publish import A, B, _levels
from uk_land_value_tax.release_checks import _aliases, _revenue_identities, resolve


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
    council, land, stamp, other_a, other_b = np.eye(5)
    changes = {
        A: council + land + other_a,
        B: council + 1.5 * land + stamp + other_b,
        A + ".council_tax": council,
        B + ".council_tax": council,
        A + ".land_value_tax": land,
        B + ".land_value_tax": 1.5 * land,
        B + ".stamp_duty": stamp,
        A + ".other": other_a,
        B + ".other": other_b,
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
        expected.update(c for c, err in zip(targets, residual) if abs(err) < 1e-6)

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
def test_national_package_and_nonzero_other_are_withheld_together(withheld):
    council, land, other = f"{A}.council_tax", f"{A}.land_value_tax", f"{A}.other"
    release, areas = synthetic_release(
        {"national": ["gb"] * 30}, {A: 5, council: 75, land: -75, other: 5}
    )
    packages = [(A, [council, land, other])]
    release.add_package(*packages[0])
    release.withhold(
        level="national", area_code="gb", year=2026, reform=withheld, outcome="average_change"
    )
    frame = resolve(release, areas, packages, [], rates={A: 0.01, B: 0.015})
    means = frame[frame.outcome == "average_change"]
    assert set(means.loc[means.tier == "withheld", "reform"]) == {A, other}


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
