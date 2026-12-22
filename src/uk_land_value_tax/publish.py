"""Write the published table: both swaps, through policyengine's disclosure layer.

The table stays small so that one rule protects it. The shared layer withholds
any figure resting on fewer than ten survey households, on either side of a
share, or mostly on one household. It then checks which withheld figures a
reader could work out by adding or subtracting published ones.

* Constituencies get the overall result only, with no breakdown.
* Regions and Great Britain also get income and wealth groups.
* Great Britain also gets income and wealth tenths, tenure and age.

Groups within regions add up both by region and by group, so a reader could
combine totals that the layer checks one at a time. For those tables the code
treats every published figure as an equation, and withholds more until none of
the withheld ones can be solved for.

Each swap is revenue neutral, so everyone knows that Great Britain's average
change is zero. The checks count that figure as known. Otherwise the layer
would withhold it, since gains and losses cancel out, and then withhold region
and constituency averages to protect it. So averages and shares are checked
separately, and only the check on shares holds Great Britain's row.

A reader can also subtract one swap's average from the other's, which leaves
mostly the stamp duty of a few buyers. That difference must pass the same rules.
Where it fails, the second swap's average is withheld.

The parts of each change (council tax, stamp duty, land value tax) aren't
published. They add up to the change, which would let readers solve for a
withheld one.

``transitions.csv`` is optional and holds the first year of a deferral design.
A reader can subtract the static table from it, which leaves the average amount
deferred. So a deferral figure appears only where ``results.csv`` shows the
static one, and only if the amount deferred passes the same rules. The static
table is settled first and never changes.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
from policyengine.disclosure import (
    AreaWeights,
    DisclosureError,
    DisclosureSettings,
    Release,
    estimate_change,
    validate_public,
)
from policyengine.disclosure.schema import (
    AVERAGE_CHANGE,
    CHANGE_OUTCOMES,
    FAMILIES,
    FAMILY_CHANGE,
    FAMILY_LOSING,
    RECOVERABLE_PARENT,
    RECOVERABLE_REMAINDER,
    RELATIVE_CHANGE,
    TOTAL_CHANGE,
    UNCHECKED_OVERLAP,
    WITHHELD,
)
from policyengine.disclosure.support import cell_tier, family_supports

from .constituency import (
    CHANGE_THRESHOLD_GBP,
    GREAT_BRITAIN_CODE,
    NATION_CODES,
    NATIONAL_NAMES,
    REGION_NAMES,
    nation_of,
    validate_table_arrays,
)
from .release import ReleaseManifest, sha256_of
from .simulate import SimulationResult
from .transition import DeferralFile

SCHEMA_VERSION = "3"
AXES = ("income", "wealth")
GROUPS = ("lower", "middle", "upper")
AGE_BANDS = ("under_35", "35_to_49", "50_to_64", "65_to_74", "75_and_over")
AGE_STARTS = (35, 50, 65, 75)
# Counts to compare on the first real run (issue 20).
FLOORS_COMPARED = (10, 3)


def income_or_wealth_groups(tenths) -> np.ndarray:
    """Tenths 1 to 3, 4 to 7 and 8 to 10."""
    return np.array(GROUPS)[np.searchsorted([3, 7], tenths)]


def table_levels(arrays: Mapping[str, np.ndarray]):
    """Each household's area code at every level, and which levels tile which."""
    count = len(arrays["weight"])

    def split(areas, groups):
        return np.array([f"{area}|{group}" for area, group in zip(areas, groups)])

    national = np.full(count, GREAT_BRITAIN_CODE)
    labels = {
        "constituency": arrays["constituency"],
        "region": arrays["region"],
        "national": national,
        "national_by_tenure": split(national, arrays["tenure"]),
        "national_by_age": split(
            national,
            np.array(AGE_BANDS)[np.searchsorted(AGE_STARTS, arrays["head_age"], side="right")],
        ),
    }
    nestings = [
        ("constituency", "region"),
        ("region", "national"),
        ("national_by_tenure", "national"),
        ("national_by_age", "national"),
    ]
    for axis in AXES:
        tenths = arrays[f"{axis}_tenth"]
        groups = income_or_wealth_groups(tenths)
        region, tenth = f"region_by_{axis}", f"national_by_{axis}"
        group = f"{tenth}_group"
        labels[region] = split(arrays["region"], groups)
        labels[tenth] = split(national, tenths)
        labels[group] = split(national, groups)
        nestings += [(region, "region"), (region, group), (tenth, group), (group, "national")]
    return labels, nestings


