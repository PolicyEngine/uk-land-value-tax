"""Private count ranges for withheld primary shares in a joint publication.

The reader knows every record's weight, memberships and source. An allocation
assigns a category to each record. A source counts once on a side if any of
its records in the group is on that side. Copies can have different outcomes.
"""

import time
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from math import ceil, floor, isfinite
from numbers import Integral
from warnings import catch_warnings, filterwarnings

import numpy as np
import pandas as pd
from policyengine.disclosure import DisclosureError, DisclosureSettings
from policyengine.disclosure.noise import canonical_source_ids
from policyengine.disclosure.schema import (
    SHARE_GAINING,
    SHARE_LOSING,
    SHARE_NO_CHANGE,
    SHARE_OUTCOMES,
    TIERS,
    WITHHELD,
)
from policyengine.disclosure.support import family_supports, primary_tier

from .linear_audit import Cell

__all__ = ["CountRanges", "WorkLimits", "check_protection"]

DEFAULT_PROTECTION_HOUSEHOLDS = 10
DEFAULT_TIME_BUDGET_S = 1200.0

_CATEGORY = {SHARE_GAINING: 0, SHARE_LOSING: 1, SHARE_NO_CHANGE: 2}


@dataclass(frozen=True)
class WorkLimits:
    """Deterministic work per solver call, check and allocation search."""

    node_limit: int = 128
    solver_call_limit: int = 2048
    solver_record_limit: int = 5000
    allocation_step_limit: int = 10000

    def __post_init__(self):
        for name, value in vars(self).items():
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")


DEFAULT_LIMITS = WorkLimits()


def _check_time(end, step):
    now = time.monotonic()
    if now >= end:
        raise DisclosureError(f"Count-range check exceeded the time limit during {step}")
    return now


@dataclass(frozen=True)
class _Finding:
    cell: Cell
    side: str
    required: int
    lower: int
    upper: int
    attained: tuple[int, int]
    step: str
    rows: tuple[Cell, ...]


@dataclass
class _Target:
    cell: Cell
    group: int
    category: int
    complement: bool
    required: int
    lower: int
    upper: int
    minimum: int
    maximum: int
    step: str = ""
    rows: tuple[Cell, ...] = ()

    def on_side(self, category):
        return (category == self.category) ^ self.complement


class _Groups:
    """One index for all levels, in a canonical order even within a source."""

    def __init__(self, weights, memberships, sources, outcomes):
        w = np.asarray(weights, dtype=float)
        if w.ndim != 1 or not np.isfinite(w).all() or (w < 0).any() or not w.any():
            raise ValueError("Expected finite non-negative weights with a positive total")
        ids = pd.factorize(canonical_source_ids(sources), sort=True)[0]
        labels = {k: np.asarray(v, dtype=object) for k, v in sorted(memberships.items())}
        signs = {k: np.asarray(v) for k, v in sorted(outcomes.items())}
        if not labels or any(a.shape != w.shape for a in (ids, *labels.values(), *signs.values())):
            raise ValueError("Expected aligned weights, memberships, source IDs and outcomes")
        if any(not np.isin(v, [-1, 0, 1]).all() for v in signs.values()):
            raise ValueError("Expected outcomes of -1, 0 or 1")
        if any(pd.isna(v).any() for v in labels.values()):
            raise ValueError("Missing group membership")
        labels = {k: v.astype(str) for k, v in labels.items()}
        self.levels = list(labels)
        order = np.lexsort((*signs.values(), w, *labels.values(), ids))
        order = order[w[order] > 0]
        self.w = w[order]
        self.ids = ids[order]
        self.truth = {
            k: np.array([2, 0, 1], dtype=np.int8)[s[order].astype(int)] for k, s in signs.items()
        }
        self.index = {}
        self.records = []
        links = []
        for level, values in labels.items():
            codes, names = pd.factorize(values[order], sort=True)
            links.append(codes + len(self.records))
            groups = np.split(np.argsort(codes, kind="stable"), np.bincount(codes).cumsum()[:-1])
            for name, records in zip(names, groups):
                self.index[level, str(name)] = len(self.records)
                self.records.append(records)
        self.links = np.column_stack(links).astype(np.int32)
        self.sizes = np.array([len(r) for r in self.records])
        self.total = np.array([self.w[r].sum() for r in self.records])
        if not np.isfinite(self.total).all():
            raise ValueError("Group weight overflow")
        self.overlap = lru_cache(maxsize=128)(lambda g: self.intersections(self.records[g]))

    def intersections(self, records):
        return np.bincount(
            self.links[records].ravel(),
            weights=np.repeat(self.w[records], self.links.shape[1]),
            minlength=len(self.records),
        )


