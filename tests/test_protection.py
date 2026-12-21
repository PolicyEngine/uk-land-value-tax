"""Feasible counts in illustrative tables made from synthetic households."""

import numpy as np
import pandas as pd
import pytest

disclosure = pytest.importorskip("policyengine.disclosure")

from test_public_inference import synthetic_world

from uk_land_value_tax import protection
from uk_land_value_tax.linear_audit import Cell
from uk_land_value_tax.protection import CountRanges, WorkLimits, check_protection
from uk_land_value_tax.publish import GEOGRAPHIES, A, B, _levels

GAIN, LOSS, SAME = "share_gaining", "share_losing", "share_no_change"
SEAT, REGION = "constituency", "region"
GROUP = "constituency_by_income"


def row(level, area, outcome, value=None, lo=0.0, hi=1.0, *, reform=A):
    return {
        "level": level,
        "area_code": area,
        "reform": reform,
        "year": 2026,
        "outcome": outcome,
        "value": value,
        "lo": None if value is None else lo,
        "hi": None if value is None else hi,
        "tier": "withheld" if value is None else "reported",
    }


def synthetic_thin():
    seats = np.repeat(["x", "y"], [12, 8])
    labels = {SEAT: seats, REGION: np.repeat("r", 20)}
    weights = np.where(seats == "x", 2.0, 0.1)
    outcomes = {(swap, 2026): np.tile([1, -1], 10) for swap in (A, B)}
    rows = []
    for swap in (A, B):
        rows.append(row(SEAT, "x", LOSS, reform=swap))
        rows.append(row(REGION, "r", LOSS, 0.5, 0.2, 0.8, reform=swap))
    return weights, labels, np.arange(20), pd.DataFrame(rows), outcomes


def test_regional_share_determines_six_losing_households_for_each_swap():
    findings = check_protection(*synthetic_thin())
    assert {f.cell for f in findings} == {Cell(SEAT, "x", swap, 2026, LOSS) for swap in (A, B)}
    for f in findings:
        assert (f.side, f.required, f.lower, f.upper) == ("category", 10, 6, 6)
        assert f.step == "arithmetic"
        assert f.rows == (Cell(REGION, "r", f.cell.reform, 2026, LOSS),)


def test_earlier_published_share_still_constrains_the_table():
    w, labels, sources, table, outcomes = synthetic_thin()
    shown = table.tier != "withheld"
    current = table[~shown]
    assert not check_protection(w, labels, sources, current, outcomes)
    assert check_protection(
        w, labels, sources, current, outcomes, prior=[table[shown]]
    ) == check_protection(w, labels, sources, table, outcomes)


def test_rounded_zero_with_a_nonzero_interval_allows_a_change():
    w, labels, sources, _, outcomes = synthetic_thin()
    w[:] = np.where(labels[SEAT] == "x", 0.001, 1)
    outcomes[A, 2026][12:] = 1
    table = pd.DataFrame([row(SEAT, "x", LOSS), row(REGION, "r", LOSS, 0, 0, 0.1)])
    assert not check_protection(w, labels, sources, table, outcomes)
    table.loc[table.level == REGION, "hi"] = 0
    with pytest.raises(ValueError, match="Starting allocation"):
        check_protection(w, labels, sources, table, outcomes)


def test_zero_time_limit_stops_in_setup():
    with pytest.raises(disclosure.DisclosureError, match="time limit during setup"):
        check_protection(*synthetic_thin(), time_budget_s=0)


def test_allocation_step_limit_leaves_unproven_shares_open():
    w, labels, sources, table, outcomes = synthetic_thin()
    seats = table.loc[table.level == SEAT]
    limits = WorkLimits(solver_call_limit=0, allocation_step_limit=0)
    open_shares = check_protection(w, labels, sources, seats, outcomes, limits=limits)
    assert [f.step for f in open_shares] == ["unresolved", "unresolved"]
    assert not check_protection(w, labels, sources, seats, outcomes)
    # The solver can also prove this range with no published margins.
    assert not check_protection(
        w, labels, sources, seats, outcomes, limits=WorkLimits(allocation_step_limit=0)
    )