def _checked_arrays(results: Sequence[SimulationResult]) -> dict[str, np.ndarray]:
    """The household arrays every scenario shares."""
    if not results:
        raise ValueError("nothing to publish")
    names = [result.swap.scenario.id for result in results]
    if len(set(names)) != len(names):
        raise ValueError("each scenario can be published once")
    first = results[0]
    common = {**first.arrays, **validate_table_arrays(first.arrays)}
    shared = (
        "source_household_id", "weight", "constituency", "region", "baseline_net_income",
        "income_tenth", "wealth_tenth", "tenure", "head_age",
    )
    for result in results[1:]:
        validate_table_arrays(result.arrays)
        for name in shared:
            if not np.array_equal(first.arrays[name], result.arrays[name]):
                raise ValueError(f"the scenarios differ in '{name}'")
        for setting in ("land_variable", "northern_ireland", "home_land_factor"):
            if getattr(first, setting) != getattr(result, setting):
                raise ValueError(f"the scenarios differ in '{setting}'")
    for result in results:
        if not result.swap.scenario_block(0)["revenue_neutral"]:
            raise ValueError("the published table needs revenue-neutral swaps")
    if (common["region"] == NATION_CODES["N"]).any():
        raise ValueError("the published table covers Great Britain, without Northern Ireland")
    return common


def _sorted_levels(arrays, results, *others):
    """The levels of ``table_levels``, and the order their households are in.

    The layer's intervals draw survey households in the order it meets them.
    Sort every column, so that the order of the input makes no difference.
    """
    labels, nestings = table_levels(arrays)
    order = np.lexsort((
        *others,
        *(result.arrays["reform_net_income"] for result in results),
        arrays["baseline_net_income"], arrays["weight"],
        *labels.values(), arrays["source_household_id"],
    ))
    labels = {level: np.asarray(codes)[order].astype(str) for level, codes in labels.items()}
    return labels, nestings, order


def _estimates(arrays, labels, order, reforms, year, settings) -> list:
    """The layer's estimates at every level, for each reform's net incomes."""
    estimates = []
    for level, codes in labels.items():
        areas = AreaWeights.from_labels(codes, arrays["weight"][order])
        for reform, reformed in reforms.items():
            estimates.append(estimate_change(
                level=level,
                reform=reform,
                year=year,
                areas=areas,
                source_ids=arrays["source_household_id"][order],
                baseline=arrays["baseline_net_income"][order],
                reformed=reformed[order],
                settings=settings,
            ))
    return estimates