def _tables(table, prior):
    """Keep the intervals of earlier publications, including repeated keys."""
    withheld = defaultdict(set)
    published = defaultdict(list)
    for edition, frame in enumerate((table, *prior)):
        shares = frame[frame.outcome.isin(SHARE_OUTCOMES)]
        units = {}
        rows = {}
        for r in shares.itertuples():
            cell = Cell(r.level, str(r.area_code), r.reform, int(r.year), r.outcome)
            key = cell.reform, cell.year
            if edition and key not in withheld:
                continue
            if r.tier not in TIERS:
                raise ValueError("Unknown share tier")
            if r.tier == WITHHELD:
                if not edition:
                    withheld[key].add(cell)
                continue
            if str(getattr(r, "noise", False)) != "False":
                raise ValueError("Expected unnoised published shares")
            base = getattr(r, "rounding_base", None)
            unit = Fraction("0.01") if pd.isna(base) else Fraction(str(base))
            if pd.isna(base) and not (Fraction(str(r.value)) / unit).is_integer():
                # Earlier files can visibly carry the layer's finer precision.
                unit = Fraction("0.001")
            if not 0 < unit <= 1 or cell in rows:
                raise ValueError("Invalid rounding base or duplicate published share")
            units[cell] = unit
            rows[cell] = r
        for cell, r in sorted(rows.items()):
            value, lo, hi = (Fraction(str(v)) for v in (r.value, r.lo, r.hi))
            if not 0 <= lo <= value <= hi <= 1:
                raise ValueError("Invalid published share interval")
            error = units[cell] / 2
            if cell.family == SHARE_NO_CHANGE:
                # The remainder uses both rounding errors, even at a clipped endpoint.
                error = (
                    sum(
                        units.get(Cell(*cell.location, cell.reform, cell.year, family), units[cell])
                        for family in (SHARE_GAINING, SHARE_LOSING)
                    )
                    / 2
                )
            published[cell.reform, cell.year].append(
                (cell, max(lo, value - error), min(hi, value + error), (lo, hi, value, units[cell]))
            )
    return withheld, published