def test_reuse_only_the_unchanged_swap_and_match_a_fresh_check():
    w, labels, sources, table, outcomes = synthetic_thin()
    ranges = CountRanges(w, labels, sources, outcomes)
    assert len(ranges.check(table)) == 2
    # Change only A's published constraints. B still determines a count of six.
    table = table.loc[(table.level == SEAT) | (table.reform == B)].copy()
    stats = {}
    found = ranges.check(table, stats=stats)
    assert stats["reused"] == 1
    assert found == check_protection(w, labels, sources, table, outcomes)
    assert [f.cell.reform for f in found] == [B]

    # A new rounding unit or interval invalidates even an identical point estimate.
    table["rounding_base"] = 0.1
    for lo in (0.2, 0.45):
        table.loc[table.level == REGION, "lo"] = lo
        assert ranges.check(table, stats=stats) == check_protection(
            w, labels, sources, table, outcomes
        )
        assert stats["reused"] == 1


def synthetic_cross():
    # Only the first seat's middle group and the second seat enter these margins.
    counts = [(3, 5, 6), (9, 12, 13), (2, 1, 2)]
    signs = np.concatenate([np.repeat([1, -1, 0], group) for group in counts])
    labels = {
        SEAT: np.repeat(["x", "y"], [14, 39]),
        GROUP: np.repeat(["x|middle", "y|middle", "y|other"], [14, 34, 5]),
        "region_by_income": np.repeat(["r|middle", "r|other"], [48, 5]),
    }
    table = pd.DataFrame(
        [
            row(GROUP, "x|middle", GAIN),
            row(GROUP, "x|middle", LOSS),
            row("region_by_income", "r|middle", GAIN, 0.25),
            row("region_by_income", "r|middle", LOSS, 0.35),
            row(SEAT, "y", GAIN, 0.28),
            row(SEAT, "y", LOSS, 0.33),
            row(SEAT, "y", SAME, 0.39),
        ]
    )
    return np.ones(53), labels, np.arange(53), table, {(A, 2026): signs}


def test_two_published_margins_limit_the_middle_group():
    findings = check_protection(*synthetic_cross())
    assert {f.cell.family: (f.lower, f.upper) for f in findings} == {GAIN: (1, 6), LOSS: (4, 9)}
    for f in findings:
        assert f.step == "arithmetic"
        assert {c.level for c in f.rows} == {SEAT, "region_by_income"}


def test_protection_setting_changes_the_required_width():
    assert not check_protection(*synthetic_cross(), protection_households=3)
    assert len(check_protection(*synthetic_cross(), protection_households=10)) == 2
    with pytest.raises(ValueError):
        check_protection(*synthetic_cross(), protection_households=0)


def test_crossing_margins_can_use_two_different_compensating_households():
    # Each published group has 99 gainers in 200 households, at the lower
    # rounding limit. Only the target belongs to both groups. Moving it to
    # losing requires a different new gainer in each group.
    i = np.arange(399)
    labels = {
        SEAT: np.where(i < 200, "x", "y"),
        "region_by_income": np.where((i == 0) | (i >= 200), "low", "high"),
        GROUP: np.where(i == 0, "x|low", "other"),
    }
    signs = np.r_[1, np.tile(np.repeat([1, -1], [98, 101]), 2)]
    table = pd.DataFrame(
        [
            row(GROUP, "x|low", GAIN),
            row(SEAT, "x", GAIN, 0.5),
            row("region_by_income", "low", GAIN, 0.5),
        ]
    )
    stats = {}
    assert not check_protection(
        np.ones(len(i)),
        labels,
        i,
        table,
        {(A, 2026): signs},
        stats=stats,
        limits=WorkLimits(solver_call_limit=0),
    )
    assert stats["allocations_passed"] == 1


