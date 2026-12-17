"""Act on the shared layer's findings, keeping prior publications visible."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cache
from itertools import product
from pathlib import Path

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
    FAMILY_CHANGE,
    OUTCOME_FAMILY,
    RECOVERABLE_PARENT,
    RECOVERABLE_REMAINDER,
    UNCHECKED_OVERLAP,
    WITHHELD,
)

from .swap import SCENARIOS

MAX_ROUNDS = 32


def _reviewed_pairs():
    # These are the two margins of a UK ranking crossed with geography.
    # The layer checks contained and intersecting areas. The synthetic rank
    # test also checks derivability from the margins and their total.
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


@dataclass(frozen=True, order=True)
class _Cell:
    level: str
    area: str
    reform: str
    year: int
    family: str

    def withhold(self, release):
        release.withhold(
            level=self.level,
            area_code=self.area,
            reform=self.reform,
            year=self.year,
            outcome=AVERAGE_CHANGE if self.family == FAMILY_CHANGE else self.family,
        )


def _change_links(runs, aliases):
    """Join overlapping change groups separately at each published level."""
    linked = {}
    transitions = set()

    def connect(level, names):
        members = {(level, name) for name in names} & runs
        # Both swaps share council tax and proportional land charges.
        # Linking a design to either part must retain those earlier links.
        group = members.union(*(linked.get(key, ()) for key in members))
        linked.update(dict.fromkeys(group, group))
        return group

    for level in {level for level, _ in runs}:
        connect(level, [f"{s.id}.council_tax" for s in SCENARIOS.values()])
        connect(
            level,
            [*(f"{s.id}.land_value_tax" for s in SCENARIOS.values()), "difference.land_value_tax"],
        )
        # The package checks cover sums. Rate factors and phase-in shares
        # also let readers solve for a hidden part using scaled changes.
        for scenario, designs in aliases.items():
            if any((level, name) in runs for name in designs):
                parts = ("council_tax", "stamp_duty", "land_value_tax", "other")
                names = [scenario, *(f"{scenario}.{part}" for part in parts), *designs]
                transitions.update(connect(level, names))
    return linked, transitions


def resolve(
    release: Release, areas, packages, prior, *, runs=None, aliases=None, max_rounds=MAX_ROUNDS
):
    """Apply deterministic batches of suggestions, then check again."""
    if runs is None:
        runs = {(level, reform) for level in areas for _, parts in packages for reform in parts}
        runs.update((level, reform) for level in areas for reform, _ in packages)
    known = set()
    for publication in prior:
        for level, area, reform, year, outcome in publication.cells:
            if (level, reform) not in runs:
                raise DisclosureError("Prior publication has an unmatched level or reform")
            if outcome in OUTCOME_FAMILY:
                known.add(_Cell(level, area, reform, year, OUTCOME_FAMILY[outcome]))

    linked_changes, transition_runs = _change_links(runs, aliases or {})

    @cache
    def breakdowns(level):
        groups = {}
        for code in areas[level].area_codes:
            groups.setdefault(code.partition("|")[0], []).append(code)
        return groups

    def linked(cell):
        key = (cell.level, cell.reform)
        names = linked_changes.get(key, [key]) if cell.family == FAMILY_CHANGE else [key]
        # Take down the grouped breakdown together where both margins
        # cross, or the change is also in a package. A single secondary
        # can otherwise be reconstructed from its siblings and total.
        # Seat shares have one grouping and no additive package.
        codes = [cell.area]
        if cell.level.startswith(("region_by_", "national_by_")) or (
            cell.level == "constituency_by_income" and cell.family == FAMILY_CHANGE
        ):
            codes = breakdowns(cell.level)[cell.area.partition("|")[0]]
        return {
            replace(cell, area=code, reform=name)
            for _, name in names
            for code in codes
        }

    @cache
    def children(inner, outer):
        # For containment only a child wholly inside the parent can add
        # back to that parent. Use the same record labels as the release.
        pairs = pd.DataFrame({"child": areas[inner].labels, "parent": areas[outer].labels})
        pairs = pairs.drop_duplicates()
        whole = pairs.loc[~pairs.child.duplicated(keep=False)]
        return whole.groupby("parent").child.apply(sorted).to_dict()

    def candidates(finding):
        parent = _Cell(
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

    withheld = set()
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
            if round_number == max_rounds:
                raise DisclosureError("Disclosure check exceeded the round limit")
            for cell in candidates(finding):
                targets = linked(cell)
                if cell not in withheld and not targets & known:
                    pending.update(targets - withheld)
                    break
            else:
                raise DisclosureError("Cannot resolve finding without withholding a prior cell")
        if not pending and transition_runs:
            # A primary or manual suppression can leave a scaled identity
            # exposed without raising any additive finding. Check the layer's
            # effective tiers, then recheck the release after any new holds.
            hidden = {
                _Cell(row.level, row.area_code, row.reform, row.year, FAMILY_CHANGE)
                for row in release.to_public().rows
                if row.outcome == AVERAGE_CHANGE
                and row.tier == WITHHELD
                and (row.level, row.reform) in transition_runs
            }
            pending = {
                replace(cell, reform=name)
                for cell in hidden - withheld
                for _, name in linked_changes[cell.level, cell.reform]
            } - hidden
            if pending & known:
                raise DisclosureError("Cannot link changes without withholding a prior cell")
            if pending and round_number == max_rounds:
                raise DisclosureError("Disclosure check exceeded the round limit")
        if not pending:
            return
        for cell in sorted(pending):
            cell.withhold(release)
        withheld.update(pending)