class _System:
    """All published constraints and primary shares for one swap and year."""

    def __init__(self, groups, key, withheld, published, settings, width):
        self.groups = groups
        self.truth = groups.truth[key]
        self.lo = np.zeros((len(groups.records), 3))
        self.hi = np.repeat(groups.total[:, None], 3, axis=1)
        self.rows = defaultdict(set)
        self.intervals = {}
        for cell, lo, hi, _ in published:
            g, c = groups.index[cell.location], _CATEGORY[cell.family]
            self.rows[g].add(cell)
            lower, upper = self.intervals.get((g, c), (0, 1))
            lower, upper = max(lower, lo), min(upper, hi)
            self.intervals[g, c] = lower, upper
            self.lo[g, c] = float(lower) * groups.total[g]
            self.hi[g, c] = float(upper) * groups.total[g]

        self.allowed = np.ones((len(self.truth), 3), dtype=bool)
        self.start = np.zeros_like(self.lo)
        for g, records in enumerate(groups.records):
            weights = groups.w[records]
            self.start[g] = np.bincount(self.truth[records], weights, minlength=3)
            if g not in self.rows:
                continue
            for c in range(3):
                if self.hi[g, c] == 0:
                    self.allowed[records, c] = False
                if self.lo[g, c] == groups.total[g]:
                    self.allowed[records[:, None], [c - 1, c - 2]] = False
            # Equal weights put each published total on a whole-record grid.
            if np.all(weights == weights[0]):
                for c in range(3):
                    if (g, c) in self.intervals:
                        lo, hi = self.intervals[g, c]
                        self.lo[g, c] = ceil(lo * len(records)) * weights[0]
                        self.hi[g, c] = floor(hi * len(records)) * weights[0]
        if not self.allowed[np.arange(len(self.truth)), self.truth].all() or not self.valid(
            self.truth, self.rows, self.start
        ):
            raise ValueError("Starting allocation disagrees with published shares")

        self.targets = defaultdict(list)
        for cell in sorted(withheld):
            g, c = groups.index[cell.location], _CATEGORY[cell.family]
            records = groups.records[g]
            ids = groups.ids[records]
            supports = family_supports(
                groups.w[records], (self.truth[records] == c).astype(float), ids, cell.family
            )
            failing = [
                (s.n_sources, side)
                for side, s in enumerate(supports)
                if primary_tier(s, settings, one_area_per_record=True, noise=False)[0] == WITHHELD
            ]
            if failing:
                count, side = min(failing)
                n = len(np.unique(ids))
                self.targets[g].append(
                    _Target(cell, g, c, bool(side), min(width, n), 0, n, count, count)
                )

    def valid(self, allocation, groups, totals):
        """Check whole allocations independently of solver and move tolerances."""
        for g in groups:
            if g not in self.rows:
                continue
            total = self.groups.total[g]
            sums = totals[g]
            tolerance = 1e-10 * total
            for c in range(3):
                if (g, c) not in self.intervals:
                    continue
                if sums[c] < self.lo[g, c] - tolerance or sums[c] > self.hi[g, c] + tolerance:
                    return False
                lo, hi = self.intervals[g, c]
                # At a rounding boundary, compare exact weighted sums. A tiny
                # excess accepted by a solver cannot certify a pass.
                if (0 < lo < 1 and sums[c] <= float(lo) * total + tolerance) or (
                    0 < hi < 1 and sums[c] >= float(hi) * total - tolerance
                ):
                    r = self.groups.records[g]
                    w = self.groups.w[r]
                    cats = allocation[r]
                    if np.all(w == w[0]):
                        ratio = Fraction(int(np.sum(cats == c)), len(w))
                    else:
                        ratio = sum(map(Fraction, w[cats == c])) / sum(map(Fraction, w))
                    if not lo <= ratio <= hi:
                        return False
        return True

    def pending(self):
        return [t for ts in self.targets.values() for t in ts if not t.step]

    def candidates(self, target):
        """Prefer the arithmetic witnesses, then directly overlapping rows.

        For a solver bound, disjoint rows can also matter through a shared
        parent. Include connected published margins as fallback candidates.
        """
        if target.step == "arithmetic":
            return target.rows
        result = dict.fromkeys(target.rows)
        seen = set()
        pending = deque([target.group])
        while pending:
            group = pending.popleft()
            links = self.groups.links[self.groups.records[group]]
            for g in np.unique(links):
                if g not in seen and g in self.rows:
                    seen.add(g)
                    result.update(dict.fromkeys(sorted(self.rows[g])))
                    if target.step == "solver":
                        pending.append(g)
        return tuple(result)

    def observe(self, allocation, changed, step, stats, end):
        """One allocation may widen the attained range for many shares."""
        # Recompute changes from the final record categories. Repeated moves
        # of the same donor must only enter once. Unchanged rows still fit.
        changed = np.unique(changed)
        if not self.allowed[changed, allocation[changed]].all():
            return
        links = self.groups.links[changed]
        touched = np.unique(links)
        totals = self.start.copy()
        w = self.groups.w[changed, None]
        np.add.at(totals, (links, self.truth[changed, None]), -w)
        np.add.at(totals, (links, allocation[changed, None]), w)
        if not self.valid(allocation, touched, totals):
            return
        for g in touched:
            for t in self.targets.get(g, ()):
                if t.step:
                    continue
                records = self.groups.records[g]
                on_side = records[t.on_side(allocation[records])]
                count = len(np.unique(self.groups.ids[on_side]))
                _check_time(end, step)
                t.minimum = min(t.minimum, count)
                t.maximum = max(t.maximum, count)
                if t.maximum - t.minimum >= t.required:
                    t.step = step
                    stats[step + "_passed"] += 1
        return totals


def _weight_bounds(system, target):
    """Bound a category's weight on T by one margin, a sum or a difference.

    For the difference P - Q, only the part of P outside both Q and T
    can supply a positive excess over T. Conversely, T - (P - Q) can
    use T outside P plus Q, less the overlap of P and Q outside T.
    For a sum use the capacity of T covered by either margin.
    """
    a = system.groups
    t, c = target.group, target.category
    capacity = a.total
    # Also use the fact that every record has exactly one category.
    other = [c - 1, c - 2]
    lo = np.maximum(system.lo[:, c], capacity - system.hi[:, other].sum(axis=1))
    hi = np.minimum(system.hi[:, c], capacity - system.lo[:, other].sum(axis=1))
    inside = a.overlap(t)
    rows = a.records[t]
    low, high = 0.0, capacity[t]
    lower_rows = upper_rows = ()
    # Accumulated roundoff can only relax these outer bounds.
    slack = 1e-10 * capacity
    for p in np.flatnonzero(inside > 0):
        if p not in system.rows:
            continue
        left = lo[p] - capacity[p] + inside[p] - slack[p]
        right = hi[p] + capacity[t] - inside[p] + slack[p]
        if left > low:
            low, lower_rows = left, ((p, True),)
        if right < high:
            high, upper_rows = right, ((p, False),)
        common = a.intersections(rows[(a.links[rows] == p).any(axis=1)])
        outside = a.overlap(p) - common
        # Q can be disjoint from T, as in two crossing group breakdowns.
        for lower, upper, addition in (
            (left + outside - hi, right + capacity - outside - lo, False),
            (left + inside - common - capacity + lo, right - inside + common + hi, True),
        ):
            lower -= slack
            upper += slack
            q = lower.argmax()
            if lower[q] > low:
                low, lower_rows = lower[q], ((p, True), (q, addition))
            q = upper.argmin()
            if upper[q] < high:
                high, upper_rows = upper[q], ((p, False), (q, not addition))
    used = set()
    for g, lower in lower_rows + upper_rows:
        # The margin may come directly from this share or by subtracting
        # the other categories. Name only the rows used in this bound.
        direct = (lo[g] == system.lo[g, c]) if lower else (hi[g] == system.hi[g, c])
        for cell in system.rows.get(g, ()):
            k = _CATEGORY[cell.family]
            bounds_other = system.hi[g, k] < capacity[g] if lower else system.lo[g, k] > 0
            if (direct and k == c) or (not direct and k != c and bounds_other):
                used.add(cell)
    if target.complement:
        low, high = capacity[t] - high, capacity[t] - low
    return low, high, used