class _Checks:
    """Holds back figures until no withheld one can be worked out.

    ``families`` are the kinds of figure to publish. The others are withheld
    throughout. Each set of levels in ``cuts`` is checked as one release, and
    a figure withheld in one is withheld in all.

    ``differences`` maps the id of each difference between two reforms to the
    ids of the first and second. Its estimates come after theirs. A reader
    needs both figures to work it out, so protecting a difference withholds
    the second reform's figure, and the first never changes.
    """

    def __init__(self, estimates, labels, nestings, families, settings, cuts, differences=None):
        # Within a release, pairs with no tiling between them, such as
        # constituencies and income groups, are different cuts of one total.
        # The layer reports them without checking every partial overlap.
        self.releases = [
            (levels, Release(settings, acknowledge=[UNCHECKED_OVERLAP])) for levels in cuts
        ]
        self.settings = settings
        self.families = families
        self.labels = labels
        self.by_run = {(e.level, e.reform, e.year): e for e in estimates}
        self.children = {}
        self.differences = differences or {}
        self.hidden = set()
        # Figures that break the layer's rules themselves. Others are withheld
        # only to protect these.
        self.own = set()
        for levels, release in self.releases:
            for estimate in estimates:
                if estimate.level in levels:
                    release.add(estimate)
            for child, parent in nestings:
                if {child, parent} <= levels:
                    release.add_nesting(child, parent)
        for child, parent in nestings:
            groups = defaultdict(list)
            for above, code in sorted(set(zip(labels[parent], labels[child]))):
                groups[above].append(code)
            self.children[child, parent] = groups
        for (level, *run), estimate in self.by_run.items():
            for family in FAMILIES:
                tiers = estimate.family_tiers(family)
                off = family not in families
                broken = {
                    (level, code, *run, family) for code, tier in tiers.items() if tier == WITHHELD
                }
                if run[0] in self.differences:
                    # A first figure that breaks the rules is never worked out,
                    # so neither is the difference.
                    first = self.differences[run[0]][0]
                    safe = {
                        (level, code, *run, family) for code in tiers
                        if (level, code, first, *run[1:], family) in self.own
                    }
                    self._hide(safe)
                    broken -= safe
                self.own |= broken
                self.withhold({(level, code, *run, family) for code in tiers} if off else broken)

    def withhold(self, cells) -> bool:
        """Withhold these figures. False if they all were already."""
        cells = set(cells)
        for difference, (_, second) in self.differences.items():
            pair = {difference, second}
            cells |= {
                (level, code, each, year, family)
                for level, code, reform, year, family in cells if reform in pair for each in pair
            }
        return self._hide(cells)

    def _hide(self, cells) -> bool:
        cells = cells - self.hidden
        for level, code, reform, year, family in sorted(cells):
            for levels, release in self.releases:
                if level in levels:
                    release.withhold(
                        level=level, area_code=code, reform=reform, year=year,
                        outcome=AVERAGE_CHANGE if family == FAMILY_CHANGE else family,
                    )
        self.hidden |= cells
        return bool(cells)

    def smallest(self, level, codes, reform, year, family):
        """Of these areas, the one with the fewest survey households."""
        sources = self.by_run[level, reform, year].family_sources(family)
        return (level, min(codes, key=lambda code: (sources[code], code)), reform, year, family)

    def for_findings(self, findings):
        """Another figure to withhold for each problem the layer finds."""
        for finding in findings:
            run = (finding.reform, finding.year, finding.family)
            if finding.code == RECOVERABLE_PARENT:
                # The layer also checks areas that happen to sit inside another
                # level's, such as groups in a region with one constituency.
                within = self.labels[finding.group_level] == finding.group
                outside = set(self.labels[finding.level][~within])
                inside = set(self.labels[finding.level][within]) - outside
                yield self.smallest(finding.level, inside, *run)
            elif finding.code != RECOVERABLE_REMAINDER:
                raise DisclosureError(f"unexpected disclosure finding: {finding.code}")
            elif finding.suggested is None:
                yield (finding.group_level, finding.group, *run)
            else:
                yield (finding.level, finding.suggested, *run)

    def for_lone_figures(self):
        """A second figure wherever one stands alone in a total.

        The layer withholds one side of a split between gaining and losing
        when few households see no change, but doesn't check that side
        against the total it adds up to.
        """
        for (level, _), groups in self.children.items():
            for run_level, *run in self.by_run:
                if run_level != level:
                    continue
                for family in self.families:
                    for codes in groups.values():
                        shown = [c for c in codes if (level, c, *run, family) not in self.hidden]
                        if shown and len(shown) == len(codes) - 1:
                            yield self.smallest(level, shown, *run, family)

    def for_region_groups(self):
        """Another figure wherever a region's group can be solved for.

        One unknown for each group in each region, and one equation for each
        published figure that adds some of them up.
        """
        for (level, *run), _ in self.by_run.items():
            if not level.startswith("region_by_"):
                continue
            axis = level.removeprefix("region_by_")
            codes = sorted(set(self.labels[level]))
            regions, groups = (np.array(part) for part in zip(*(c.split("|") for c in codes)))
            national_group = f"national_by_{axis}_group"
            tenths = self.children[f"national_by_{axis}", national_group]
            for family in self.families:
                def shown(where, code):
                    return (where, code, *run, family) not in self.hidden

                rows = {code: np.array(codes) == code for code in codes}
                margins = {("region", region): regions == region for region in set(regions)}
                margins |= {
                    (national_group, f"{GREAT_BRITAIN_CODE}|{group}"): groups == group
                    for group in set(groups)
                }
                known = [row for code, row in rows.items() if shown(level, code)]
                for (where, code), row in margins.items():
                    if shown(where, code) or (
                        where == national_group
                        and all(shown(f"national_by_{axis}", tenth) for tenth in tenths[code])
                    ):
                        known.append(row)
                if family == FAMILY_CHANGE or shown("national", GREAT_BRITAIN_CODE):
                    known.append(np.ones(len(codes), dtype=bool))
                known = np.array(known, dtype=float).reshape(-1, len(codes))
                rank = np.linalg.matrix_rank(known) if len(known) else 0
                cells = {(level, code): row for code, row in rows.items()} | margins
                for (where, code), row in cells.items():
                    if (where, code, *run, family) not in self.own:
                        continue
                    if np.linalg.matrix_rank(np.vstack([known, row])) > rank:
                        continue
                    # Prefer another region in the same group, then any cell.
                    left = [c for c in codes if shown(level, c)]
                    same = [c for c in left if c.endswith(code.partition("|")[2])]
                    if left:
                        yield self.smallest(level, same or left, *run, family)
                        break

    def for_known_zero(self, weights, sources, changes):
        """Another average wherever Great Britain's zero gives the withheld ones away.

        The withheld areas' total is minus the published ones', so together
        they must pass the layer's rules for a single figure. If every area is
        withheld, a reader learns only that they add up to zero.
        """
        for (level, parent), groups in self.children.items():
            if parent != "national":
                continue
            [codes] = groups.values()
            for run_level, *run in self.by_run:
                if run_level != level:
                    continue
                key = (*run, FAMILY_CHANGE)
                shown = [code for code in codes if (level, code, *key) not in self.hidden]
                inside = ~np.isin(self.labels[level], shown)
                if not shown or not inside.any():
                    continue
                supports = family_supports(
                    weights[inside], changes[run[0]][inside], sources[inside], FAMILY_CHANGE
                )
                tier, _ = cell_tier(
                    supports, self.settings, one_area_per_record=True, noise=False
                )
                if tier == WITHHELD:
                    yield self.smallest(level, shown, *key)

    def settle(self, extra=lambda: ()) -> None:
        while True:
            findings = [
                finding for _, release in self.releases for finding in release.check()
                if finding.blocking
            ]
            if findings:
                if not self.withhold(self.for_findings(findings)):
                    raise DisclosureError(f"can't resolve: {findings[0].message}")
            elif not self.withhold(
                [*self.for_lone_figures(), *self.for_region_groups(), *extra()]
            ):
                return

    def rows(self) -> pd.DataFrame:
        frames = [release.to_public().to_frame() for _, release in self.releases]
        return pd.concat(frames).drop_duplicates(["level", "area_code", "reform", "outcome"])


