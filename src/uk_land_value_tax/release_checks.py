"""Act on the shared layer's findings, keeping prior publications visible."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from functools import cache
from itertools import islice, product
from pathlib import Path

import numpy as np
import pandas as pd
from policyengine.disclosure import (
    DisclosureError,
    PriorPublic,
    Release,
    validate_public,
)
from policyengine.disclosure.schema import (
    ALREADY_PUBLIC,
    AVERAGE_CHANGE,
    FAMILIES,
    FAMILY_CHANGE,
    OUTCOME_FAMILY,
    RECOVERABLE_PARENT,
    RECOVERABLE_REMAINDER,
    SHARE_GAINING,
    SHARE_LOSING,
    SHARE_NO_CHANGE,
    SHARE_OUTCOMES,
    UNCHECKED_OVERLAP,
    WITHHELD,
)

from .linear_audit import Cell, exposures, is_known_other, known_packages
from .protection import (
    DEFAULT_LIMITS,
    DEFAULT_PROTECTION_HOUSEHOLDS,
    DEFAULT_TIME_BUDGET_S,
    CountRanges,
)
from .swap import SCENARIOS

MAX_ROUNDS = 32
DEFAULT_CANDIDATE_LIMIT = 8
DEFAULT_STALLED_ROUNDS = 4
_SHARE_ESTIMATE = ["level", "area_code", "reform", "year", "outcome", "value", "lo", "hi"]


def _reviewed_pairs():
    # These are the two margins of a UK ranking crossed with geography.
    # The layer checks contained and intersecting areas. The joint audit
    # also checks derivability from the margins and their total.
    axes = []
    pairs = []
    for axis in ("income", "wealth"):
        seat = f"constituency_by_{axis}"
        region = f"region_by_{axis}"
        tenth = f"national_by_{axis}"
        group = f"{tenth}_group"
        axes.append((seat, region, tenth, group) if axis == "income" else (region, tenth, group))
        pairs.extend(product(["constituency"], [region, group, tenth]))
        pairs.extend(product(["region"], [group, tenth]))
        pairs.append((region, tenth))
        if axis == "income":
            pairs.append((seat, tenth))
    pairs.extend(product(*axes))
    return {"|".join(sorted(pair)) for pair in pairs}


REVIEWED_PAIRS = _reviewed_pairs()


def _fixed_shares(frame):
    """A rounded share alone cannot establish unanimity. Its interval must agree."""
    shown = frame.loc[(frame.tier != WITHHELD) & frame.outcome.isin(SHARE_OUTCOMES)]
    return {
        Cell(row.level, row.area_code, row.reform, int(row.year), row.outcome): float(row.value)
        for row in shown.itertuples()
        if float(row.value) in (0, 1) and float(row.lo) == float(row.value) == float(row.hi)
    }


class _PriorTable(PriorPublic):
    # The shared layer keeps only keys. Both later checks also need values
    # and intervals, including shares outside the current selection.
    shares: list[dict]


def read_prior(path: Path | None) -> list[PriorPublic]:
    if path is None:
        return []
    if problems := validate_public(path):
        raise DisclosureError("Invalid prior publication: " + "; ".join(problems))
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    shown = frame.loc[frame.tier != WITHHELD]
    return [
        _PriorTable(
            **PriorPublic.from_frame(path.name, rows, noise=noise == "True").model_dump(),
            shares=rows.loc[rows.outcome.isin(SHARE_OUTCOMES)].to_dict("records"),
        )
        for noise, rows in shown.groupby("noise")
    ]


def _aliases(reforms, rates):
    """Multipliers of a common household value, shared by closure and the audit."""
    a, b = (SCENARIOS[key].id for key in ("A", "B"))
    council = {f"{key}.council_tax": 1.0 for key in (a, b)}
    land_a, land_b, difference = (f"{key}.land_value_tax" for key in (a, b, "difference"))
    groups = [council]
    if reforms.intersection((land_a, land_b, difference)):
        if not rates or not all(key in rates and np.isfinite(rates[key]) for key in (a, b)):
            raise DisclosureError("Joint audit requires both public land tax rates")
        first, second = rates[a], rates[b]
        scale = max(abs(first), abs(second))
        gap = abs(second - first)
        if gap <= 1e-9 * scale:
            second = first
        elif gap < 1e-2 * scale:
            raise DisclosureError(
                f"Land value tax rates too close for the joint audit: {a}={first} and {b}={second}"
            )
        groups.append({land_a: first, land_b: second, difference: second - first})
    return [
        {k: v for k, v in group.items() if k in reforms}
        for group in groups
        if reforms & group.keys()
    ]


def _revenue_identities(areas, cells):
    """National sums known to be zero, separately for each swap and year."""
    if "national" not in areas:
        return {}
    codes = areas["national"].area_codes
    if len(codes) != 1:
        raise DisclosureError("Revenue neutrality requires one national area")
    a, b = (SCENARIOS[key].id for key in ("A", "B"))
    # The land tax part already carries a minus sign. Other changes are
    # outside the revenue target. Subtraction gives the difference identity.
    parts = {
        a: (f"{a}.council_tax", f"{a}.land_value_tax"),
        b: (f"{b}.council_tax", f"{b}.stamp_duty", f"{b}.land_value_tax"),
    }
    reforms = defaultdict(set)
    for cell in cells:
        if cell.family == FAMILY_CHANGE:
            reforms[cell.year].add(cell.reform)
    return {
        Cell("national", codes[0], swap, year, "revenue_neutral"): terms
        for year, names in reforms.items()
        for swap, terms in parts.items()
        if names.issuperset(terms)
    }


def _initial_tiers(release):
    # Release has no public accessor for effective tiers before check().
    # Read these in one place, including manual exclusions and primaries.
    return {
        Cell(level, code, reform, year, family): tier
        for level, reform, year in release._estimates
        for family in FAMILIES
        for code, tier in release._family_tiers((level, reform, year), family).items()
    }


def _selection(frame):
    # Relative, total and average change all have the same numerator.
    selected = {}
    for row in frame.itertuples():
        family = OUTCOME_FAMILY.get(row.outcome, row.outcome)
        cell = Cell(row.level, row.area_code, row.reform, row.year, family)
        selected[cell] = selected.get(cell, True) and row.tier == WITHHELD
    return selected


def _secondary_candidates(target, witness):
    # Prefer a component here. Across areas, try the same reform first.
    # Hiding another seat's tax parts can leave both its package average
    # and the regional average available for the same subtraction.
    if not witness:
        raise DisclosureError("No public selector can be removed to protect a determined cell")

    def priority(cell):
        return (
            cell.location != target.location,
            cell.location != target.location and cell.reform != target.reform,
            "." not in cell.reform,
            -abs(witness[cell]),
            cell,
        )

    return sorted(witness, key=priority)


def _share_inputs(release, areas, shares):
    """Use the same source grouping, signs and rounding units as the layer."""
    # The public projection drops the rounding base. Read it privately,
    # along with the layer's source index and thresholded household changes.
    runs = set(zip(shares.reform, shares.year))
    outcomes = {}
    bases = []
    sources = None
    for (_, reform, year), estimate in release._estimates.items():
        key = reform, year
        if key not in runs:
            continue
        if sources is None:
            sources = estimate._source_index
        elif not np.array_equal(sources, estimate._source_index):
            raise DisclosureError("Count ranges require aligned survey households")
        signs = np.sign(estimate._contributions[FAMILY_CHANGE]).astype(np.int8)
        if key in outcomes and not np.array_equal(signs, outcomes[key]):
            raise DisclosureError("Count ranges require aligned household outcomes")
        outcomes[key] = signs
        table = estimate._table
        columns = [*_SHARE_ESTIMATE, "rounding_base"]
        bases.append(table.loc[table.outcome.isin(SHARE_OUTCOMES), columns])
    geography = next(iter(areas.values()))
    weights = geography.record_weights(geography.area_codes)
    memberships = {level: area.labels for level, area in areas.items()}
    return weights, memberships, sources, outcomes, pd.concat(bases, ignore_index=True)


def _with_rounding(shares, bases):
    # Earlier CSVs have no rounding column. Recover the layer's unit for
    # identical estimates only. Otherwise use the earlier table's precision.
    if "rounding_base" in shares:
        return shares
    numeric = shares.astype({"year": int, "value": float, "lo": float, "hi": float})
    return numeric.merge(bases, on=_SHARE_ESTIMATE, how="left", validate="one_to_one")


def _withhold(release, additions, reason):
    """Apply one check's choices, including linked rows."""
    for cell in sorted(additions):
        release.withhold(
            level=cell.level,
            area_code=cell.area,
            reform=cell.reform,
            year=cell.year,
            outcome=AVERAGE_CHANGE if cell.family == FAMILY_CHANGE else cell.family,
        )