def _arithmetic(system, target):
    a = system.groups
    r = a.records[target.group]
    low, high, used = _weight_bounds(system, target)
    # A source can supply at most the weight of all its eligible copies.
    # Counting it requires at least the weight of the lightest eligible copy.
    side = target.on_side(np.arange(3))
    allowed = system.allowed[r]
    possible = allowed[:, side].any(axis=1)
    forced = ~allowed[:, ~side].any(axis=1)
    _, source = np.unique(a.ids[r], return_inverse=True)
    w = a.w[r]
    most = np.bincount(source, weights=w * possible)
    least = np.full(len(most), np.inf)
    np.minimum.at(least, source[possible], w[possible])
    slack = 1e-10 * a.total[target.group]
    target.lower = max(
        len(np.unique(source[forced])),
        int(np.searchsorted(np.r_[0.0, np.sort(most)[::-1].cumsum()], low - slack)),
    )
    target.upper = int(np.searchsorted(np.sort(least).cumsum(), high + slack, side="right"))
    if forced.any() or not possible.all():
        for g in np.unique(a.links[r]):
            for cell in system.rows.get(g, ()):
                c = _CATEGORY[cell.family]
                if system.hi[g, c] == 0 or system.lo[g, c] == a.total[g]:
                    used.add(cell)
    target.rows = tuple(sorted(used))
    if target.upper - target.lower < target.required:
        target.step = "arithmetic"


def _move(system, target, allocation, sums, changed, i, new):
    """Try a move, then compensate it in the smallest margin it would cross."""
    a = system.groups
    old, weight = allocation[i], a.w[i]
    if not system.allowed[i, new]:
        return False
    groups = a.links[i]
    room = np.minimum(
        sums[groups, old] - system.lo[groups, old], system.hi[groups, new] - sums[groups, new]
    )
    tight_mask = room < weight - a.total[groups] * 1e-12
    tight = groups[tight_mask]
    if len(tight):
        candidates = a.records[min(tight, key=lambda g: len(a.records[g]))]
        candidates = candidates[(allocation[candidates] == new) & system.allowed[candidates, old]]
        # The exchange must compensate every tight margin at once.
        candidates = candidates[
            (a.links[candidates][:, tight_mask] == tight).all(axis=1)
            & (a.links[candidates] != target.group).all(axis=1)
        ]
        if not len(candidates):
            return False
        order = np.argsort(abs(a.w[candidates] - weight), kind="stable")
        candidates = candidates[order[:128]]
        donors = a.links[candidates]
        same = donors == groups
        # Shared margins move by the difference in weights. Margins unique
        # to the donor must have room for its entire weight in reverse.
        reverse = np.minimum(
            sums[donors, new] - system.lo[donors, new], system.hi[donors, old] - sums[donors, old]
        )
        delta = a.w[candidates, None] - weight * same
        ok = (delta <= reverse + a.total[donors] * 1e-12) & (
            ~same | (-delta <= room + a.total[groups] * 1e-12)
        )
        matches = np.flatnonzero(ok.all(axis=1))
        if not len(matches):
            return False
        j = candidates[matches[0]]
        donor = a.links[j]
        sums[donor, new] -= a.w[j]
        sums[donor, old] += a.w[j]
        allocation[j] = old
        changed.append(j)
    sums[groups, old] -= weight
    sums[groups, new] += weight
    allocation[i] = new
    changed.append(i)
    return True


def _compensate(system, target, allocation, sums, changed, i, new):
    """Two crossing margins may need different compensating households."""
    a = system.groups
    if not system.allowed[i, new]:
        return False
    old, groups = allocation[i], a.links[i]
    room = np.minimum(
        sums[groups, old] - system.lo[groups, old], system.hi[groups, new] - sums[groups, new]
    )
    tight = groups[room < a.w[i] - a.total[groups] * 1e-12]
    if len(tight) < 2:
        return False
    for g in sorted(tight, key=lambda k: len(a.records[k])):
        # First free space in one margin without crossing any others.
        r = a.records[g]
        r = r[(allocation[r] == new) & system.allowed[r, old]]
        r = r[(a.links[r] != target.group).all(axis=1)][:128]
        donors = a.links[r]
        reverse = np.minimum(
            sums[donors, new] - system.lo[donors, new], system.hi[donors, old] - sums[donors, old]
        )
        r = r[(reverse >= a.w[r, None]).all(axis=1)]
        if not len(r):
            continue
        j = r[np.argmin(abs(a.w[r] - a.w[i]))]
        donor = a.links[j]
        before = sums[donor].copy()
        sums[donor, new] -= a.w[j]
        sums[donor, old] += a.w[j]
        allocation[j] = old
        if _move(system, target, allocation, sums, changed, i, new):
            changed.append(j)
            return True
        allocation[j] = new
        sums[donor] = before
    return False


