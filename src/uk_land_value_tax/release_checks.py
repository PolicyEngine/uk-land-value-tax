"""Act on the shared layer's findings, keeping prior publications visible."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from functools import cache
from itertools import product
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

from .linear_audit import Cell, exposures
from .swap import SCENARIOS

MAX_ROUNDS = 32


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


def read_prior(path: Path | None) -> list[PriorPublic]:
    if path is None:
        return []
    if problems := validate_public(path):
        raise DisclosureError("Invalid prior publication: " + "; ".join(problems))
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    shown = frame.loc[frame.tier != WITHHELD]
    return [
        PriorPublic.from_frame(path.name, rows, noise=noise == "True")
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
        groups.append(
            {
                land_a: rates[a],
                land_b: rates[b],
                difference: rates[b] - rates[a],
            }
        )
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
    # Prefer a component at this location over an area total. Rank the
    # remaining choices by contribution to this reconstruction, then key.
    if not witness:
        raise DisclosureError("No public selector can be removed to protect a determined cell")

    def priority(cell):
        return (
            # The household reconciliation constrains the residual. Prefer
            # another part or a total over hiding a near-zero residual.
            cell.reform.endswith(".other"),
            cell.location != target.location,
            "." not in cell.reform,
            -abs(witness[cell]),
            cell,
        )

    return sorted(witness, key=priority)


def _revealing_shares(frame, areas, hidden):
    """A public share fixed at zero or one fixes it in every contained area.

    This implication uses the bounds on shares in addition to the linear
    identities. Require the interval to collapse at the endpoint so that a
    rounded point estimate alone does not assert unanimity.
    """
    fixed = defaultdict(dict)
    endpoints = frame[
        frame.outcome.isin(SHARE_OUTCOMES)
        & frame.value.isin([0, 1])
        & (frame.lo == frame.value)
        & (frame.hi == frame.value)
    ]
    for row in endpoints.itertuples():
        cell = Cell(row.level, row.area_code, row.reform, row.year, row.outcome)
        # A unanimous category also fixes both other categories at zero.
        for family in SHARE_OUTCOMES if row.value == 1 else (row.outcome,):
            fixed[row.year, row.reform, family, row.level][row.area_code] = cell

    @cache
    def labels(level):
        return areas[level].labels

    revealing = set()
    for target in hidden:
        if target.family == FAMILY_CHANGE:
            continue
        records, _ = areas[target.level].area_records(target.area)
        for level in areas:
            candidates = fixed.get((target.year, target.reform, target.family, level))
            if candidates:
                codes = labels(level)[records]
                if codes[0] in candidates and (codes == codes[0]).all():
                    revealing.add(candidates[codes[0]])
    return sorted(revealing)


def resolve(
    release: Release, areas, packages, prior, *, rates=None, select=None, max_rounds=MAX_ROUNDS
):
    """Close primary suppressions and recheck each batch until the public rows are safe."""
    tiers = _initial_tiers(release)
    aliases = _aliases({c.reform for c in tiers}, rates)
    identities = _revenue_identities(areas, tiers)
    # Nationally, the tax parts sum to zero, so the package and its other
    # part determine each other. Withholding any tax part cannot change that.
    national_pairs = {}
    for row, terms in identities.items():
        whole = replace(row, family=FAMILY_CHANGE)
        other = replace(whole, reform=f"{whole.reform}.other")
        if any(
            name == whole.reform and set(parts) == {*terms, other.reform}
            for name, parts in packages
        ):
            national_pairs[whole] = other
            national_pairs[other] = whole
    withheld = {c for c, tier in tiers.items() if tier == WITHHELD}
    runs = {(c.level, c.reform, c.year) for c in tiers}
    level_reforms = {(level, reform) for level, reform, _ in runs}
    known = set()
    for publication in prior:
        for level, area, reform, year, outcome in publication.cells:
            if (level, reform) not in level_reforms:
                raise DisclosureError("Prior publication has an unmatched level or reform")
            if (level, reform, year) in runs:
                known.add(Cell(level, area, reform, year, OUTCOME_FAMILY.get(outcome, outcome)))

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
            if cell in national_pairs:
                result.add(national_pairs[cell])
            for group in aliases:
                if cell.reform in group:
                    for name in group:
                        other = replace(cell, reform=name)
                        if other in tiers and other not in result:
                            result.add(other)
                            stack.append(other)
        return result

    def apply(batch):
        additions = closure(batch) - withheld
        if additions & known:
            raise DisclosureError("Cannot withhold a cell in a prior publication")
        for cell in sorted(additions):
            release.withhold(
                level=cell.level,
                area_code=cell.area,
                reform=cell.reform,
                year=cell.year,
                outcome=AVERAGE_CHANGE if cell.family == FAMILY_CHANGE else cell.family,
            )
        withheld.update(additions)

    def choose(candidates):
        for cell in candidates:
            if cell in identities:
                continue
            # The layer derives no change from the other two shares.
            options = (
                (SHARE_GAINING, SHARE_LOSING) if cell.family == SHARE_NO_CHANGE else (cell.family,)
            )
            for family in options:
                candidate = replace(cell, family=family)
                if candidate in withheld:
                    continue
                targets = closure(breakdown(candidate))
                if not targets & known:
                    return targets
        raise DisclosureError("Cannot withhold a prior cell or a known identity")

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
    apply(initial)
    for round_number in range(max_rounds + 1):
        pending = set()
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
            pending.update(choose(candidates(finding)))
        if not pending:
            frame = select() if select else release.to_public().to_frame()
            selection = _selection(frame)
            hidden = {cell for cell, suppressed in selection.items() if suppressed}
            if hidden & known:
                raise DisclosureError("A withheld cell is already public")
            for parent in _revealing_shares(frame, areas, hidden):
                pending.update(choose([parent]))
            # Earlier files can contain rows outside this release's projection.
            cells = selection.keys() | known
            for target, witness in exposures(areas, cells, hidden, packages, aliases, identities):
                pending.update(choose(_secondary_candidates(target, witness)))
            if not pending:
                return frame
        if round_number == max_rounds:
            raise DisclosureError("Disclosure check exceeded the round limit")
        apply(pending)