def _count_choice(finding, choices, ranges, limit, stats):
    """Try distinct withdrawals in the order supplied by the range check."""
    first = None
    for batch in islice(choices, limit):
        if first is None:
            first = batch
        if ranges.clears(finding, batch):
            return batch
    if first is not None:
        stats["fallbacks"] += 1
        return first
    raise DisclosureError(
        f"No progress for {finding.cell} ({finding.side}, {finding.step}). "
        f"No eligible published row "
        f"after excluding prior rows and known identities: {finding.rows}"
    )


def resolve(
    release: Release,
    areas,
    packages,
    prior,
    *,
    rates=None,
    select=None,
    max_rounds=MAX_ROUNDS,
    candidate_limit=DEFAULT_CANDIDATE_LIMIT,
    stalled_rounds=DEFAULT_STALLED_ROUNDS,
    protection_households=DEFAULT_PROTECTION_HOUSEHOLDS,
    time_budget_s=DEFAULT_TIME_BUDGET_S,
    limits=DEFAULT_LIMITS,
    protection_counts=None,
):
    """Close primary suppressions and recheck each batch until the public rows are safe."""
    for name, limit in (("candidate_limit", candidate_limit), ("stalled_rounds", stalled_rounds)):
        if type(limit) is not int or limit < 1:
            raise ValueError(f"{name} must be a positive integer")
    tiers = _initial_tiers(release)
    aliases = _aliases({c.reform for c in tiers}, rates)
    identities = _revenue_identities(areas, tiers)
    fixed_packages = known_packages(identities, packages, areas)
    withheld = {c for c, tier in tiers.items() if tier == WITHHELD}
    runs = {(c.level, c.reform, c.year) for c in tiers}
    level_reforms = {(level, reform) for level, reform, _ in runs}
    known = set()
    prior_fixed = {}
    earlier = []
    for publication in prior:
        if isinstance(publication, _PriorTable) and publication.shares:
            shares = pd.DataFrame(publication.shares)
            earlier.append(shares)
            prior_fixed.update(_fixed_shares(shares))
        for level, area, reform, year, outcome in publication.cells:
            if (level, reform) not in level_reforms:
                raise DisclosureError("Prior publication has an unmatched level or reform")
            if (level, reform, year) in runs:
                if outcome in SHARE_OUTCOMES and not isinstance(publication, _PriorTable):
                    raise DisclosureError(
                        f"Prior share requires a value and interval: {level} {area} {reform} {year} {outcome}"
                    )
                known.add(Cell(level, area, reform, year, OUTCOME_FAMILY.get(outcome, outcome)))
    # Either manual share withholding also removes the derived remainder.
    locked = known | {
        replace(c, family=family)
        for c in known
        if c.family == SHARE_NO_CHANGE
        for family in (SHARE_GAINING, SHARE_LOSING)
    }

    @cache
    def breakdowns(level):
        groups = {}
        for code in areas[level].area_codes:
            groups.setdefault(code.partition("|")[0], []).append(code)
        return groups

    def breakdown(cell):
        if "_by_" not in cell.level:
            return {cell}
        codes = breakdowns(cell.level)[cell.area.partition("|")[0]]
        return {replace(cell, area=code) for code in codes}

    def closure(batch):
        result = set(batch)
        stack = list(result)
        while stack:
            cell = stack.pop()
            if cell.family != FAMILY_CHANGE:
                continue
            for group in aliases:
                if cell.reform in group:
                    for name in group:
                        other = replace(cell, reform=name)
                        if other in tiers and other not in result:
                            result.add(other)
                            stack.append(other)
        return result

    def apply(batch, reason):
        additions = closure(batch) - withheld
        if additions & locked:
            raise DisclosureError("Cannot withhold a cell in a prior publication")
        _withhold(release, additions, reason)
        withheld.update(additions)

    def choices(candidates, *, layer=False):
        seen = set()
        for cell in candidates:
            # The layer also checks containment of known zero averages.
            # Withhold those when requested, but they cannot change what
            # the joint audit or count-range check can determine.
            if not layer and (
                cell in identities
                or cell in fixed_packages
                or (cell.family == FAMILY_CHANGE and is_known_other(cell.reform))
            ):
                continue
            # The layer derives no change from the other two shares.
            options = (
                (SHARE_GAINING, SHARE_LOSING) if cell.family == SHARE_NO_CHANGE else (cell.family,)
            )
            for family in options:
                candidate = replace(cell, family=family)
                if candidate in withheld:
                    continue
                targets = frozenset(closure(breakdown(candidate)) - withheld)
                if not targets & locked and targets not in seen:
                    seen.add(targets)
                    yield targets

    @cache
    def children(inner, outer):
        # For containment only a child wholly inside the parent can add
        # back to that parent. Use the same record labels as the release.
        pairs = pd.DataFrame({"child": areas[inner].labels, "parent": areas[outer].labels})
        pairs = pairs.drop_duplicates()
        whole = pairs.loc[~pairs.child.duplicated(keep=False)]
        return whole.groupby("parent").child.apply(sorted).to_dict()

    def candidates(finding):
        parent = Cell(
            finding.group_level, finding.group, finding.reform, finding.year, finding.family
        )
        if finding.suggested:
            if finding.relation == "package":
                yield replace(parent, reform=finding.suggested)
            else:
                yield replace(parent, level=finding.level, area=finding.suggested)
        if finding.code == RECOVERABLE_REMAINDER:
            yield parent
        # A recoverable_parent is *already* withheld. Hiding it again
        # cannot prevent addition. Use the first available child instead.
        # This also handles a suggestion and parent both published before.
        if finding.relation == "package":
            for package, parts in packages:
                if package == parent.reform:
                    for part in parts:
                        yield replace(parent, reform=part)
        else:
            for area in children(finding.level, parent.level).get(parent.area, []):
                yield replace(parent, level=finding.level, area=area)

    initial = withheld.copy()
    for cell in withheld:
        if cell.level.startswith("constituency_by_"):
            initial.update(breakdown(cell))
    apply(initial, "layer")
    ranges = None
    repeats = {}
    for round_number in range(max_rounds + 1):
        pending = {"layer": set(), "joint": set(), "count": set()}
        reported = set()
        for finding in release.check():
            # Acknowledgement is by code in the shared API. Enforce the
            # reviewed names for every finding, even a non-blocking one.
            if finding.code == UNCHECKED_OVERLAP and finding.level not in REVIEWED_PAIRS:
                raise DisclosureError("Unreviewed overlap between release levels")
            if finding.code == ALREADY_PUBLIC:
                raise DisclosureError("A withheld cell is already public")
            if not finding.blocking:
                continue
            if finding.code not in (RECOVERABLE_PARENT, RECOVERABLE_REMAINDER):
                raise DisclosureError(f"Blocking disclosure finding: {finding.code}")
            parent = Cell(
                finding.group_level, finding.group, finding.reform, finding.year, finding.family
            )
            reported.add((parent, finding.level, finding.code))
            pending["layer"].update(next(choices(candidates(finding), layer=True), ()))
        if not reported:
            frame = select() if select else release.to_public().to_frame()
            selection = _selection(frame)
            hidden = {cell for cell, suppressed in selection.items() if suppressed}
            if hidden & known:
                raise DisclosureError("A withheld cell is already public")
            # Earlier files can contain rows outside this release's projection.
            cells = selection.keys() | known
            fixed = _fixed_shares(frame) | prior_fixed
            for target, witness in exposures(
                areas, cells, hidden, packages, aliases, identities, fixed
            ):
                # A different published side of a joint equation is a new
                # finding, even when it determines the same target.
                reported.add((target, tuple(sorted(witness)), "joint"))
                if witness:
                    pending["joint"].update(
                        next(choices(_secondary_candidates(target, witness)), ())
                    )
            shares = frame.loc[frame.outcome.isin(SHARE_OUTCOMES)]
            # Both checks use this projection. Apply their choices together
            # before asking the shared layer to check the next selection.
            if not shares.empty:
                if ranges is None:
                    weights, memberships, sources, outcomes, bases = _share_inputs(
                        release, areas, shares
                    )
                    ranges = CountRanges(
                        weights,
                        memberships,
                        sources,
                        outcomes,
                        prior=[_with_rounding(table, bases) for table in earlier],
                        settings=release.settings,
                        protection_households=protection_households,
                        time_budget_s=time_budget_s,
                        limits=limits,
                    )
                stats = {"fallbacks": 0}
                for finding in ranges.check(_with_rounding(shares, bases), stats=stats):
                    reported.add((finding.cell, finding.side, finding.step))
                    pending["count"].update(
                        _count_choice(
                            finding, choices(finding.rows), ranges, candidate_limit, stats
                        )
                    )
                if protection_counts is not None:
                    stats["trial_solver_calls"] = ranges.trial_calls
                    protection_counts.append(
                        {k: v for k, v in stats.items() if not k.endswith("_s")}
                    )

            if not reported:
                return frame
        # A layer finding postpones the other checks. It does not establish
        # that a previously reported count or joint finding has cleared.
        previous = repeats
        repeats = {key: previous.get(key, 0) + 1 for key in reported}
        if pending["layer"]:
            for key, n in previous.items():
                if key[2] not in (RECOVERABLE_PARENT, RECOVERABLE_REMAINDER):
                    repeats[key] = n
        stalled = [key for key, n in repeats.items() if n > stalled_rounds]
        if not any(pending.values()) or stalled:
            raise DisclosureError(
                f"No progress on disclosure findings (prior rows and known identities excluded): "
                f"{sorted(stalled or reported, key=str)}"
            )
        if round_number == max_rounds:
            raise DisclosureError(
                f"Disclosure check exceeded the round limit: {sorted(reported, key=str)}"
            )
        for reason, batch in pending.items():
            if batch:
                apply(batch, reason)