def _construct(system, target, end, stats, limit):
    """Start each direction from the scorer's allocation."""
    a = system.groups
    r = a.records[target.group]
    for increase in (False, True):
        if target.step:
            return
        _check_time(end, "allocations")
        allocation = system.truth.copy()
        sums = system.start.copy()
        changed = []
        on_side = target.on_side(allocation[r])
        destinations = np.flatnonzero(target.on_side(np.arange(3)) == increase)
        present = set(a.ids[r[on_side]])
        for i in r[on_side != increase][:limit]:
            _check_time(end, "allocations")
            if increase and a.ids[i] in present:
                continue
            for c in destinations:
                if _move(system, target, allocation, sums, changed, i, c) or _compensate(
                    system, target, allocation, sums, changed, i, c
                ):
                    present.add(a.ids[i])
                    break
            if increase and len(present) - target.minimum >= target.required:
                break
        if changed:
            system.observe(allocation, changed, "allocations", stats, end)


def _cycles(system, end, stats, limit, axis):
    """Exchange equal weights around cycles of local and broader groups.

    A record joins its published seat memberships to its other published
    memberships. Along a cycle of alternating gains and losses, reversing
    every outcome preserves every margin. A path outside the target group
    can therefore compensate a change to one record inside it.
    """
    a = system.groups
    if not np.all(a.w == a.w[0]) or np.any(system.truth == 2):
        return
    local = np.array(
        [level.startswith("constituency") or (bool(axis) and axis in level) for level in a.levels]
    )
    if not local.any() or local.all():
        return
    shown = np.where(np.isin(a.links, list(system.rows)), a.links, -1)
    row = np.unique(shown[:, local], axis=0, return_inverse=True)[1].ravel()
    col = np.unique(shown[:, ~local], axis=0, return_inverse=True)[1].ravel()
    col += row.max() + 1
    edges = defaultdict(list)
    for i, (u, v) in enumerate(zip(row, col)):
        edges[u].append((v, i))
        edges[v].append((u, i))

    for target in system.pending():
        records = a.records[target.group]
        exclude = set(records)
        for new in (0, 1):
            if target.step:
                break
            allocation = system.truth.copy()
            for i in records[allocation[records] != new][:limit]:
                _check_time(end, "allocations")
                start, goal = col[i], row[i]
                queue = deque([(start, new)])
                path = {start: None}
                while queue and goal not in path:
                    u, category = queue.popleft()
                    for v, j in edges[u]:
                        if v not in path and j not in exclude and allocation[j] == category:
                            path[v] = (u, j)
                            queue.append((v, 1 - category))
                if goal in path:
                    allocation[i] = new
                    while goal != start:
                        goal, j = path[goal]
                        allocation[j] ^= 1
            changed = np.flatnonzero(allocation != system.truth)
            if len(changed):
                sums = system.observe(allocation, changed, "allocations", stats, end)
                if target.step or sums is None:
                    continue
                # The exact exchanges can leave room for a final move
                # within the rounding intervals.
                extra = []
                for i in records[allocation[records] != new][:limit]:
                    _move(system, target, allocation, sums, extra, i, new)
                if extra:
                    system.observe(allocation, np.r_[changed, extra], "allocations", stats, end)


