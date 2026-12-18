"""Small illustrative synthetic releases for individual finding types."""

import numpy as np
import pytest

d = pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.release_checks import resolve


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
