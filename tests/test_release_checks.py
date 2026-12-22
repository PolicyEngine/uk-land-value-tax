"""Small illustrative synthetic releases for individual finding types."""

import numpy as np
import pandas as pd
import pytest

d = pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.linear_audit import Cell, exposures
from uk_land_value_tax.protection import CountRanges, check_protection
from uk_land_value_tax.release_checks import (
    _count_choice,
    _fixed_shares,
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


def test_count_choice_tries_the_regional_margin_before_an_unrelated_small_seat():
    from test_protection import GAIN, SEAT, row, synthetic_indivisible

    weights, labels, ids, table, outcomes = synthetic_indivisible()
    # The small seat adds negligible weight. Its share is connected through
    # the region but cannot change the feasible range in x.
    labels = {
        level: np.concatenate([v, [v[-1] if level != SEAT else "z"] * 12])
        for level, v in labels.items()
    }
    outcomes = {k: np.r_[v, -np.ones(12)] for k, v in outcomes.items()}
    swap, year = next(iter(outcomes))
    table = pd.concat([table, pd.DataFrame([row(SEAT, "z", GAIN, 0)])])
    ranges = CountRanges(
        np.r_[weights, np.full(12, 0.001)], labels, np.arange(len(ids) + 12), outcomes
    )
    (finding,) = ranges.check(table)
    region = Cell("region", "r", swap, year, GAIN)
    seat = Cell(SEAT, "z", swap, year, GAIN)
    assert finding.rows == (region, seat)
    assert not ranges.clears(finding, {seat})
    assert ranges.clears(finding, {region})
    stats = {"fallbacks": 0}
    batches = [{c} for c in finding.rows]
    assert _count_choice(finding, batches, ranges, 8, stats) == {region}
    # Even if the first eligible row leaves a finding, try the next.
    assert _count_choice(finding, reversed(batches), ranges, 2, stats) == {region}
    assert stats["fallbacks"] == 0
    assert _count_choice(finding, reversed(batches), ranges, 1, stats) == {seat}
    assert stats["fallbacks"] == 1


@pytest.mark.parametrize("stalled_rounds", [1, 10])
def test_repeated_or_exhausted_choices_name_the_finding(monkeypatch, stalled_rounds):
    release, areas = small_release()
    findings = release.check()
    # Keep the same finding after each withdrawal. With a high repeat
    # limit the check exhausts its choices before reaching that limit.
    monkeypatch.setattr(release, "check", lambda: findings)
    with pytest.raises(d.DisclosureError, match="No progress.*parent.*recoverable_remainder"):
        resolve(release, areas, [], [], stalled_rounds=stalled_rounds)


def test_no_new_count_choice_names_the_cell_side_and_step():
    release, areas, _ = synthetic_mixed_seats()
    stale = release.to_public().to_frame()
    with pytest.raises(
        d.DisclosureError, match="No progress.*x.*share_losing.*category.*arithmetic"
    ):
        resolve(release, areas, [], [], select=lambda: stale)
