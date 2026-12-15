"""Disclosure control across every published table.

Each published cell (a constituency, local authority, region, nation or income
decile row) rests on survey households. Before anything is published, one pass
runs over the cells of all tables together and decides which to withhold.

A cell is a plain dict, so this module and the code that builds cells never
import each other::

    {"table": "constituency", "key": "E14001234",
     "members": frozenset({"hh1", "hh2", ...}),   # source survey household ids
     "parents": [["region", "E12000007"], ["nation", "E92000001"]]}

``members`` holds the distinct source survey households behind the cell
(clones of one survey household count once). ``parents`` names the cells this
one sums into. Members and counts stay inside this module: the result holds
only table names, keys and reasons.

Rules (version 1)
-----------------

1. **Floor.** A cell with fewer than ``floor`` distinct members is withheld.
2. **Differencing.** For each total and table, check the declared children
   and all whole cells whose members lie inside the total. For example, an
   authority may contain whole seats even if the seats name only their
   region as a parent. Subtracting the published cells leaves the withheld
   children and any households outside the children. A nonempty remainder
   must reach the floor and must never reveal a single withheld child.
   Withhold extra children as needed, nearest first by declared ancestry
   (seats in the same region first), then smallest first, breaking ties by
   key. If no companion suffices, withhold the total. If a table's cells
   sum to a withheld total, withhold the smallest of those cells too.
3. **Partners.** When two cells, in the same table or different ones, differ by
   between 1 and ``partner_gap - 1`` members (counting members in either but
   not both), subtracting one from the other would show those few households.
   The smaller cell of the pair is withheld (ties broken by table, then key).

How the pass decides
--------------------

Every rule names which cell to withhold from facts about the cells alone, not
from what else happens to be withheld. The withheld set is then the smallest
set that contains every cell a rule names, given what is withheld: a fixed
point that does not depend on the order of cells or members. Two consequences:
the pass is deterministic and idempotent, and, when each survey household sits
in at most one cell of each table, adding a cell never releases a cell that was
withheld before. The cost is some extra withholding: a partner pair loses its
smaller cell even when the larger one is withheld for another reason, and a
remainder can gain a cell it already had enough without.

Scope and integration
---------------------

- With one record per household, the pass protects a nonempty withheld cell
  against a matching published cell, a sum of published cells of one table,
  or any published total minus whole published cells of one table inside it.
  It does not cover sums mixing tables, solving a system of equations, or
  partner comparisons involving remainders.
- With clones, household sets alone cannot establish which records overlap.
  For each child table, assign every record of a parent to a child or supply
  the unassigned records as a separate withheld child. Otherwise a household
  with one assigned and one unassigned record can appear fully covered. The
  pass can miss a nonempty remainder and allow subtraction to expose it.
- Run ``run_disclosure`` once on all tables. Include prior decisions in
  ``already_withheld`` so their companions are protected too. Use only
  constituency rows from ``apply_to_rows`` for ``constituency_results.v1``
  and put the receipt in ``provenance.disclosure``. Rounding and dominance
  checks on values are separate.
"""

from __future__ import annotations

import heapq
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

RULE_VERSION = "1"
REASONS = ("floor", "differencing", "partner")

# Fields of a published row, from schemas/constituency_results.v1.json.
PUBLISHED_ROW_FIELDS = (
    "code",
    "name",
    "households",
    "mean_net_change_gbp",
    "share_better_off",
    "share_worse_off",
    "mean_lvt_gbp",
    "mean_council_tax_gbp",
    "mean_land_value_gbp",
    "withheld",
    "withheld_reason",
)
NUMERIC_ROW_FIELDS = (
    "households",
    "mean_net_change_gbp",
    "share_better_off",
    "share_worse_off",
    "mean_lvt_gbp",
    "mean_council_tax_gbp",
    "mean_land_value_gbp",
)
# Fields of an internal row that never reach a published file.
INTERNAL_ROW_FIELDS = ("distinct_survey_households", "table")

CellKey = tuple[str, str]


