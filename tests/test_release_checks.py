"""Small illustrative synthetic releases for individual finding types."""

import numpy as np
import pytest

d = pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.release_checks import resolve
from uk_land_value_tax.swap import SCENARIOS


def small_release(prior=()):
    settings = d.DisclosureSettings(n_replicates=200)
    release = d.Release(settings, prior_public=prior)
    areas = {}
    for level, codes in [
        ("seat", ["thin"] * 3 + ["second"] * 12 + ["third"] * 15),
        ("region", ["parent"] * 30),
    ]:
        areas[level] = d.AreaWeights.from_labels(codes, np.ones(30))
        release.add(
            d.estimate_change(
                level=level,
                year=2026,
                reform="swap",
                areas=areas[level],
                baseline=np.full(30, 1000),
                reformed=np.full(30, 1100),
                settings=settings,
                source_ids=np.arange(30),
            )
        )
    release.add_nesting("seat", "region")
    return release, areas


def test_exhausting_rounds_blocks_publication():
    release, areas = small_release()
    with pytest.raises(d.DisclosureError, match="round limit"):
        resolve(release, areas, [], [], max_rounds=0)
    with pytest.raises(d.DisclosureError):
        release.to_public()


def test_prior_family_cannot_be_withheld():
    prior = [
        d.PriorPublic(name="earlier", cells=[("seat", "second", "swap", 2026, "relative_change")])
    ]
    release, areas = small_release(prior)
    assert any(f.suggested == "second" for f in release.check())
    resolve(release, areas, [("swap", [])], prior)
    rows = release.to_public().to_frame()
    means = rows.loc[rows.outcome == "average_change"].set_index("area_code")
    assert means.loc["second", "tier"] != "withheld"
    assert means.loc["parent", "tier"] == "withheld"


def test_already_withheld_parent_needs_an_unpublished_child():
    areas = {}
    release = d.Release()
    for level, codes in [("seat", ["x"] * 15 + ["y"] * 15), ("region", ["parent"] * 30)]:
        areas[level] = d.AreaWeights.from_labels(codes, np.ones(30))
        release.add(
            d.estimate_change(
                level=level,
                year=2026,
                reform="swap",
                areas=areas[level],
                baseline=np.full(30, 1000),
                reformed=np.full(30, 1100),
                source_ids=np.arange(30),
            )
        )
    release.add_nesting("seat", "region")
    release.withhold(
        level="region", area_code="parent", reform="swap", year=2026, outcome="average_change"
    )
    assert any(f.code == "recoverable_parent" for f in release.check())
    resolve(release, areas, [], [])
    rows = release.to_public().to_frame()
    assert set(
        rows.loc[(rows.tier == "withheld") & (rows.outcome == "average_change"), "area_code"]
    ) == {"parent", "x"}


def test_unreviewed_overlap_blocks_even_if_acknowledged_by_code():
    release = d.Release(acknowledge=["unchecked_overlap"])
    for level in ("constituency", "unexpected"):
        release.add(
            d.estimate_change(
                level=level,
                year=2026,
                reform="swap",
                areas=d.AreaWeights.from_labels(["area"] * 30, np.ones(30)),
                baseline=np.full(30, 1000),
                reformed=np.full(30, 1100),
                source_ids=np.arange(30),
            )
        )
    with pytest.raises(d.DisclosureError, match="Unreviewed overlap"):
        resolve(release, {}, [], [])


@pytest.mark.parametrize(
    "design, council_factor, land_factor",
    [(None, 0, 0), ("rate_factor_0p75", 1, 0.75), ("phase_in.year_1", 0.5, 0.5)],
)
def test_region_council_tax_cannot_be_recovered_from_a_scaled_change(
    design, council_factor, land_factor
):
    # Five sources contribute council tax in the first region. The static
    # total is already withheld, so its additive package raises no finding.
    scenario = SCENARIOS["A"].id
    council = f"{scenario}.council_tax"
    land = f"{scenario}.land_value_tax"
    other = f"{scenario}.other"
    labels = np.repeat(["thin", "full"], 30)
    areas = d.AreaWeights.from_labels(labels, np.ones(60))
    settings = d.DisclosureSettings(n_replicates=200)
    release = d.Release(settings)
    changes = {
        council: np.where((np.arange(60) < 5) | (labels == "full"), 60, 0),
        land: np.full(60, -100),
        other: np.zeros(60),
    }
    packages = [(scenario, list(changes))]
    release.add_package(*packages[0])
    changes[scenario] = sum(changes.values())
    aliases = {}
    if design:
        net = f"{scenario}.{design}"
        changes[net] = council_factor * changes[council] + land_factor * changes[land]
        aliases[scenario] = [net]
    for name, change in changes.items():
        release.add(
            d.estimate_change(
                level="region",
                year=2026,
                reform=name,
                areas=areas,
                baseline=np.full(60, 1000),
                reformed=1000 + change,
                settings=settings,
                source_ids=np.arange(60),
            )
        )
    release.withhold(
        level="region", area_code="thin", reform=scenario, year=2026, outcome="average_change"
    )
    assert not release.check()
    before = release.to_public().to_frame()
    if design:
        raw = before[(before.area_code == "thin") & (before.outcome == "average_change")]
        means = raw.set_index("reform").value
        assert np.isnan(means[council])
        assert (means[net] - land_factor * means[land]) / council_factor == 10

    runs = {("region", name) for name in changes}
    resolve(release, {"region": areas}, packages, [], runs=runs, aliases=aliases)
    after = release.to_public().to_frame()
    if design:
        changes_here = (after.area_code == "thin") & ~after.outcome.str.startswith("share_")
        assert (after.loc[changes_here, "tier"] == "withheld").all()
        assert after[~changes_here].equals(before[~changes_here])

        # A manual hold on the design itself must work in the other
        # direction, even with full support and no package finding.
        release.withhold(
            level="region", area_code="full", reform=net, year=2026, outcome="average_change"
        )
        resolve(release, {"region": areas}, packages, [], runs=runs, aliases=aliases)
        final = release.to_public().to_frame()
        assert (final.loc[~final.outcome.str.startswith("share_"), "tier"] == "withheld").all()
    else:
        assert after.equals(before)