class _DeferralChecks(_Checks):
    """Withholds each deferral figure together with the difference behind it.

    ``differs`` maps each difference between deferral and its static swap to
    the households that make it. Every reform is withheld at once, across the
    swaps too: the same households may defer under both, in proportion to the
    two rates.
    """

    def __init__(self, differs, estimates, *args):
        self.differs = differs
        self.reforms = {estimate.reform for estimate in estimates}
        super().__init__(estimates, *args)

    def withhold(self, cells) -> bool:
        return super().withhold({
            (level, code, reform, year, family)
            for level, code, _, year, family in cells for reform in self.reforms
        })

    def for_lone_figures(self):
        """Another figure wherever a difference that breaks the rules can be solved for.

        One unknown for each set of households that share every label, and one
        equation for each published figure. The static figures count as known,
        and so does zero wherever nobody defers, such as a tenure that can't.
        """
        [family], [year] = self.families, {year for *_, year in self.by_run}
        broken = {(level, code) for level, code, *_, each in self.own if each == family}
        for reform, differs in self.differs.items():
            unknown = np.logical_and.reduce([
                np.isin(codes, codes[differs]) for codes in self.labels.values()
            ])
            sets = pd.DataFrame(self.labels).loc[unknown].drop_duplicates()
            cells = [(level, code) for level in sets for code in sorted(set(sets[level]))]
            shown = [
                i for i, cell in enumerate(cells)
                if (*cell, reform, year, family) not in self.hidden
            ]
            if not shown:
                continue
            rows = np.array([(sets[level] == code).to_numpy(float) for level, code in cells])
            # The same sums with far fewer columns.
            rows = np.linalg.qr(rows.T, mode="r").T
            for cell, row in zip(cells, rows):
                if cell not in broken:
                    continue
                parts = np.linalg.lstsq(rows[shown].T, row)[0]
                if np.allclose(parts @ rows[shown], row, atol=1e-6):
                    used = [cells[i] for i, part in zip(shown, parts) if abs(part) > 1e-6]
                    level, code = min(used, key=lambda each: (
                        self.by_run[each[0], reform, year].family_sources(family)[each[1]], each
                    ))
                    yield (level, code, reform, year, family)
                    break

    def for_region_groups(self):
        """Region groups are part of the check above."""
        return ()