@dataclass(frozen=True)
class DisclosureResult:
    """What the pass decided.

    ``withheld`` maps (table, key) to the reason: "floor", "differencing" or
    "partner". ``receipt`` records the rule version, parameters and counts of
    withheld cells by rule and table. ``checked`` lists every cell the pass
    saw, so a row the pass never checked cannot be published by mistake.
    """

    withheld: dict[CellKey, str]
    receipt: dict[str, Any]
    checked: frozenset[CellKey]

    def is_withheld(self, table: str, key: str) -> bool:
        return (table, key) in self.withheld


@dataclass(frozen=True)
class _Group:
    """The nonempty cells of one table inside a total."""

    parent: int
    children: tuple[int, ...]  # smallest first
    loose: frozenset[str]  # parent's members in none of the children
    between: frozenset[int]  # the children's other ancestors (regions between seats and a nation)


class _Cells:
    """Validated cells, indexed by position in (table, key) order."""

    def __init__(self, cells: Iterable[Mapping[str, Any]]):
        raw: dict[CellKey, tuple[frozenset[str], list[CellKey]]] = {}
        for position, cell in enumerate(cells):
            key, members, parents = _read_cell(cell, position)
            if key in raw:
                raise ValueError(f"cell {key} appears more than once")
            raw[key] = (members, parents)

        self.keys: list[CellKey] = sorted(raw)
        self.index: dict[CellKey, int] = {k: i for i, k in enumerate(self.keys)}
        self.table: list[str] = [k[0] for k in self.keys]
        self.members: list[frozenset[str]] = [raw[k][0] for k in self.keys]
        self.size: list[int] = [len(m) for m in self.members]
        # Sort order for "smallest first": size, then table, then key.
        self.order: list[tuple[int, str, str]] = [
            (self.size[i], *self.keys[i]) for i in range(len(self.keys))
        ]

        self.parents: list[tuple[int, ...]] = []
        for key in self.keys:
            resolved = []
            for parent in raw[key][1]:
                if parent not in self.index:
                    raise ValueError(f"cell {key} names parent {parent}, which is not a cell")
                if parent[0] == key[0]:
                    raise ValueError(
                        f"cell {key} names parent {parent} in its own table; "
                        "each table must hold one level"
                    )
                resolved.append(self.index[parent])
            self.parents.append(tuple(sorted(set(resolved))))

        for i, parents in enumerate(self.parents):
            for p in parents:
                if not self.members[i] <= self.members[p]:
                    raise ValueError(
                        f"cell {self.keys[i]} has members outside its parent {self.keys[p]}"
                    )

        self.ancestors: list[frozenset[int]] = self._ancestors()
        for i, ancestors in enumerate(self.ancestors):
            for a in ancestors:
                if self.table[a] == self.table[i]:
                    raise ValueError(
                        f"cell {self.keys[i]} sums into {self.keys[a]} in its own table; "
                        "each table must hold one level"
                    )

        self.member_cells: dict[str, list[int]] = {}
        for i, members in enumerate(self.members):
            for member in members:
                self.member_cells.setdefault(member, []).append(i)

        # Every possible total for a nonempty cell holds its first member.
        # This includes all validated ancestors and undeclared totals such
        # as an authority made of whole seats. Empty cells disclose nobody.
        self.containers: list[frozenset[int]] = []
        for i, members in enumerate(self.members):
            candidates = self.member_cells[min(members)] if members else ()
            self.containers.append(
                frozenset(p for p in candidates if p != i and members <= self.members[p])
            )

        children: dict[tuple[int, str], list[int]] = {}
        for i, containers in enumerate(self.containers):
            for a in containers:
                children.setdefault((a, self.table[i]), []).append(i)
        self.groups: list[_Group] = []
        self.child_groups: list[list[_Group]] = [[] for _ in self.keys]
        self.parent_groups: list[list[_Group]] = [[] for _ in self.keys]
        for (parent, _), contained in sorted(children.items()):
            self._add_group(parent, contained)
            # Clones can make an unrelated cell look like a child. Such a
            # cell cannot protect a sibling in the declared hierarchy.
            declared = [c for c in contained if parent in self.ancestors[c]]
            if declared and declared != contained:
                self._add_group(parent, declared)

    def _add_group(self, parent: int, children: list[int]) -> None:
        covered = set().union(*(self.members[c] for c in children))
        # Only declared ancestors affect proximity. Adding an implicit
        # container must never reorder existing companions.
        between = set().union(*(self.ancestors[c] for c in children))
        between.discard(parent)
        group = _Group(
            parent=parent,
            children=tuple(sorted(children, key=self.order.__getitem__)),
            loose=self.members[parent] - covered,
            between=frozenset(between),
        )
        self.groups.append(group)
        self.parent_groups[parent].append(group)
        for c in children:
            self.child_groups[c].append(group)

    def _ancestors(self) -> list[frozenset[int]]:
        result: list[Optional[frozenset[int]]] = [None] * len(self.keys)
        visiting: set[int] = set()

        def visit(i: int) -> frozenset[int]:
            done = result[i]
            if done is not None:
                return done
            if i in visiting:
                raise ValueError(f"parents of {self.keys[i]} form a cycle")
            visiting.add(i)
            found: set[int] = set()
            for p in self.parents[i]:
                found.add(p)
                found |= visit(p)
            visiting.discard(i)
            result[i] = frozenset(found)
            return result[i]

        return [visit(i) for i in range(len(self.keys))]