def synthetic_indivisible(copies=False):
    labels = {SEAT: np.repeat(["x", "y"], [15, 20]), REGION: np.repeat("r", 35)}
    weights = np.repeat([1.0, 20.0], [15, 20])
    signs = np.repeat([1, -1, 1, -1], [5, 10, 10, 10])
    table = pd.DataFrame([row(SEAT, "x", GAIN), row(REGION, "r", GAIN, 0.49, 0.4, 0.6)])
    # The published gaining weight is between 201.275 and 205.425. Dividing
    # households in y would allow 0–15 gainers in x. Whole households in y
    # must contribute exactly 200, leaving only 2–5 gainers in x.
    sources = np.arange(35)
    if copies:
        # A count of two records may be one household. Count the complement
        # of losing so that both gainers and unchanged copies contribute.
        sources[:6] = [0, 0, 2, 2, 4, 4]
        signs[1] = 0
        table["outcome"] = LOSS
        table.loc[table.level == REGION, "value"] = 0.51
    return weights, labels, sources, table, {(A, 2026): signs}


@pytest.mark.parametrize("copies", [False, True])
def test_wide_continuous_range_does_not_prove_a_pass(copies):
    (finding,) = check_protection(*synthetic_indivisible(copies))
    family, low = (LOSS, 1) if copies else (GAIN, 2)
    assert finding.cell == Cell(SEAT, "x", A, 2026, family)
    assert finding.side == ("complement" if copies else "category")
    assert finding.required == 10
    assert (finding.step, finding.lower, finding.upper) == ("solver", low, 5)
    assert finding.attained == (low, 5)
    assert finding.rows == (Cell(REGION, "r", A, 2026, family),)


def test_zero_solver_calls_keeps_open_range_as_a_finding():
    stats = {}
    (finding,) = check_protection(
        *synthetic_indivisible(), limits=WorkLimits(solver_call_limit=0), stats=stats
    )
    assert finding.step == "unresolved"
    assert finding.rows == (Cell(REGION, "r", A, 2026, GAIN),)
    assert stats["primary"] == stats["unresolved"] == 1
    assert stats["solver_calls"] == stats["solver_failed"] == 0


@pytest.mark.parametrize("invalid", [-1, np.nan, np.inf, True, 1.25])
@pytest.mark.parametrize("setting", vars(WorkLimits()))
def test_work_limits_must_be_nonnegative_integers(invalid, setting):
    with pytest.raises(ValueError, match=setting):
        WorkLimits(**{setting: invalid})


def test_solver_repeats_with_fixed_nodes_and_one_thread(monkeypatch):
    from scipy import optimize

    calls = []
    milp = optimize.milp

    def measured(*args, options, **kwargs):
        assert options["threads"] == 1 and options["node_limit"] == 8
        assert "time_limit" not in options
        result = milp(*args, options=options, **kwargs)
        calls.append((result.status, result.mip_node_count, result.fun))
        return result

    monkeypatch.setattr(optimize, "milp", measured)
    limits = WorkLimits(node_limit=8, solver_call_limit=1)
    first = check_protection(*synthetic_indivisible(), limits=limits)
    assert check_protection(*synthetic_indivisible(), limits=limits) == first
    assert len(calls) == 2 and calls[0] == calls[1]


def test_count_objectives_share_the_call_limit(monkeypatch):
    from scipy import optimize

    def incomplete_solve(*args, **kwargs):
        return optimize.OptimizeResult(success=False, x=None)

    monkeypatch.setattr(optimize, "milp", incomplete_solve)
    stats = {}
    (finding,) = check_protection(
        *synthetic_indivisible(), limits=WorkLimits(solver_call_limit=1), stats=stats
    )
    assert stats["solver_calls"] == 1 and finding.step == "unresolved"


