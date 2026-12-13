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
2. **Differencing.** For each cell A and each table T whose cells sum into A
   (directly or through other parents), a reader can compute A minus its
   published T cells. That remainder covers A's withheld T cells and A's
   members that sit in no T cell. The pass makes every non-empty remainder
   rest on at least ``floor`` members and never equal one withheld cell. When a
   T cell is withheld, it withholds further T cells of A until the remainder
   passes: nearest first (for a seat checked against its nation, seats of its
   own region before others), then smallest first, ties broken by key. When no
   T cells are left to withhold, it withholds A. A withheld A whose T cells
   cover it entirely would come back by addition, so the smallest of those T
   cells is withheld too. The same checks run across tables: a withheld cell
   that equals a published cell, or a union of published cells of one table,
   or A minus published cells of one table, is protected the same way.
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

Limits
------

- The pass measures a remainder's support as the members of its withheld cells
  plus the parent's members that sit in no cell of the table. When clones of
  one survey household sit both inside and outside a table's cells, that count
  can fall short of the true one.
- The checks cover one subtraction or one addition at a time, within a table
  and across tables. They do not solve the full linear system that a reader
  could build from every published cell, and they do not compare remainders
  with other published cells for the partner rule.
- Rows withheld here still need any rounding or dominance checks that apply to
  the numbers themselves; this pass only decides which cells are published.
"""

from __future__ import annotations

import heapq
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
    """The cells of one table that sum into one cell."""

    parent: int
    children: tuple[int, ...]
    nonempty: tuple[int, ...]  # children with members, smallest first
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

        children: dict[tuple[int, str], list[int]] = {}
        for i in range(len(self.keys)):
            for a in self.ancestors[i]:
                children.setdefault((a, self.table[i]), []).append(i)
        self.groups: dict[tuple[int, str], _Group] = {}
        self.child_groups: list[list[tuple[int, str]]] = [[] for _ in self.keys]
        self.parent_groups: list[list[tuple[int, str]]] = [[] for _ in self.keys]
        for group_key in sorted(children):
            parent, _ = group_key
            members_of = children[group_key]
            covered: set[str] = set()
            for c in members_of:
                covered |= self.members[c]
            nonempty = tuple(
                sorted((c for c in members_of if self.size[c]), key=self.order.__getitem__)
            )
            between: set[int] = set()
            for c in members_of:
                between |= self.ancestors[c]
            between.discard(parent)
            self.groups[group_key] = _Group(
                parent=parent,
                children=tuple(members_of),
                nonempty=nonempty,
                loose=self.members[parent] - covered,
                between=frozenset(between),
            )
            self.parent_groups[parent].append(group_key)
            for c in members_of:
                self.child_groups[c].append(group_key)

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
            order = tuple(sorted(group.nonempty, key=lambda c: -len(cells.ancestors[c] & profile)))
        else:
            order = group.nonempty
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
    for group in cells.groups.values():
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
        for group_key in cells.child_groups[x]:
            group = cells.groups[group_key]
            base = group.loose | members_x
            for order in _candidate_orders(cells, group, members_x):
                picks, ok = _companions(cells, order, base, x, floor, need_one=not group.loose)
                for c in picks if ok else (group.parent,):
                    hold(c)

        # A withheld parent must not come back as the sum of its children.
        for group_key in cells.parent_groups[x]:
            group = cells.groups[group_key]
            if not group.loose and group.nonempty:
                hold(group.nonempty[0])

        touching: dict[str, list[int]] = {}
        for member in members_x:
            for c in cells.member_cells[member]:
                if c != x:
                    touching.setdefault(cells.table[c], []).append(c)
        touching = {t: sorted(set(cs)) for t, cs in touching.items()}

        # x must not equal a published cell, or a union of published cells of one table.
        for table in sorted(touching):
            cover = touching[table]
            for c in cover:
                if cells.members[c] == members_x:
                    hold(c)  # an identical cell would show x outright
            if all(cells.members[c] <= members_x for c in cover):
                union: set[str] = set()
                for c in cover:
                    union |= cells.members[c]
                if len(union) == len(members_x):
                    hold(min(cover, key=cells.order.__getitem__))

        # x must not equal A minus published cells of another table that sum into A.
        some_member = min(members_x)
        for a in cells.member_cells[some_member]:
            if a == x or not members_x <= cells.members[a]:
                continue
            for group_key in cells.parent_groups[a]:
                table = group_key[1]
                if table == cells.table[x] and a in cells.ancestors[x]:
                    continue  # x is a child here; handled above
                group = cells.groups[group_key]
                if not group.loose <= members_x:
                    continue
                inside = [c for c in touching.get(table, ()) if a in cells.ancestors[c]]
                if not all(cells.members[c] <= members_x for c in inside):
                    continue
                inside_set = set(inside)
                outside = next((c for c in group.nonempty if c not in inside_set), None)
                hold(group.parent if outside is None else outside)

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


def apply_to_rows(rows: Iterable[Mapping[str, Any]], result: DisclosureResult) -> list[dict[str, Any]]:
    """Turn internal rows into published rows.

    A row's cell is (row["table"], row["code"]). A withheld row keeps its code
    and name, every numeric field becomes null, and ``withheld_reason`` says
    why. ``distinct_survey_households`` and ``table`` are dropped. A row with a
    field outside the published schema, or one the pass never checked, raises
    rather than risk publishing it.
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
        if key not in result.checked:
            raise ValueError(f"row {key} was not checked by the disclosure pass")
        reason = result.withheld.get(key)
        out: dict[str, Any] = {"code": row["code"], "name": row["name"]}
        for field_name in NUMERIC_ROW_FIELDS:
            out[field_name] = None if reason else row.get(field_name)
        out["withheld"] = reason is not None
        out["withheld_reason"] = reason
        published.append(out)
    return published
