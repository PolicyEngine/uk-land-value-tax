"""Synthetic cell systems for the disclosure tests, and a naive checker.

Everything here is made up: household ids, areas and values are illustrative
and come from no survey.
"""

from __future__ import annotations

import random
from itertools import combinations

from hypothesis import strategies as st

UK_KEY = "K02000001"
NATION_PREFIXES = ("E", "W", "S", "N")


def _key(table: str, index: int) -> str:
    return {
        "uk": UK_KEY,
        "nation": f"N{index}",
        "region": f"R{index}",
        "local_authority": f"L{index}",
        "income_decile": f"D{index}",
        "combined_authority": f"CA{index}",
    }[table]


def seat_code(nation: int, index: int) -> str:
    prefix = {0: "E14", 1: "W07", 2: "S14", 3: "N05"}[nation % 4]
    return f"{prefix}{index:06d}"


def cells_from_records(
    records, n_nations, region_nation, seat_region, la_region, n_deciles, seat_combined=None, combined_region=()
):
    """Build cells from records of (household, nation, region, seat, la, decile).

    A household with several records is a survey household with clones; it
    counts once in each cell that holds any of its records. ``seat_combined``
    maps a seat to the combined authority (a union of whole seats) it sits in.
    """
    seat_combined = seat_combined or {}
    members: dict[tuple[str, str], set[str]] = {}

    def add(table, key, household):
        members.setdefault((table, key), set()).add(household)

    for household, nation, region, seat, la, decile in records:
        hh = f"h{household:03d}"
        add("uk", UK_KEY, hh)
        add("nation", _key("nation", nation), hh)
        if region is not None:
            add("region", _key("region", region), hh)
        if seat is not None:
            add("constituency", seat_code(region_nation[seat_region[seat]], seat), hh)
            if seat_combined.get(seat) is not None:
                add("combined_authority", _key("combined_authority", seat_combined[seat]), hh)
        if la is not None:
            add("local_authority", _key("local_authority", la), hh)
        if decile is not None:
            add("income_decile", _key("income_decile", decile), hh)

    cells = [{"table": "uk", "key": UK_KEY, "parents": []}]
    for n in range(n_nations):
        cells.append({"table": "nation", "key": _key("nation", n), "parents": [["uk", UK_KEY]]})
    for r, n in enumerate(region_nation):
        cells.append(
            {"table": "region", "key": _key("region", r), "parents": [["nation", _key("nation", n)]]}
        )
    for s, r in enumerate(seat_region):
        n = region_nation[r]
        cells.append(
            {
                "table": "constituency",
                "key": seat_code(n, s),
                "parents": [["region", _key("region", r)], ["nation", _key("nation", n)]],
            }
        )
    for a, r in enumerate(la_region):
        cells.append(
            {
                "table": "local_authority",
                "key": _key("local_authority", a),
                "parents": [["region", _key("region", r)]],
            }
        )
    for k, r in enumerate(combined_region):
        cells.append(
            {
                "table": "combined_authority",
                "key": _key("combined_authority", k),
                "parents": [["region", _key("region", r)]],
            }
        )
    for d in range(n_deciles):
        cells.append(
            {"table": "income_decile", "key": _key("income_decile", d), "parents": [["uk", UK_KEY]]}
        )
    for cell in cells:
        cell["members"] = frozenset(members.get((cell["table"], cell["key"]), ()))
    return cells