def _read_cell(cell: Mapping[str, Any], position: int) -> tuple[CellKey, frozenset[str], list[CellKey]]:
    if not isinstance(cell, Mapping):
        raise TypeError(f"cell {position} is not a mapping")
    for field_name in ("table", "key", "members"):
        if field_name not in cell:
            raise ValueError(f"cell {position} has no {field_name!r}")
    table, key, members = cell["table"], cell["key"], cell["members"]
    if not isinstance(table, str) or not isinstance(key, str):
        raise TypeError(f"cell {position}: table and key must be strings")
    if isinstance(members, (str, bytes)):
        raise TypeError(f"cell {(table, key)}: members must be a set of ids, not a string")
    members = frozenset(members)
    if not all(isinstance(m, str) for m in members):
        raise TypeError(f"cell {(table, key)}: member ids must be strings")
    parents = []
    for parent in cell.get("parents") or ():
        if isinstance(parent, (str, bytes)) or len(parent) != 2:
            raise ValueError(f"cell {(table, key)}: each parent must be [table, key]")
        parent_table, parent_key = parent
        if not isinstance(parent_table, str) or not isinstance(parent_key, str):
            raise TypeError(f"cell {(table, key)}: parent table and key must be strings")
        parents.append((parent_table, parent_key))
    return (table, key), members, parents


def _partner_losers(cells: _Cells, floor: int, partner_gap: int) -> set[int]:
    """The smaller cell of every pair that differs by 1 to partner_gap - 1 members.

    Only cells that pass the floor take part: a floor cell is never published.
    Two cells within ``reach`` members of each other share all but ``reach`` of
    the larger's members, so any ``reach + 1`` members of one cell include a
    member of the other. Candidates therefore come from the cells that hold
    one of a cell's ``reach + 1`` smallest member ids, not from every pair.
    """
    reach = partner_gap - 1
    if reach < 1:
        return set()
    eligible = [i for i in range(len(cells.keys)) if cells.size[i] >= floor]
    is_eligible = set(eligible)
    small = sorted((i for i in eligible if cells.size[i] <= reach), key=cells.order.__getitem__)

    losers: set[int] = set()
    seen: set[tuple[int, int]] = set()
    for a in eligible:
        size_a = cells.size[a]
        if size_a > reach:
            probe = heapq.nsmallest(reach + 1, cells.members[a])
        else:
            probe = list(cells.members[a])
        candidates: set[int] = set()
        for member in probe:
            candidates.update(cells.member_cells[member])
        if size_a <= reach:
            # Small cells can differ by few members while sharing none.
            candidates.update(b for b in small if cells.size[b] <= reach - size_a)
        for b in candidates:
            if b == a or b not in is_eligible or abs(cells.size[b] - size_a) > reach:
                continue
            pair = (a, b) if a < b else (b, a)
            if pair in seen:
                continue
            seen.add(pair)
            gap = len(cells.members[a] ^ cells.members[b])
            if 1 <= gap <= reach:
                losers.add(min(pair, key=cells.order.__getitem__))
    return losers