def build_table(
    results: Sequence[SimulationResult],
    *,
    year: int,
    constituency_names: Mapping[str, str] | None = None,
    settings: DisclosureSettings | None = None,
) -> tuple[pd.DataFrame, dict]:
    """The public rows, and the layer's estimates by level and scenario.

    The estimates hold unrounded figures. Never write them to a public file.
    """
    arrays = _checked_arrays(results)
    names = {
        code: name for code, name in (constituency_names or {}).items()
        if nation_of(code) != NATION_CODES["N"]
    }
    if names:
        present = set(arrays["constituency"][arrays["weight"] > 0])
        if missing := len(set(names) - present):
            raise ValueError(f"{missing} named constituencies have no households")
        if unknown := len(present - set(names)):
            raise ValueError(f"{unknown} constituencies missing from the names lookup")

    labels, nestings, order = _sorted_levels(arrays, results)
    settings = (settings or DisclosureSettings()).revalidated()
    weights = arrays["weight"][order]
    sources = np.unique(arrays["source_household_id"][order].astype(str), return_inverse=True)[1]
    changes = {}
    for result in results:
        change = (result.arrays["reform_net_income"] - arrays["baseline_net_income"])[order]
        changes[result.swap.scenario.id] = np.where(
            np.abs(change) > settings.change_tolerance, change, 0.0
        )
    reforms = {result.swap.scenario.id: result.arrays["reform_net_income"] for result in results}
    estimates = _estimates(arrays, labels, order, reforms, year, settings)

    share_families = tuple(family for family in FAMILIES if family != FAMILY_CHANGE)
    shares = _Checks(estimates, labels, nestings, share_families, settings, [set(labels)])
    shares.settle()
    differences = {}
    for first, second in combinations(results, 2):
        ids = first.swap.scenario.id, second.swap.scenario.id
        name = f"{ids[1]}.less.{ids[0]}"
        differences[name] = ids
        before, after = (each.arrays["reform_net_income"][order] for each in (first, second))
        changes[name] = np.where(
            np.abs(after - before) > settings.change_tolerance, after - before, 0.0
        )
        estimates += _estimates(
            {**arrays, "baseline_net_income": first.arrays["reform_net_income"]},
            labels, order, {name: second.arrays["reform_net_income"]}, year, settings,
        )
    local = [estimate for estimate in estimates if estimate.level != "national"]
    # Check averages one total at a time. All constituencies less one wealth
    # tenth, say, is another sum that nearly cancels, and the layer would
    # withhold a constituency for it. The checks on each total cover it.
    cuts = [
        {child} if parent == "national" else {child, parent} for child, parent in nestings
    ]
    averages = _Checks(local, labels, nestings, (FAMILY_CHANGE,), settings, cuts, differences)
    averages.settle(lambda: averages.for_known_zero(weights, sources, changes))

    share_rows, average_rows = shares.rows(), averages.rows()
    is_average = share_rows["outcome"].isin(CHANGE_OUTCOMES)
    frame = _finished(pd.concat([
        share_rows.loc[~is_average | (share_rows["level"] == "national")],
        average_rows.loc[
            average_rows["outcome"].isin(CHANGE_OUTCOMES)
            & ~average_rows["reform"].isin(differences)
        ],
    ]), names)
    return frame, {(e.level, e.reform): e for e in estimates}