class _Solver:
    """Reuse the sparse constraints for each count objective.

    Each record has three binary indicators summing to one. For a repeated
    source the objective needs another binary indicator z. If k copies are on
    this side out of m, z <= k <= m*z makes z equal to their logical OR.
    """

    def __init__(self, system, targets, records, optimize):
        from scipy import sparse

        self.milp = optimize.milp
        self.records = records
        a = system.groups
        local = np.full(len(a.w), -1, dtype=int)
        local[records] = np.arange(len(records))
        n = len(records)
        indices, values, lower, upper = [], [], [], []

        def row(cols, coeffs, lo, hi):
            indices.append(cols)
            values.append(coeffs)
            lower.append(lo)
            upper.append(hi)

        for g, c in system.intervals:
            r = a.records[g]
            r = r[local[r] >= 0]
            if not len(r):
                continue
            # For a local search, keep the rest of the allocation fixed.
            fixed = system.start[g, c] - a.w[r[system.truth[r] == c]].sum()
            scale = a.total[g] / len(a.records[g])
            row(
                3 * local[r] + c,
                a.w[r] / scale,
                (system.lo[g, c] - fixed) / scale,
                (system.hi[g, c] - fixed) / scale,
            )

        self.objectives = {}
        size = 3 * n
        for target in targets:
            r = a.records[target.group]
            cats = np.flatnonzero(target.on_side(np.arange(3)))
            columns = 3 * local[r, None] + cats
            starts = np.flatnonzero(np.r_[True, np.diff(a.ids[r]) != 0])
            counts = np.diff(np.r_[starts, len(r)])
            objective = list(columns[starts[counts == 1]].ravel())
            for start, count in zip(starts[counts > 1], counts[counts > 1]):
                block = columns[start : start + count].ravel()
                cols = np.r_[block, size]
                ones = np.ones(len(block))
                row(cols, np.r_[ones, -1], 0, np.inf)
                row(cols, np.r_[ones, -count], -np.inf, 0)
                objective.append(size)
                size += 1
            self.objectives[target.cell] = np.asarray(objective, dtype=np.int32)

        matrix = sparse.csr_matrix(
            (np.ones(3 * n), np.arange(3 * n), np.arange(0, 3 * n + 1, 3)), shape=(n, size)
        )
        # A trial may have removed the last published margin.
        if indices:
            offsets = np.r_[0, np.cumsum([len(x) for x in indices])]
            margins = sparse.csr_matrix(
                (np.concatenate(values), np.concatenate(indices), offsets), shape=(len(lower), size)
            )
            matrix = sparse.vstack([matrix, margins], format="csc")
        self.constraints = optimize.LinearConstraint(
            matrix, np.r_[np.ones(n), lower], np.r_[np.ones(n), upper]
        )
        allowed = system.allowed[records]
        if len(records) < len(a.w) and not np.any(system.truth[records] == 2):
            allowed[:, 2] = False
        self.bounds = optimize.Bounds(0, np.r_[allowed.ravel(), np.ones(size - 3 * n)])

    def solve(self, system, target, direction, end, stats, node_limit):
        costs = np.zeros(self.bounds.ub.size)
        costs[self.objectives[target.cell]] = direction
        _check_time(end, "solver")
        stats["solver_calls"] += 1
        with catch_warnings():
            # SciPy forwards the thread and feasibility settings to HiGHS.
            filterwarnings(
                "ignore",
                message="Unrecognized options detected: .*These will be passed to HiGHS verbatim",
                category=RuntimeWarning,
            )
            result = self.milp(
                costs,
                integrality=1,
                bounds=self.bounds,
                constraints=self.constraints,
                options={
                    "node_limit": node_limit,
                    "mip_rel_gap": 0.0,
                    "threads": 1,
                    "mip_feasibility_tolerance": 1e-9,
                },
            )
        _check_time(end, "solver")
        if result.x is None:
            return
        # A feasible allocation can establish a pass even at the node limit.
        allocation = system.truth.copy()
        allocation[self.records] = result.x[: 3 * len(self.records)].reshape(-1, 3).argmax(axis=1)
        system.observe(allocation, np.flatnonzero(allocation != system.truth), "solver", stats, end)
        # Holding records fixed can prove a pass but cannot prove a failure.
        if result.success and len(self.records) == len(allocation):
            count = round(direction * result.fun)
            if direction == 1:
                target.lower = max(target.lower, min(count, target.minimum))
            else:
                target.upper = min(target.upper, max(count, target.maximum))


def _local_records(system, seat, limit):
    """Allow nearby exchanges before attempting an unrestricted allocation."""
    a = system.groups
    records = a.records[seat]
    large = len(a.w) > limit
    if "region" not in a.levels or (not large and len(records) >= 200):
        return records
    region = a.levels.index("region")
    groups = [i for i, level in enumerate(a.levels) if level.startswith("constituency_by_")]
    neighbours = []
    room = limit - len(records)
    for (level, _), g in a.index.items():
        if level != "constituency" or g == seat:
            continue
        other = a.records[g]
        if a.links[other[0], region] != a.links[records[0], region]:
            continue
        if large:
            # Even with published seat totals, records in small groups
            # can trade outcomes with other groups in their seat. Include
            # these first and keep every published margin constrained.
            if groups:
                sizes = a.sizes[a.links[other][:, groups]]
                order = np.argsort(sizes.min(axis=1), kind="stable")
                other = other[order]
            other = other[:24]
        elif g in system.rows:
            continue
        if len(other) <= room:
            neighbours.append(other)
            room -= len(other)
        if len(neighbours) == (8 if large else 2) or room <= 0:
            break
    return np.concatenate([records, *neighbours]) if neighbours else records