@st.composite
def synthetic_cell_systems(draw, clones: bool = False, max_households: int = 24):
    """A random synthetic cell system: UK, nations, regions, seats, authorities, deciles.

    With ``clones`` false each household has one record, so it sits in at most
    one cell of each table. With ``clones`` true a household can have up to
    three records in different places, as clones in a local-area dataset do.
    """
    n_nations = draw(st.integers(1, 2))
    region_nation = []
    for n in range(n_nations):
        region_nation += [n] * draw(st.integers(1, 2))
    seat_region, la_region = [], []
    for r in range(len(region_nation)):
        seat_region += [r] * draw(st.integers(1, 3))
        la_region += [r] * draw(st.integers(0, 2))
    n_deciles = draw(st.integers(0, 3))
    # Combined authorities: unions of whole seats within a region, disjoint.
    seat_combined, combined_region = {}, []
    for r in range(len(region_nation)):
        first = len(combined_region)
        n_combined = draw(st.integers(0, 2))
        combined_region += [r] * n_combined
        for s in (s for s, sr in enumerate(seat_region) if sr == r):
            pick = draw(st.integers(-1, n_combined - 1)) if n_combined else -1
            seat_combined[s] = None if pick < 0 else first + pick

    regions_of = {n: [r for r, rn in enumerate(region_nation) if rn == n] for n in range(n_nations)}
    seats_of = {r: [s for s, sr in enumerate(seat_region) if sr == r] for r in range(len(region_nation))}
    las_of = {r: [a for a, ar in enumerate(la_region) if ar == r] for r in range(len(region_nation))}

    records = []
    for household in range(draw(st.integers(0, max_households))):
        copies = draw(st.integers(1, 3)) if clones else 1
        for _ in range(copies):
            nation = draw(st.integers(0, n_nations - 1))
            region = seat = la = None
            if draw(st.integers(0, 9)):  # one record in ten has no region
                region = draw(st.sampled_from(regions_of[nation]))
                if draw(st.integers(0, 9)):
                    seat = draw(st.sampled_from(seats_of[region]))
                if las_of[region] and draw(st.integers(0, 9)):
                    la = draw(st.sampled_from(las_of[region]))
            decile = draw(st.integers(0, n_deciles - 1)) if n_deciles else None
            records.append((household, nation, region, seat, la, decile))
    return cells_from_records(
        records, n_nations, region_nation, seat_region, la_region, n_deciles, seat_combined, combined_region
    )


@st.composite
def synthetic_systems_with_seeds(draw, clones: bool = False):
    """A synthetic cell system and a random set of cells already withheld.

    Seeds stand in for cells withheld for reasons the random system would
    rarely produce, so every rule gets exercised on cells above the floor.
    """
    cells = draw(synthetic_cell_systems(clones=clones, max_households=32))
    # Cells with a few members: withholding them puts the most rules to work.
    keys = sorted((c["table"], c["key"]) for c in cells if len(c["members"]) >= 2)
    seeds = draw(st.sets(st.sampled_from(keys), max_size=4)) if keys else set()
    return cells, {k: "partner" for k in sorted(seeds)}