def _candidate_orders(cells: _Cells, group: _Group, protected: Iterable[str]) -> list[tuple[int, ...]]:
    """Orders in which to try the group's children when protecting these members.

    Each protected member gets its own order: children that sit, through
    their other parents, in more of the cells that hold the member come
    first; then the smallest, then by table and key. So a seat in a nation is
    protected by seats of its own region before seats of another. Members
    held by the same cells share one order. Because each order depends only
    on one member and the cells, the pass stays monotone.
    """
    orders: list[tuple[int, ...]] = []
    seen_profiles: set[frozenset[int]] = set()
    for member in protected:
        profile = frozenset(z for z in cells.member_cells[member] if z in group.between)
        if profile in seen_profiles:
            continue
        seen_profiles.add(profile)
        if profile:
            # Stable sort keeps "smallest first" among equally near children.
            order = tuple(sorted(group.children, key=lambda c: -len(cells.ancestors[c] & profile)))
        else:
            order = group.children
        if order not in orders:
            orders.append(order)
    return orders


def _companions(
    cells: _Cells,
    order: Sequence[int],
    base: frozenset[str],
    exclude: Optional[int],
    floor: int,
    need_one: bool,
) -> tuple[list[int], bool]:
    """Children to withhold, in ``order``, until the remainder passes.

    Returns the picks and whether the remainder passes with them. It passes
    when it covers at least ``floor`` members and, if ``need_one``, holds at
    least one more child, so it never equals one child.
    """
    covered = set(base)
    picks: list[int] = []

    def passes() -> bool:
        return len(covered) >= floor and (bool(picks) or not need_one)

    for c in order:
        if passes():
            break
        if c == exclude:
            continue
        picks.append(c)
        covered |= cells.members[c]
    return picks, passes()


def _closure(cells: _Cells, floor: int, start: Iterable[int]) -> set[int]:
    """The smallest withheld set that contains ``start`` and meets every rule."""
    withheld: set[int] = set()
    queue: deque[int] = deque()

    def hold(i: int) -> None:
        if i not in withheld:
            withheld.add(i)
            queue.append(i)

    for i in sorted(start):
        hold(i)

    # A remainder made only of members that sit in no child.
    for group in cells.groups:
        if 0 < len(group.loose) < floor:
            for order in _candidate_orders(cells, group, group.loose):
                picks, ok = _companions(cells, order, group.loose, None, floor, need_one=False)
                for c in picks if ok else (group.parent,):
                    hold(c)

    while queue:
        x = queue.popleft()
        members_x = cells.members[x]
        if not members_x:
            continue  # a cell with no members discloses nobody

        # Parent minus published siblings must not give x back.
        for group in cells.child_groups[x]:
            base = group.loose | members_x
            for order in _candidate_orders(cells, group, members_x):
                picks, ok = _companions(cells, order, base, x, floor, need_one=not group.loose)
                for c in picks if ok else (group.parent,):
                    hold(c)

        # These groups include every table whose cells could sum to x.
        for group in cells.parent_groups[x]:
            if not group.loose:
                hold(group.children[0])

        # Protect x against any total A minus cells from a single table.
        for a in sorted(cells.containers[x]):
            if cells.size[a] == cells.size[x]:
                hold(a)  # an identical cell would show x outright
                continue
            for group in cells.parent_groups[a]:
                if x in group.children or not group.loose <= members_x:
                    continue
                # Only cells disjoint from x can contribute to A minus x.
                # All are inside A, so matching the size proves coverage.
                outside = [c for c in group.children if members_x.isdisjoint(cells.members[c])]
                covered = set().union(*(cells.members[c] for c in outside))
                if len(covered) == cells.size[a] - cells.size[x]:
                    hold(outside[0])

    return withheld