def _solve(system, end, stats, limits):
    if not system.pending() or not limits.solver_call_limit or not limits.solver_record_limit:
        return
    try:
        from scipy import optimize
    except ImportError:
        return  # Unresolved cells remain findings without a solver.

    def search(targets, records):
        if (
            len(records) > limits.solver_record_limit
            or stats["solver_calls"] >= limits.solver_call_limit
        ):
            return
        _check_time(end, "solver")
        solver = _Solver(system, targets, records, optimize)
        for t in targets:
            for direction in (1, -1):
                if stats["solver_calls"] >= limits.solver_call_limit:
                    return
                if t.step:
                    break
                if (direction == 1 and t.minimum == t.lower) or (
                    direction == -1 and t.maximum == t.upper
                ):
                    continue
                solver.solve(system, t, direction, end, stats, limits.node_limit)
                if not t.step and t.upper - t.lower < t.required:
                    t.step = "solver"
                    stats["solver_failed"] += 1

    a = system.groups
    # Try smaller allocations first. Seats with withheld margins can often
    # compensate one another within a region without disturbing other seats.
    if "constituency" in a.levels and len(a.w) > 500:
        seats = defaultdict(list)
        column = a.levels.index("constituency")
        for t in system.pending():
            areas = np.unique(a.links[a.records[t.group], column])
            if len(areas) == 1:
                seats[areas[0]].append(t)
        for seat, targets in seats.items():
            if stats["solver_calls"] >= limits.solver_call_limit:
                return
            active = [t for t in targets if not t.step]
            if not active:
                continue
            search(active, _local_records(system, seat, limits.solver_record_limit))
    if len(a.w) <= limits.solver_record_limit and (pending := system.pending()):
        search(pending, np.arange(len(a.w)))


def _evaluate(groups, key, withheld, published, settings, width, limits, end):
    """Check one swap and year. A trial can ask for just one target."""
    start = time.monotonic()
    system = _System(groups, key, withheld, published, settings, width)
    stats = {
        "primary": len(system.pending()),
        "arithmetic_failed": 0,
        "allocations_passed": 0,
        "solver_passed": 0,
        "solver_failed": 0,
        "solver_calls": 0,
        "unresolved": 0,
    }
    prepared = _check_time(end, "setup")
    stats["setup_s"] = prepared - start
    for t in system.pending():
        _arithmetic(system, t)
        if t.step:
            stats["arithmetic_failed"] += 1
        _check_time(end, "arithmetic")
    arithmetic = _check_time(end, "arithmetic")
    stats["arithmetic_s"] = arithmetic - prepared
    # Vary the partition of margins. Two records that could not trade
    # within a joint income and wealth group may do so across groups.
    for axis in ("", "income", "wealth"):
        if not system.pending():
            break
        _cycles(system, end, stats, limits.allocation_step_limit, axis)
    for t in system.pending():
        if not t.step:
            _construct(system, t, end, stats, limits.allocation_step_limit)
    constructed = _check_time(end, "allocations")
    stats["allocations_s"] = constructed - arithmetic
    _solve(system, end, stats, limits)
    solved = _check_time(end, "solver")
    stats["solver_s"] = solved - constructed
    findings = []
    for targets in system.targets.values():
        for t in targets:
            if t.maximum - t.minimum >= t.required:
                continue
            if not t.step:
                t.step = "unresolved"
                stats["unresolved"] += 1
            findings.append(
                _Finding(
                    t.cell,
                    "complement" if t.complement else "category",
                    t.required,
                    t.lower,
                    t.upper,
                    (t.minimum, t.maximum),
                    t.step,
                    system.candidates(t),
                )
            )
    _check_time(end, "findings")
    return findings, stats


