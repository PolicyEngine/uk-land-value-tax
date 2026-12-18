"""Small illustrative synthetic releases for individual finding types."""

from types import SimpleNamespace

import numpy as np
import pytest

d = pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.linear_audit import Cell, exposures
from uk_land_value_tax.protection import check_protection
from uk_land_value_tax.release_checks import (
    _fixed_shares,
    _ranked_rows,
    _selection,
    read_prior,
    resolve,
)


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


def synthetic_mixed_seats(prior=(), *, rounding=0.01):
    """Neither seat has ten of any outcome. Only the region can show a loss share."""
    labels = {"constituency": np.repeat(["x", "y"], [18, 12]), "region": ["r"] * 30}
    weights = np.repeat([2.0, 1.0], [18, 12])
    ids = np.arange(30)
    signs = np.repeat([1, -1, 0, 1, -1, 0], [3, 7, 8, 6, 4, 2])
    changes = np.select([signs > 0, signs < 0], [100, -23])
    settings = d.DisclosureSettings(n_replicates=200, min_rounding_base={"share_losing": rounding})
    release = d.Release(settings, prior_public=prior)
    areas = {}
    for level, codes in labels.items():
        areas[level] = d.AreaWeights.from_labels(codes, weights)
        release.add(
            d.estimate_change(
                level=level,
                year=2026,
                reform="swap",
                areas=areas[level],
                baseline=np.full(30, 1000),
                reformed=1000 + changes,
                settings=release.settings,
                source_ids=ids,
            )
        )
    release.add_nesting("constituency", "region")
    assert not release.check()

    def check(frame):
        return check_protection(weights, labels, ids, frame, {("swap", 2026): signs})

    return release, areas, check


def test_count_range_alone_withholds_the_regional_losing_share():
    release, areas, check = synthetic_mixed_seats()
    before = release.to_public().to_frame()
    selection = _selection(before)
    hidden = {cell for cell, withheld in selection.items() if withheld}
    assert not list(exposures(areas, selection, hidden, [], [], fixed=_fixed_shares(before)))
    (finding,) = check(before)
    assert finding.cell == Cell("constituency", "x", "swap", 2026, "share_losing")
    assert finding.rows == (Cell("region", "r", "swap", 2026, "share_losing"),)
    # The rounded regional share allows 18 losing units of weight. At
    # most 12 come from y, with weight two per household in x.
    assert (finding.lower, finding.upper) == (3, 9)
    counts = []
    after = resolve(release, areas, [], [], protection_counts=counts)
    added = {cell for cell, withheld in _selection(after).items() if withheld} - hidden
    assert added == set(finding.rows)
    assert not check(after)
    assert [step["arithmetic_failed"] for step in counts] == [1, 0]

    release, areas, _ = synthetic_mixed_seats()
    narrower = resolve(release, areas, [], [], protection_households=3)
    assert _selection(narrower) == selection


def test_joint_and_count_findings_are_acted_on_in_the_same_round():
    release, areas, check = synthetic_mixed_seats()
    release.withhold(
        level="constituency", area_code="x", year=2026, reform="swap", outcome="average_change"
    )
    assert not release.check()
    before = release.to_public().to_frame()
    selection = _selection(before)
    hidden = {c for c, withheld in selection.items() if withheld}
    assert list(exposures(areas, selection, hidden, [], []))
    assert check(before)
    after = resolve(release, areas, [], [], max_rounds=1)
    assert not check(after)


@pytest.mark.parametrize("omit_region", [False, True])
def test_count_range_cannot_withhold_a_prior_regional_share(tmp_path, omit_region):
    # The region loses 18/48. Treating its rounded 0.4 as precise to 0.01
    # would incorrectly rule out the original allocation.
    release, _, _ = synthetic_mixed_seats(rounding=0.1)
    before = release.to_public().to_frame()
    path = tmp_path / "synthetic_prior.csv"
    before.loc[before.level == "region"].to_csv(path, index=False)
    prior = read_prior(path)
    release, areas, _ = synthetic_mixed_seats(prior, rounding=0.1)

    def seats():
        frame = release.to_public().to_frame()
        return frame.loc[frame.level == "constituency"]

    with pytest.raises(d.DisclosureError, match="constituency.*x.*prior.*region.*share_losing"):
        resolve(release, areas, [], prior, select=seats if omit_region else None)


def test_prefer_fewer_households_then_more_findings_then_key():
    # x has more records than y, but only two distinct contributing sources.
    sources = np.array([1, 1, 2, 2, 3, 4, 5, 6])
    areas = {
        "constituency_by_income": d.AreaWeights.from_labels(
            ["x"] * 5 + ["y"] * 3, [1, 1, 1, 1, 0, 1, 1, 1]
        ),
        "region": d.AreaWeights.from_labels(["r"] * 8, [1, 1, 1, 1, 0, 1, 1, 1]),
    }
    x, y, z = (
        Cell("constituency_by_income", area, "swap", 2026, family)
        for area, family in [("x", "share_gaining"), ("y", "share_gaining"), ("y", "share_losing")]
    )
    r = Cell("region", "r", "swap", 2026, "share_losing")
    findings = [SimpleNamespace(rows=rows) for rows in [(r, z, y, x), (r, z), (r,)]]
    assert next(_ranked_rows(findings, areas, sources))[1] == [x, z, y, r]
    assert next(_ranked_rows(findings[:1], areas, sources))[1] == [x, y, z, r]