def run_disclosure(
    cells: Sequence[Mapping[str, Any]],
    floor: int = 3,
    partner_gap: int = 3,
    *,
    already_withheld: Optional[Mapping[CellKey, str]] = None,
) -> DisclosureResult:
    """Decide which cells to withhold, across all tables at once.

    ``already_withheld`` seeds the pass with cells withheld before (for
    example by an earlier run); they keep their reasons. Running the pass again
    with its own ``withheld`` as the seed returns the same decision.
    """
    if isinstance(floor, bool) or not isinstance(floor, int) or floor < 1:
        raise ValueError("floor must be an integer of at least 1")
    if isinstance(partner_gap, bool) or not isinstance(partner_gap, int) or partner_gap < 1:
        raise ValueError("partner_gap must be an integer of at least 1")

    indexed = _Cells(cells)
    seeds: dict[int, str] = {}
    for key, reason in (already_withheld or {}).items():
        key = tuple(key)
        if key not in indexed.index:
            raise ValueError(f"already_withheld names {key}, which is not a cell")
        if reason not in REASONS:
            raise ValueError(f"already_withheld gives {key} the unknown reason {reason!r}")
        seeds[indexed.index[key]] = reason

    below_floor = {i for i in range(len(indexed.keys)) if indexed.size[i] < floor}
    partners = _partner_losers(indexed, floor, partner_gap)
    withheld = _closure(indexed, floor, set(seeds) | below_floor | partners)

    reasons: dict[CellKey, str] = {}
    for i in sorted(withheld):
        if i in seeds:
            reason = seeds[i]
        elif i in below_floor:
            reason = "floor"
        elif i in partners:
            reason = "partner"
        else:
            reason = "differencing"
        reasons[indexed.keys[i]] = reason

    tables = sorted(set(indexed.table))
    checked = {t: 0 for t in tables}
    for t in indexed.table:
        checked[t] += 1
    by_rule = {reason: {t: 0 for t in tables} for reason in REASONS}
    for (table, _), reason in reasons.items():
        by_rule[reason][table] += 1
    receipt = {
        "rule_version": RULE_VERSION,
        "parameters": {"floor": floor, "partner_gap": partner_gap},
        "cells_checked": checked,
        "withheld": by_rule,
        "withheld_total": len(reasons),
        "already_withheld": len(seeds),
    }
    return DisclosureResult(withheld=reasons, receipt=receipt, checked=frozenset(indexed.keys))


def apply_to_rows(
    rows: Iterable[Mapping[str, Any]], result: DisclosureResult, *, table: str = "constituency"
) -> list[dict[str, Any]]:
    """Apply the joint disclosure decision to one table's internal rows.

    The default table is the only one for ``constituency_results.v1``.
    Select another table explicitly for a separate output. A withheld row
    keeps its code, name and reason, with all numeric fields set to null.
    Drop ``distinct_survey_households`` and ``table`` from every row.
    Reject unchecked rows, unexpected fields and prior withholdings that
    the joint pass did not protect.
    """
    allowed = set(PUBLISHED_ROW_FIELDS) | set(INTERNAL_ROW_FIELDS)
    published = []
    for position, row in enumerate(rows):
        extra = sorted(set(row) - allowed)
        if extra:
            raise ValueError(f"row {position} has fields outside the published schema: {extra}")
        for required in ("table", "code", "name"):
            if required not in row:
                raise ValueError(f"row {position} has no {required!r}")
        key = (row["table"], row["code"])
        if row["table"] != table:
            raise ValueError(f"row {key} does not belong to table {table!r}")
        if key not in result.checked:
            raise ValueError(f"row {key} was not checked by the disclosure pass")
        if table == "constituency" and not re.fullmatch(r"(E14|W07|S14|N05)[0-9]{6}", row["code"]):
            raise ValueError(f"row {key} has an invalid constituency code")
        reason = result.withheld.get(key)
        if row.get("withheld") and reason is None:
            raise ValueError(f"row {key} was already withheld. Include it in already_withheld and rerun the pass")
        out: dict[str, Any] = {"code": row["code"], "name": row["name"]}
        for field_name in NUMERIC_ROW_FIELDS:
            out[field_name] = None if reason else row.get(field_name)
        out["withheld"] = reason is not None
        out["withheld_reason"] = reason
        published.append(out)
    return published