class CountRanges:
    """A release's fixed household inputs and the latest published margins.

    The index owns ordered copies of the weights, source IDs, memberships
    and outcomes. A different set of inputs needs its own instance.
    """

    def __init__(
        self,
        weights,
        memberships,
        source_household_id,
        outcomes,
        *,
        prior=(),
        protection_households=DEFAULT_PROTECTION_HOUSEHOLDS,
        time_budget_s=DEFAULT_TIME_BUDGET_S,
        limits=DEFAULT_LIMITS,
        settings=None,
    ):
        start = time.monotonic()
        if (
            not isinstance(protection_households, Integral)
            or isinstance(protection_households, bool)
            or protection_households < 1
        ):
            raise ValueError("protection_households must be an integer of at least one")
        if not isfinite(time_budget_s) or time_budget_s < 0:
            raise ValueError("time_budget_s must be finite and non-negative")
        self.seconds = time_budget_s
        self.width = protection_households
        self.limits = limits
        self.settings = DisclosureSettings() if settings is None else settings.revalidated()
        if self.settings.noise:
            raise ValueError("Expected unnoised shares")
        self.prior = tuple(prior)
        self.groups = _Groups(weights, memberships, source_household_id, outcomes)
        self._previous = {}
        self._setup = _check_time(start + self.seconds, "setup") - start

    def check(self, table, *, stats=None):
        """Check every primary share, reusing only identical allocation problems."""
        start = time.monotonic() - self._setup
        self._setup = 0
        end = start + self.seconds
        if stats is None:
            stats = {}
        withheld, self.published = _tables(table, self.prior)
        if withheld.keys() - self.groups.truth.keys():
            raise ValueError("Missing outcomes for a withheld share")
        # Divide calls in advance so a reused result cannot change the
        # work available to another swap or year.
        calls, extra = divmod(self.limits.solver_call_limit, max(len(withheld), 1))
        stats.update(
            primary=0,
            arithmetic_failed=0,
            allocations_passed=0,
            solver_passed=0,
            solver_failed=0,
            unresolved=0,
            solver_calls=0,
            reused=0,
            setup_s=_check_time(end, "setup") - start,
            arithmetic_s=0.0,
            allocations_s=0.0,
            solver_s=0.0,
        )
        current = {}
        findings = []
        self._trials = {}
        self.trial_calls = 0
        for i, key in enumerate(sorted(withheld)):
            limits = replace(self.limits, solver_call_limit=calls + (i < extra))
            rows = self.published[key]
            signature = (
                limits,
                self.groups.truth[key].tobytes(),
                tuple((c.location, c.family) for c in sorted(withheld[key])),
                tuple((c.location, c.family, lo, hi, raw) for c, lo, hi, raw in rows),
            )
            result = current.get(signature) or self._previous.get(signature)
            reused = result is not None
            if not reused:
                found, counts = _evaluate(
                    self.groups,
                    key,
                    withheld[key],
                    rows,
                    self.settings,
                    self.width,
                    limits,
                    end,
                )
                result = found, counts, {}
            current[signature] = result
            found, counts, trials = result
            self._trials[key] = limits, trials
            for name, value in counts.items():
                if not reused or (not name.endswith("_s") and name != "solver_calls"):
                    stats[name] += value
            if reused:
                stats["reused"] += counts["primary"]
            for f in found:
                if (f.cell.reform, f.cell.year) != key:
                    reform, year = key
                    f = replace(
                        f,
                        cell=replace(f.cell, reform=reform, year=year),
                        rows=tuple(replace(c, reform=reform, year=year) for c in f.rows),
                    )
                findings.append(f)
        self._previous = current
        stats["total_s"] = _check_time(end, "findings") - start
        return sorted(findings, key=lambda f: f.cell)

    def clears(self, finding, batch):
        """Retest only this share, including the effect on the derived remainder."""
        # This is a fresh one-share check. Earlier trials do not consume
        # its work or time allowance.
        end = time.monotonic() + self.seconds
        key = finding.cell.reform, finding.cell.year
        limits, trials = self._trials[key]
        # Swaps sharing a result can also share identical trials.
        trial = (
            finding.cell.location,
            finding.cell.family,
            frozenset((c.location, c.family) for c in batch),
        )
        if trial not in trials:
            removed = batch | {replace(c, family=SHARE_NO_CHANGE) for c in batch}
            rows = [row for row in self.published[key] if row[0] not in removed]
            found, counts = _evaluate(
                self.groups,
                key,
                {finding.cell},
                rows,
                self.settings,
                self.width,
                limits,
                end,
            )
            self.trial_calls += counts["solver_calls"]
            trials[trial] = not found
        _check_time(end, "candidate trials")
        return trials[trial]


def check_protection(
    weights,
    memberships,
    source_household_id,
    table,
    outcomes,
    *,
    prior=(),
    protection_households=DEFAULT_PROTECTION_HOUSEHOLDS,
    time_budget_s=DEFAULT_TIME_BUDGET_S,
    limits=DEFAULT_LIMITS,
    settings=None,
    stats=None,
) -> list[_Finding]:
    """Return private findings for withheld primary shares without a proven range.

    Pass aligned arrays of weights, group labels by level and source IDs.
    Outcomes maps (reform, year) to signs (+1 gaining, -1 losing, 0 unchanged).
    Table and each frame in prior use the public columns, with optional
    rounding_base per row (default 0.01). Supply the actual units where they
    differ. Earlier tables constrain the matching swap and year.

    Findings give outer bounds, attained counts and candidate published rows.
    Work limits leave open shares unresolved. A time overrun stops publication.
    Optional stats receives aggregate counts and timings.
    """
    ranges = CountRanges(
        weights,
        memberships,
        source_household_id,
        outcomes,
        prior=prior,
        protection_households=protection_households,
        time_budget_s=time_budget_s,
        limits=limits,
        settings=settings,
    )
    return ranges.check(table, stats=stats)