def test_time_limit_during_solver_stops_the_check(monkeypatch):
    from scipy import optimize

    now = 0.0

    def slow_solve(*args, **kwargs):
        nonlocal now
        now += 10
        return optimize.OptimizeResult(success=False, x=None)

    monkeypatch.setattr(protection.time, "monotonic", lambda: now)
    monkeypatch.setattr(optimize, "milp", slow_solve)
    with pytest.raises(disclosure.DisclosureError, match="time limit during solver"):
        check_protection(*synthetic_indivisible(), time_budget_s=5)


def test_interval_restricts_the_complement_and_secondary_rows_are_ignored():
    labels = {SEAT: np.repeat(["x", "y"], 20), REGION: np.repeat("r", 40)}
    weights = np.repeat([1.0, 0.01], 20)
    signs = np.repeat([1, -1, 1, -1], [8, 12, 10, 10])
    table = pd.DataFrame(
        [
            row(SEAT, "x", LOSS),
            row(SEAT, "x", SAME),
            row(SEAT, "x", "average_change"),
            row(REGION, "r", LOSS, 0.6, 0.4, 0.6),
        ]
    )
    table["rounding_base"] = 0.1
    (finding,) = check_protection(weights, labels, np.arange(40), table, {(A, 2026): signs})
    # Rounding alone allows seven non-losers. The upper interval limit excludes seven.
    assert finding.cell.family == LOSS
    assert (finding.side, finding.lower, finding.upper) == ("complement", 8, 9)


def synthetic_repeats():
    sizes = [15, 7, 7, 7]
    seats = np.repeat(["x", "y", "z", "w"], sizes)
    labels = {SEAT: seats, REGION: np.repeat("r", 36)}
    sources = np.arange(36)
    sources[[15, 22, 29]] = 0
    signs = np.concatenate([np.resize([1, -1, 0], n) for n in sizes])
    table = pd.DataFrame(
        [
            *(row(SEAT, "x", family) for family in (GAIN, LOSS, SAME)),
            row(REGION, "r", GAIN, 0.3),
            row(REGION, "r", LOSS, 0.3),
            row(REGION, "r", SAME, 0.4),
        ]
    )
    # Here the two shares are published to tenths. Their remainder has two rounding errors.
    table["rounding_base"] = 0.1
    return np.where(seats == "x", 2.0, 0.25), labels, sources, table, {(A, 2026): signs}


def test_repeated_household_and_no_change_rounding_are_order_independent():
    weights, labels, sources, table, outcomes = synthetic_repeats()
    findings = check_protection(weights, labels, sources, table, outcomes)
    assert {f.cell.family: (f.lower, f.upper) for f in findings} == {
        GAIN: (2, 6),
        LOSS: (2, 6),
        SAME: (3, 8),
    }
    order = np.random.default_rng(42).permutation(len(weights))
    assert findings == check_protection(
        weights[order],
        {level: codes[order] for level, codes in labels.items()},
        sources[order],
        table,
        {swap: signs[order] for swap, signs in outcomes.items()},
    )