def build_transitions(
    results: Sequence[SimulationResult],
    deferral: DeferralFile,
    static: pd.DataFrame,
    *,
    year: int,
    settings: DisclosureSettings | None = None,
) -> tuple[pd.DataFrame, dict]:
    """The first year of deferral, beside the ``static`` rows already settled.

    It has the average change and the share still losing. The share gaining is
    left out: with it, a reader could work out how many households deferral
    moves in or out of no change, often very few. The estimates returned hold
    unrounded figures, and include the differences from the static swaps.
    """
    arrays = _checked_arrays(results)
    settings = (settings or DisclosureSettings()).revalidated()
    baseline = arrays["baseline_net_income"]
    reforms, amounts, leavers = {}, {}, {}
    for result in results:
        scenario = result.swap.scenario.id
        if scenario not in deferral.scenarios:
            continue
        design = deferral.run(result.arrays, scenario)
        if design.swap.rate != result.swap.rate:
            raise ValueError("deferral must use the static swap's rate")
        name, before = f"{scenario}.deferral", result.arrays["reform_net_income"]
        reforms[name] = before + design.amount_deferred
        amounts[f"{name}.amount"] = baseline + design.amount_deferred
        # The layer counts whoever loses more than its tolerance.
        lost = [each - baseline < -settings.change_tolerance for each in (before, reforms[name])]
        leavers[f"{name}.no_longer_losing"] = np.where(
            lost[0] & ~lost[1], baseline - 2 * settings.change_tolerance, baseline
        )
    labels, nestings, order = _sorted_levels(arrays, results, *reforms.values())
    # Never by constituency.
    del labels["constituency"]
    nestings = [pair for pair in nestings if "constituency" not in pair]
    estimates = _estimates(
        arrays, labels, order, {**reforms, **amounts, **leavers}, year, settings
    )
    frames = []
    for family, outcomes, differences in (
        (FAMILY_CHANGE, (AVERAGE_CHANGE, RELATIVE_CHANGE), amounts),
        (FAMILY_LOSING, (FAMILY_LOSING,), leavers),
    ):
        differs = {
            name: ((np.abs(each - baseline) > settings.change_tolerance) & (arrays["weight"] > 0))[
                order
            ]
            for name, each in differences.items()
        }
        checks = _DeferralChecks(
            differs, [e for e in estimates if e.reform in {**reforms, **differences}],
            labels, nestings, (family,), settings, [set(labels)],
        )
        unseen = static.loc[(static["outcome"] == outcomes[0]) & (static["tier"] == WITHHELD)]
        checks.withhold(
            (row.level, row.area_code, row.reform, year, family) for row in unseen.itertuples()
            # Everyone knows Great Britain's static average: it is zero.
            if row.level in labels and (row.level, family) != ("national", FAMILY_CHANGE)
        )
        checks.settle()
        rows = checks.rows()
        frames.append(rows.loc[rows["reform"].isin(reforms) & rows["outcome"].isin(outcomes)])
    return _finished(pd.concat(frames), {}), {(e.level, e.reform): e for e in estimates}


def _finished(frame: pd.DataFrame, names: Mapping[str, str]) -> pd.DataFrame:
    """Rows in a fixed order, with the name of each area."""
    frame = frame.sort_values(["level", "area_code", "reform", "outcome"])
    # A total would let readers divide by the average to get weighted counts.
    frame = frame.loc[frame["outcome"] != TOTAL_CHANGE].reset_index(drop=True)
    lookup = {**names, **REGION_NAMES, **NATIONAL_NAMES}
    areas = frame["area_code"].str.partition("|")[0]
    frame["area_name"] = areas.map(lookup).fillna(areas)
    return frame