def synthetic_uk_cells(seed: int = 20261213):
    """An illustrative made-up UK: 650 seats, 360 authorities, 12 regions, 4 nations, 10 deciles.

    Seat sizes, household ids and assignments are random. A few seats are
    tiny, one authority equals a seat, one differs from a seat by one
    household, and two households have no region, so every rule has work.
    """
    rng = random.Random(seed)
    # Seats per region: nine English regions, then Wales, Scotland, Northern Ireland.
    seats_per_region = [27, 73, 54, 47, 57, 61, 75, 91, 58, 32, 57, 18]
    region_nation = [0] * 9 + [1, 2, 3]
    total_las = 360
    shares = [s * total_las / 650 for s in seats_per_region]
    las_per_region = [max(1, int(x)) for x in shares]
    for r in sorted(range(12), key=lambda r: shares[r] - int(shares[r]), reverse=True):
        if sum(las_per_region) >= total_las:
            break
        las_per_region[r] += 1

    seat_region = [r for r, n in enumerate(seats_per_region) for _ in range(n)]
    la_region = [r for r, n in enumerate(las_per_region) for _ in range(n)]
    tiny = set(rng.sample(range(len(seat_region)), 6))

    records = []
    household = 0
    for r in range(12):
        seats = [s for s, sr in enumerate(seat_region) if sr == r]
        las = [a for a, ar in enumerate(la_region) if ar == r]
        region_households = []
        for s in seats:
            size = rng.randint(1, 2) if s in tiny else rng.randint(15, 60)
            for _ in range(size):
                region_households.append((household, s))
                household += 1
        if r == 10:
            # Scotland: the first authority equals the first seat; the second
            # holds the second seat less one household.
            first, second = seats[0], seats[1]
            la_of = {}
            for hh, s in region_households:
                if s == first:
                    la_of[hh] = las[0]
            second_households = [hh for hh, s in region_households if s == second]
            for hh in second_households[:-1]:
                la_of[hh] = las[1]
            rest = [hh for hh, s in region_households if hh not in la_of]
        else:
            la_of = {}
            rest = [hh for hh, _ in region_households]
        free_las = [a for a in las if a not in la_of.values()]
        for position, hh in enumerate(rest):
            la_of[hh] = free_las[position * len(free_las) // len(rest)]
        for hh, s in region_households:
            records.append((hh, region_nation[r], r, s, la_of[hh], rng.randrange(10)))
    for _ in range(2):  # households with no region
        records.append((household, 0, None, None, None, rng.randrange(10)))
        household += 1
    return cells_from_records(records, 4, region_nation, seat_region, la_region, 10)


# Naive checks, written independently of the module under test.


def _ancestors(cells):
    parents = {(c["table"], c["key"]): [tuple(p) for p in c["parents"]] for c in cells}
    found = {}

    def visit(key):
        if key not in found:
            out = set()
            for p in parents[key]:
                out.add(p)
                out |= visit(p)
            found[key] = out
        return found[key]

    return {key: visit(key) for key in parents}


def violations(cells, withheld, floor, partner_gap, one_record_per_household):
    """Check the floor, partners and remainders by enumerating cell pairs.

    With one record per household, also try to reconstruct each hidden cell
    directly from published sets, without using the hierarchy.
    """
    members = {(c["table"], c["key"]): c["members"] for c in cells}
    published = [k for k in members if k not in withheld]
    problems = []

    for k in published:
        if len(members[k]) < floor:
            problems.append(("floor", k))

    for a, b in combinations(sorted(published), 2):
        # The size difference is a lower bound on the symmetric difference.
        if abs(len(members[a]) - len(members[b])) >= partner_gap:
            continue
        if 1 <= len(members[a] ^ members[b]) <= partner_gap - 1:
            problems.append(("partner", a, b))

    ancestors = _ancestors(cells)
    withheld_sets = {members[k] for k in withheld if members[k]}
    by_table = {}
    for key in members:
        if members[key]:
            by_table.setdefault(key[0], []).append(key)
    for parent in members:
        for table, keys in by_table.items():
            declared = [k for k in keys if parent in ancestors[k]]
            contained = [k for k in keys if k != parent and members[k] <= members[parent]]
            # With clones, an unrelated seat can have the same households
            # as part of this region. Check the actual hierarchy separately.
            groups = [declared, contained] if declared != contained else [declared]
            for children in groups:
                if not children:
                    continue
                covered = set().union(*(members[c] for c in children))
                loose = members[parent] - covered
                hidden = [c for c in children if c in withheld]
                if parent in withheld:
                    if not loose and not hidden:
                        problems.append(("sum of children", parent, table))
                    continue
                remainder = loose.union(*(members[c] for c in hidden))
                if 0 < len(remainder) < floor:
                    problems.append(("thin remainder", parent, table))
                if not loose and len(hidden) == 1:
                    problems.append(("one sibling", parent, table, hidden[0]))
                if one_record_per_household and frozenset(remainder) in withheld_sets:
                    problems.append(("remainder equals a withheld cell", parent, table))

    if one_record_per_household:
        public_sets = {
            table: [members[k] for k in keys if k not in withheld] for table, keys in by_table.items()
        }

        def covers(parts, target):
            return set().union(*(part for part in parts if part <= target)) == target

        for x in withheld:
            if not members[x]:
                continue
            for table, parts in public_sets.items():
                if covers(parts, members[x]):
                    problems.append(("sum of published cells", x, table))
            # A reader can choose just the published cells that cover the
            # complement of x, even when more cells fit inside the total.
            for holder in published:
                if not members[x] < members[holder]:
                    continue
                rest = members[holder] - members[x]
                for table, parts in public_sets.items():
                    if covers(parts, rest):
                        problems.append(("subtraction from a holding cell", x, holder, table))
    return problems


def naive_partner_pairs(cells, floor, partner_gap):
    keys = sorted((c["table"], c["key"]) for c in cells if len(c["members"]) >= floor)
    members = {(c["table"], c["key"]): c["members"] for c in cells}
    return {
        (a, b)
        for a, b in combinations(keys, 2)
        if 1 <= len(members[a] ^ members[b]) <= partner_gap - 1
    }