def test_counting_records_misses_three_primary_shares():
    # The original repeats are across seats. Repeat households within a seat
    # too, so counting records gives 12 per category in place of four.
    group = np.repeat(["a", "b", "c", "d", "e", "f"], [2, 2, 3, 1, 1, 3])
    signs = np.array([1, 1, -1, -1, 0, 0, 0, -1, 1, 1, -1, 0])
    labels = {
        SEAT: np.repeat(["x", "y"], [36, 50]),
        "group": np.r_[np.repeat(group, 3), np.repeat(list("abcde"), 10)],
    }
    sources = np.r_[np.repeat(np.arange(12), 3), np.arange(12, 62)]
    outcomes = {(A, 2026): np.r_[np.repeat(signs, 3), np.repeat([1, -1, 0, -1, 1], 10)]}
    # Two must gain, two must lose, three cannot change. One other
    # household cannot gain and one cannot lose. Three are unrestricted.
    table = pd.DataFrame(
        [
            *(row(SEAT, "x", family) for family in (GAIN, LOSS, SAME)),
            row("group", "a", GAIN, 1, 1, 1),
            row("group", "b", LOSS, 1, 1, 1),
            row("group", "c", SAME, 1, 1, 1),
            row("group", "d", GAIN, 0, 0, 0),
            row("group", "e", LOSS, 0, 0, 0),
        ]
    )
    weights = np.ones(len(sources))
    findings = check_protection(weights, labels, sources, table, outcomes)
    assert {f.cell.family: (f.lower, f.upper) for f in findings} == {
        GAIN: (2, 6),
        LOSS: (2, 6),
        SAME: (3, 8),
    }
    assert all(f.upper - f.lower < f.required == 10 for f in findings)
    stats = {}
    assert not check_protection(
        weights, labels, np.arange(len(sources)), table, outcomes, stats=stats
    )
    assert stats["primary"] == 0


def test_copies_can_be_on_different_sides_but_count_once_per_side():
    labels = {SEAT: np.repeat(["x", "y"], [3, 20]), "group": np.tile(["g", "l"], 12)[:23]}
    sources = np.r_[0, 0, 0, np.arange(1, 21)]
    signs = np.where(labels["group"] == "g", 1, -1)
    table = pd.DataFrame(
        [
            row(SEAT, "x", GAIN),
            row("group", "g", GAIN, 1, 1, 1),
            row("group", "l", LOSS, 1, 1, 1),
        ]
    )
    (finding,) = check_protection(np.ones(23), labels, sources, table, {(A, 2026): signs})
    assert (finding.required, finding.lower, finding.upper) == (1, 1, 1)


def synthetic_probe(seed, seats_per_region, withheld_seats):
    """Reuse the probe households and build just their published share margins."""
    results = synthetic_world(seed, seats_per_region)
    data = results[0].arrays
    labels, _ = _levels(data)
    outcomes = {(r.swap.scenario.id, 2026): np.sign(r.swap.net_change) for r in results}
    signs = outcomes[A, 2026]
    assert np.array_equal(signs, outcomes[B, 2026])
    assert (data["weight"] == 1).all() and (signs != 0).all()
    # Where any income group is thin, withhold the seat's entire breakdown.
    groups = pd.crosstab(labels[GROUP], signs)
    thin = {code.split("|")[0] for code in groups.index[groups.min(axis=1) < 10]}
    withheld = {f"E14{i:06d}" for i in withheld_seats}
    rows = []
    for level, codes in labels.items():
        for area in np.unique(codes):
            values = signs[codes == area]
            hide = (level == SEAT and area in withheld) or (
                level == GROUP and area.split("|")[0] in thin
            )
            for family, sign in ((GAIN, 1), (LOSS, -1), (SAME, 0)):
                if family == SAME and level not in GEOGRAPHIES:
                    continue
                # The broader totals publish only the losing share.
                visible = not hide and (level not in (REGION, "national") or family == LOSS)
                value = round(float(np.mean(values == sign)), 2) if visible else None
                for swap in (A, B):
                    rows.append(
                        row(level, area, family, value, hi=0 if sign == 0 else 1, reform=swap)
                    )
    return data["weight"], labels, data["source_household_id"], pd.DataFrame(rows), outcomes


@pytest.mark.parametrize(
    "seed,size,withheld,primary",
    [
        (42, 10, [1, 10, 11, 20, 23, 29], 128),
        (67, 12, [1, 12, 13, 24, 34, 35], 192),
    ],
)
def test_probe_shares_have_allocations_including_groups_below_ten(seed, size, withheld, primary):
    stats = {}
    findings = check_protection(*synthetic_probe(seed, size, withheld), stats=stats)
    assert not findings, str(stats)
    assert stats["primary"] == primary
    assert stats["allocations_passed"] + stats["solver_passed"] == primary