def seat_group_support(results: Sequence[SimulationResult]) -> list[dict]:
    """How many income groups within seats would clear a floor of 10 or of 3.

    Issue 20 asks for this before deciding whether to publish them. It counts
    cells by the layer's count rule alone, and holds no result for any area.
    """
    arrays = _checked_arrays(results)
    keys = pd.DataFrame({
        "seat": arrays["constituency"],
        "group": income_or_wealth_groups(arrays["income_tenth"]),
        "source": arrays["source_household_id"],
    })
    held = arrays["weight"] > 0
    cells = keys.loc[held].groupby(["seat", "group"]).ngroups

    def sources(mask):
        counted = keys.loc[held & mask].groupby(["seat", "group"])["source"].nunique()
        return counted.reindex(index, fill_value=0).to_numpy()

    index = keys.loc[held].groupby(["seat", "group"]).size().index
    rows = []
    for result in results:
        change = result.arrays["reform_net_income"] - arrays["baseline_net_income"]
        gains, loses = change > CHANGE_THRESHOLD_GBP, change < -CHANGE_THRESHOLD_GBP
        measures = {
            "average_change": [gains | loses],
            "share_gaining": [gains, ~gains],
            "share_losing": [loses, ~loses],
        }
        for measure, sides in measures.items():
            counts = [sources(side) for side in sides]
            row = {"scenario": result.swap.scenario.id, "measure": measure, "cells": cells}
            for floor in FLOORS_COMPARED:
                clear = np.logical_and.reduce([(n == 0) | (n >= floor) for n in counts])
                row[f"clear_{floor}"] = int(clear.sum())
            rows.append(row)
    return rows


def write_table(
    results: Sequence[SimulationResult],
    manifest: ReleaseManifest,
    *,
    year: int,
    output_dir: Path,
    constituency_names: Mapping[str, str] | None = None,
    confirm_public: bool = False,
    built_at: str | None = None,
    deferral: DeferralFile | None = None,
) -> dict[str, Path]:
    """Write results.csv and results.meta.json once both pass every check.

    With a ``deferral`` design, also write transitions.csv.
    """
    if not manifest.illustrative and not confirm_public:
        raise ValueError("real results need --confirm-public")
    settings = DisclosureSettings()
    frame, _ = build_table(
        results, year=year, constituency_names=constituency_names, settings=settings
    )
    tables = {"results": frame}
    if deferral:
        tables["transitions"], _ = build_transitions(
            results, deferral, frame, year=year, settings=settings
        )
    first = results[0]
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "illustrative": manifest.illustrative,
        **manifest.provenance(built_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")),
        "northern_ireland": first.northern_ireland,
        "land_variable": first.land_variable,
        "home_land_factor": first.home_land_factor,
        "company_land_share": first.company_land_share,
        "supplied_home_land_share": first.supplied_home_land_share,
        "disclosure": settings.model_dump(
            include={"min_sources", "max_top_share", "min_rest_share", "noise", "interval"}
        ),
        "scenarios": [
            {
                "reform": block["id"],
                "label": block["label"],
                "lvt_rate": block["lvt_rate"],
                "replaces": block["replaces"],
                "revenue_neutral": block["revenue_neutral"],
                "year": year,
            }
            for block in (result.swap.scenario_block(year) for result in results)
        ],
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output_dir) as staging:
        staged = {}
        for name, rows in tables.items():
            staged[name] = table = Path(staging) / f"{name}.csv"
            rows.to_csv(table, index=False)
            if problems := validate_public(table):
                raise DisclosureError("invalid public table: " + "; ".join(problems))
            metadata[f"{name}_sha256"] = sha256_of(table)
        if deferral:
            metadata["transitions"] = [
                {
                    "reform": f"{scenario}.deferral",
                    "scenario": scenario,
                    "year": year,
                    "params": deferral.contents,
                    "params_sha256": deferral.sha256,
                }
                for scenario in deferral.scenarios
            ]
        staged["meta"] = meta = Path(staging) / "results.meta.json"
        meta.write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n")
        return {name: path.replace(output_dir / path.name) for name, path in staged.items()}
