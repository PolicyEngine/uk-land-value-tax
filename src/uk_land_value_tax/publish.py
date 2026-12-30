"""Write the published table: both swaps, through policyengine's disclosure layer.

The table stays small so that one rule protects it. The shared layer withholds
any figure resting on fewer than ten survey households, on either side of a
share, or mostly on one household. It then checks which withheld figures a
reader could work out by adding or subtracting published ones.

* Constituencies get the overall result only, with no breakdown.
* Regions and Great Britain also get income and wealth groups.
* Great Britain also gets income and wealth tenths, tenure and age.

Withheld figures can still add up to something a reader can work out. Within a
total, that is the total less the published areas. Withheld totals can be known
together too, as Great Britain less the published ones. Groups within regions
add up both by region and by group, so there a reader can combine several
totals. Every such sum must pass the same rules as a single figure, on both
sides of a share. The share seeing no change is checked the same way, because
it is what gaining and losing leave.

Each swap is revenue neutral, so everyone knows that Great Britain's average
change is zero. The checks count that figure as known. Otherwise the layer
would withhold it, since gains and losses cancel out, and then withhold region
and constituency averages to protect it. So averages and shares are checked
separately, and only the check on shares holds Great Britain's row.

A reader can also combine the two swaps' averages. Subtracting them leaves the
stamp duty relief less the difference in land value tax. Weighting them by the
published tax rates cancels the land value tax, which leaves council tax less a
share of stamp duty. Both can rest mostly on a few buyers, so both must pass the
same rules. Where one fails, the second swap's average is withheld.

Under annualised stamp duty the second swap starts from its own income, without
the full charge on this year's drawn buyers. Each change is measured from the
swap's own income, but both relative changes divide by the engine's income.
Dividing each by its own would give a reader an area's average income on both,
and so the gap between drawn and annualised stamp duty, which points at the
drawn buyers.

The parts of each change (council tax, stamp duty, land value tax) aren't
published. They add up to the change, which would let readers solve for a
withheld one.

``transitions.csv`` is optional and holds the first year of one deferral design,
under the council tax swap only: the cash saving in year one. A reader
can subtract the static table from it, which leaves the average amount deferred
and still owed. So a deferral figure appears only where ``results.csv`` shows
the static one, and only if the amount deferred passes the same rules. The
static table is settled first and never changes.

``results.csv`` also has the second swap. For a household that defers, tax on
the home is the amount deferred plus a known share of its income. So where most
defer, a reader can cancel council tax and land value tax between the two
swaps, which leaves mostly stamp duty. That must pass the same rules too, and
the deferral figure is withheld where it fails.

National totals are off by default. ``national_totals`` says what they give a
reader and what has to pass before any is written.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from itertools import combinations, product
from math import fsum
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
    FAMILY_GAINING,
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
from .swap import SCENARIOS
from .transition import OWNER_OCCUPIER_TENURES, DeferralFile, regions_not_covered

SCHEMA_VERSION = "3"
AXES = ("income", "wealth")
GROUPS = ("lower", "middle", "upper")
AGE_BANDS = ("under_35", "35_to_49", "50_to_64", "65_to_74", "75_and_over")
AGE_STARTS = (35, 50, 65, 75)
# Counts to compare on the first real run (issue 20).
FLOORS_COMPARED = (10, 3)
RELATIVE_CHANGE_INCOME = (
    "Household net income before either swap as policyengine-uk calculates it, with "
    "stamp duty charged in full to this year's drawn buyers. Every swap's relative "
    "change divides by it, whatever its sdlt_method."
)
# The layer fixes the outcome names in the file, so the metadata says what they
# mean for deferral.
DEFERRAL_MEASURES = {
    AVERAGE_CHANGE: (
        "Average cash saving in year one, in pounds (above zero = pays less than before the swap)"
    ),
    RELATIVE_CHANGE: "The same saving as a share of baseline net income",
    FAMILY_LOSING: "Share of households paying more cash in year one than before the swap",
}
DEFERRAL_NOTES = [
    "Deferred tax is still owed, so a cash saving in year one is not a gain. The average amount "
    "still owed is this file's average change less the one in results.csv, before any interest. "
    "Great Britain's average there is withheld, but it is zero because the swap is revenue "
    "neutral.",
    "Deferral assumes that the whole swap happens at once. If the tax were phased in, less of it "
    "would be due in year one and fewer households would pass the test.",
    "Deferral tests the tax on the home against net income before the swap. The stamp duty that "
    "this year's drawn buyers paid on main homes in England and Northern Ireland is added back "
    "first, because it is a one-off cost. The relative change divides by net income after it.",
    "A home without a supplied land value can't defer. Regions where no owner-occupier has one "
    "are left out, but Great Britain's figures count their households as deferring nothing, "
    "which understates deferral.",
]
INCOME_TENTHS_INCOME = {
    "annualised": (
        "Equivalised household net income before either swap, before the stamp duty that "
        "this year's drawn buyers paid on main homes in England and Northern Ireland."
    ),
    "drawn": (
        "Equivalised household net income before either swap as policyengine-uk calculates "
        "it, with stamp duty charged in full to this year's drawn buyers."
    ),
}

# The steps the national totals are rounded to, in pounds. They match the
# decimals the report prints. They don't protect anyone: see national_totals.
TOTAL_STEPS = {
    "council_tax_gbp": 10**8,
    "land_base_gbp": 10**10,
    "sdlt_gbp": 10**8,
    "household_sdlt_gbp": 10**8,
    "company_sdlt_gbp": 10**8,
}
TOTAL_NOTES = [
    "Annual amounts for Great Britain before either swap. Each total is rounded on its own to its "
    "step in rounding_gbp, so the parts may not add up exactly.",
    "Council tax is after council tax reduction. The land base is the one both rates apply to.",
    "Stamp duty is residential stamp duty land tax, which only England has within Great Britain. "
    "Main homes are charged each owner's yearly chance of buying, and that total isn't calibrated. "
    "Second homes and leases are charged to this year's drawn buyers. Companies' stamp duty is the "
    "part that falls on Great Britain's households as shareholders.",
]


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
    # Annualised stamp duty changes a swap's income before the reform, so take the
    # common income from a swap that keeps the engine's.
    first = next((each for each in results if each.sdlt_method != "annualised"), None)
    if first is None:
        raise ValueError("annualised stamp duty can only be published beside another swap")
    common = {**first.arrays, **validate_table_arrays(first.arrays)}
    shared = (
        "source_household_id", "weight", "constituency", "region", "baseline_net_income",
        "income_tenth", "wealth_tenth", "tenure", "head_age",
    )
    for result in results:
        validate_table_arrays(result.arrays)
        for name in shared:
            if name == "baseline_net_income" and result.sdlt_method == "annualised":
                continue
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


def _reformed_income(result: SimulationResult, base: np.ndarray) -> np.ndarray:
    """The common income ``base`` plus the swap's change from its own income.

    Add the gap between the two incomes, which is exactly zero where they match.
    """
    own = result.arrays["baseline_net_income"]
    return result.arrays["reform_net_income"] + (base - own)


def _sorted_levels(arrays, *incomes):
    """The levels of ``table_levels``, and the order their households are in.

    The layer's intervals draw survey households in the order it meets them.
    Sort every column, so that the order of the input makes no difference.
    """
    labels, nestings = table_levels(arrays)
    order = np.lexsort((
        *incomes,
        arrays["baseline_net_income"], arrays["weight"],
        *labels.values(), arrays["source_household_id"],
    ))
    # Households that stand for nobody add nothing to any figure.
    order = order[arrays["weight"][order] > 0]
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


# Which of a region's three groups are in a sum, smallest first.
PATTERNS = np.array(sorted(product([False, True], repeat=len(GROUPS)), key=sum))


def _ways_to_add_up(withheld, either, regions_known, groups_known, total_known):
    """How one figure's known totals can add up to withheld cells.

    Gives, for each choice of what to multiply the groups by, whether each
    region can then have each of the ``PATTERNS``, and the choice itself. Each
    cell a reader doesn't know has to come out as in the pattern. Three groups
    never need a number beyond 3 either way.
    """
    choices = np.array(sorted(
        product(range(-3, 4), repeat=len(GROUPS)), key=lambda each: (sum(map(abs, each)), each)
    ))
    unknown = choices[:, ~np.array(groups_known)]
    if unknown.shape[1]:
        same = (unknown == unknown[:, :1]).all(axis=1)
        choices = choices[same if total_known else (unknown == 0).all(axis=1)]
    # What the region's number would have to be, for each cell.
    needed = PATTERNS.astype(int)[None, None] - choices[:, None, None]
    cells = withheld[None, :, None]
    low = np.where(cells, needed, 99).min(axis=3)
    high = np.where(cells, needed, -99).max(axis=3)
    fits = low >= high
    zero = (~cells | (needed == 0)).all(axis=3)
    allowed = np.where(regions_known[None, :, None], fits, zero)
    # Cells known in every figure can be taken away, so leave them out.
    allowed &= ~(PATTERNS[None] & ~either[:, None]).any(axis=2)[None]
    # Keep the simplest choice for each result, simplest first.
    first = np.sort(np.unique(allowed, axis=0, return_index=True)[1])
    return allowed[first], choices[first]


def _region_numbers(cells, withheld, regions_known, choice):
    """What each region is multiplied by, using as few published cells as it can."""
    needed = cells.astype(int) - choice
    numbers = []
    for row, hidden, free in zip(needed, withheld, regions_known):
        if not free:
            numbers.append(0)
        elif hidden.any():
            numbers.append(row[hidden][0])
        else:
            numbers.append(max(sorted(set(row), key=abs), key=list(row).count))
    return np.array(numbers)


def _areas_around_thin_ones(labels, sources, floor):
    """At each level, the areas that hold all of one with few survey households.

    An area with few survey households holds itself.
    """
    found = {level: set() for level in labels}
    for small in labels.values():
        rows = pd.DataFrame({"small": small, "source": sources})
        counts = rows.groupby("small")["source"].nunique()
        rows = rows.loc[rows["small"].isin(counts.index[counts < floor])]
        for level, codes in labels.items():
            around = pd.Series(codes)[rows.index].groupby(rows["small"]).unique()
            found[level] |= {each[0] for each in around if len(each) == 1}
    return {level: sorted(codes) for level, codes in found.items()}


class _Checks:
    """Holds back figures until no withheld one can be worked out.

    ``families`` are the kinds of figure to publish. The others are withheld
    throughout. Each set of levels in ``cuts`` is checked as one release, and
    a figure withheld in one is withheld in all.

    ``differences`` maps the id of each combination of two reforms to the ids
    of the first and second. Its estimates come after theirs. A reader needs
    both figures to work it out, so protecting a combination withholds the
    second reform's figure, and the first never changes.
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
        self.tiers = {}  # Of the sums already checked.
        self.around_thin = None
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
                self.withhold({(level, code, *run, family) for code in tiers} if off else broken)

    def withhold(self, cells) -> bool:
        """Withhold these figures. False if they all were already."""
        linked = defaultdict(set)
        for name, (_, second) in self.differences.items():
            linked[second] |= {second, name}
        for name, (_, second) in self.differences.items():
            linked[name] = linked[second]
        cells = {
            (level, code, each, year, family)
            for level, code, reform, year, family in cells
            for each in linked.get(reform, {reform})
        } - self.hidden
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

    def for_uniform_areas(self, sources, uniform):
        """A figure that says the same of every household, over a thin area.

        If everyone in a region loses, so does everyone in each of its
        constituencies. The other checks allow a side with no households, so
        they miss this. ``uniform`` holds, for each figure as (reform, family),
        a function that says whether some households are all alike.
        """
        if self.around_thin is None:
            self.around_thin = _areas_around_thin_ones(
                self.labels, sources, self.settings.min_sources
            )
        for level, *run in self.by_run:
            reform, year = run
            for family in self.families:
                for code in self.around_thin[level]:
                    cell = (level, code, reform, year, family)
                    if cell not in self.hidden and uniform[reform, family](
                        self.labels[level] == code
                    ):
                        yield cell

    def known(self, level, code, reform, year, family) -> bool:
        """Whether a reader knows this figure."""
        # Everyone knows Great Britain's average: it is zero.
        return (level, family) == ("national", FAMILY_CHANGE) or (
            level, code, reform, year, family
        ) not in self.hidden

    def for_sums(self, weights, sources, pairs):
        """Another figure wherever withheld areas add up to a sum that breaks the rules.

        Each pair has two published figures, as (reform, family), and what
        each household adds to a combination of them. A figure paired with
        itself gives its own sum.
        """
        for year in sorted({year for _, _, year in self.by_run}):
            for number, (first, second, amounts) in enumerate(pairs):
                def known(level, code, key):
                    return self.known(level, code, key[0], year, key[1])

                keys = list(dict.fromkeys((first, second)))
                for level, part, used in [
                    *self.sums_in_totals(known, keys), *self.sums_across_groups(known, keys)
                ]:
                    sum_id = (number, year, level, frozenset(part))
                    if sum_id not in self.tiers:
                        inside = np.isin(self.labels[level], sorted(part))
                        self.tiers[sum_id], _ = cell_tier(
                            family_supports(
                                weights[inside], amounts[inside], sources[inside], FAMILY_CHANGE
                            ),
                            self.settings, one_area_per_record=True, noise=False,
                        )
                    if self.tiers[sum_id] != WITHHELD:
                        continue
                    # If none of those is published, one of the totals has to go.
                    choices = [(level, used)] + [
                        (parent, [total for total, codes in groups.items() if part & {*codes}])
                        for (child, parent), groups in self.children.items() if child == level
                    ]
                    for at, codes in choices:
                        codes = [
                            code for code in codes
                            if (at, code, second[0], year, second[1]) not in self.hidden
                        ]
                        if codes:
                            yield self.smallest(at, codes, second[0], year, second[1])
                            break

    def sums_in_totals(self, known, keys):
        """Withheld areas whose sum a reader can get from known totals.

        A known total less its known areas gives the rest of it. Withheld
        totals can be known together, as Great Britain less the known ones.
        So each figure splits its withheld areas into blocks, and is known
        only over whole blocks. A combination of two figures needs both, so
        blocks that share an area join up.

        Yields each level, those areas, and the ones to choose from to protect
        them.
        """
        for (level, parent), groups in self.children.items():
            if level.startswith("region_by_"):
                continue  # Two totals each: see sums_across_groups.
            above = {code: total for total, codes in groups.items() for code in codes}
            blocks = []
            for key in keys:
                rest = set()
                for total, codes in groups.items():
                    block = {code for code in codes if not known(level, code, key)}
                    if known(parent, total, key):
                        blocks.append((block, True))
                    else:
                        rest |= block
                top = parent != "national" and known("national", GREAT_BRITAIN_CODE, key)
                blocks.append((rest, top))
            joined = []
            for block, usable in blocks:
                if not block:
                    continue
                for other in [other for other in joined if other[0] & block]:
                    joined.remove(other)
                    block, usable = block | other[0], usable and other[1]
                joined.append((block, usable))
            for block, usable in joined:
                codes = [code for total in {above[c] for c in block} for code in groups[total]]
                # Whole totals are checked as areas of the level above.
                if usable and len(block) < len(codes):
                    yield level, block, codes

    def sums_across_groups(self, known, keys):
        """The same for region groups, which add up by region and by group.

        A reader can multiply each known region and group total by any number,
        and add them up. The published cells can be taken away, so what counts
        is that the withheld cells in the sum each end up in it once or not at
        all. The withheld regions share one number, because only their sum is
        known, and so do the withheld groups. Adding the same number to every
        region and taking it from every group changes nothing, so the withheld
        regions' number can be 0.
        """
        for axis in AXES:
            level, group_level = f"region_by_{axis}", f"national_by_{axis}_group"
            if level not in self.labels:
                continue
            present = set(self.labels[level])
            regions = sorted({code.split("|")[0] for code in present})
            codes = [[f"{region}|{group}" for group in GROUPS] for region in regions]
            tenths = self.children[f"national_by_{axis}", group_level]

            def group_known(group, key):
                code = f"{GREAT_BRITAIN_CODE}|{group}"
                return code not in tenths or known(group_level, code, key) or (
                    bool(tenths[code])
                    and all(known(f"national_by_{axis}", tenth, key) for tenth in tenths[code])
                )

            withheld = [
                np.array([
                    [code in present and not known(level, code, key) for code in row]
                    for row in codes
                ])
                for key in keys
            ]
            either = np.logical_or.reduce(withheld)
            if not either.any():
                continue
            free = [np.array([known("region", region, key) for region in regions]) for key in keys]
            ways = [
                _ways_to_add_up(
                    cells, either, regions_known,
                    [group_known(group, key) for group in GROUPS],
                    known("national", GREAT_BRITAIN_CODE, key),
                )
                for cells, regions_known, key in zip(withheld, free, keys)
            ]
            # For each choice, the patterns that every figure allows, by region.
            allowed, numbers = ways[-1]
            if len(ways) == 2:
                both = ways[0][0][:, None] & allowed[None]
                _, last = np.indices(both.shape[:2])
                allowed, numbers = both.reshape(-1, *allowed.shape[1:]), numbers[last.ravel()]
            possible = allowed.any(axis=2).all(axis=1)
            allowed, numbers = allowed[possible], numbers[possible]
            # The smallest pattern in each region. They come smallest first.
            sums = PATTERNS[allowed.argmax(axis=2)]
            # That can be none at all, so add each region's own sums. The first
            # choice leaves the groups out.
            alone = [
                np.where(np.arange(len(regions))[:, None] == region, PATTERNS[pattern], False)
                for region, pattern in zip(*np.nonzero(allowed[0]))
            ]
            sums = np.concatenate([sums, alone])
            numbers = np.concatenate([numbers, np.zeros((len(alone), len(GROUPS)), int)])
            sums, first = np.unique(sums, axis=0, return_index=True)
            size = sums.sum(axis=(1, 2))
            smallest = []
            for i in np.argsort(size, kind="stable"):
                cells = sums[i]
                # A sum that holds a smaller one is that one plus the rest.
                if not size[i] or any((cells >= other).all() for other in smallest):
                    continue
                smallest.append(cells)
                # Whole regions or groups are checked at their own level.
                rows, columns = cells.any(axis=1), cells.any(axis=0)
                there = np.isin(codes, sorted(present))
                if (cells == there)[rows].all() or (cells == there)[:, columns].all():
                    continue
                times = _region_numbers(cells, withheld[-1], free[-1], numbers[first[i]])
                used = (times[:, None] + numbers[first[i]] != cells) & there & ~withheld[-1]
                yield (
                    level, set(np.array(codes)[cells & there]), sorted(np.array(codes)[used])
                )

    def settle(self, extra=lambda: ()) -> None:
        while True:
            findings = [
                finding for _, release in self.releases for finding in release.check()
                if finding.blocking
            ]
            if findings:
                if not self.withhold(self.for_findings(findings)):
                    raise DisclosureError(f"can't resolve: {findings[0].message}")
            elif not self.withhold([*self.for_lone_figures(), *extra()]):
                return

    def rows(self) -> pd.DataFrame:
        frames = [release.to_public().to_frame() for _, release in self.releases]
        return pd.concat(frames).drop_duplicates(["level", "area_code", "reform", "outcome"])


class _DeferralChecks(_Checks):
    """Withholds each deferral figure together with the difference behind it.

    ``difference`` is the name of the difference between deferral and its
    static swap, and ``differs`` the households that make it.
    """

    def __init__(self, difference, differs, estimates, *args):
        self.difference = difference
        self.differs = differs
        self.unseen = set()  # Cells whose static figure is withheld.
        self.reforms = {estimate.reform for estimate in estimates}
        super().__init__(estimates, *args)

    def withhold(self, cells) -> bool:
        return super().withhold({
            (level, code, reform, year, family)
            for level, code, _, year, family in cells for reform in self.reforms
        })

    def known(self, level, code, reform, year, family) -> bool:
        if (level, code, reform, year, family) not in self.hidden:
            return True
        if reform not in self.reforms:
            return False  # The second swap's figure.
        # Where nobody defers, the difference is zero and the figure is the
        # static one, whether or not this file shows them.
        return not self.differs[self.labels[level] == code].any() and (
            reform == self.difference or (level, code) not in self.unseen
        )

    def for_lone_figures(self):
        """Another figure wherever a difference that breaks the rules can be solved for.

        One unknown for each set of households that share every label, and one
        equation for each published figure. The static figures count as known,
        and so does zero wherever nobody defers, such as a tenure that can't.
        """
        [family], [year] = self.families, {year for *_, year in self.by_run}
        yield from self.for_lone_zeros(year, family)
        broken = {
            (level, code) for (level, *_), estimate in self.by_run.items()
            for code, tier in estimate.family_tiers(family).items() if tier == WITHHELD
        }
        unknown = np.logical_and.reduce([
            np.isin(codes, codes[self.differs]) for codes in self.labels.values()
        ])
        sets = pd.DataFrame(self.labels).loc[unknown].drop_duplicates()
        cells = [(level, code) for level in sets for code in sorted(set(sets[level]))]
        run = (self.difference, year, family)
        shown = [i for i, cell in enumerate(cells) if (*cell, *run) not in self.hidden]
        if not shown:
            return
        rows = np.array([(sets[level] == code).to_numpy(float) for level, code in cells])
        # The same sums with far fewer columns.
        rows = np.linalg.qr(rows.T, mode="r").T
        for cell, row in zip(cells, rows):
            if cell not in broken:
                continue
            parts = np.linalg.lstsq(rows[shown].T, row)[0]
            if np.allclose(parts @ rows[shown], row, atol=1e-6):
                used = [cells[i] for i, part in zip(shown, parts) if abs(part) > 1e-6]
                sources = {
                    level: self.by_run[level, *run[:2]].family_sources(family) for level, _ in used
                }
                yield (*min(used, key=lambda each: (sources[each[0]][each[1]], each)), *run)
                return


    def for_lone_zeros(self, year, family):
        """Another figure wherever a total gives away that nobody defers in a thin area.

        A total less its published areas leaves the withheld ones. Nobody can
        defer less than zero, so if that is zero, it is zero in each of them.
        """
        for (level, _), groups in self.children.items():
            defer = set(self.labels[level][self.differs])
            for codes in groups.values():
                shown = {
                    code for code in codes
                    if (level, code, self.difference, year, family) not in self.hidden
                }
                left = set(codes) - shown
                if left & {*self.around_thin[level]} and not left & defer and shown & defer:
                    yield self.smallest(level, shown & defer, self.difference, year, family)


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

    base = arrays["baseline_net_income"]
    reformed = {result.swap.scenario.id: _reformed_income(result, base) for result in results}
    labels, nestings, order = _sorted_levels(arrays, *reformed.values())
    settings = (settings or DisclosureSettings()).revalidated()
    weights = arrays["weight"][order]
    sources = np.unique(arrays["source_household_id"][order].astype(str), return_inverse=True)[1]
    # Every household in its original order. ``changes`` has the sorted ones.
    moves = {each: income - base for each, income in reformed.items()}
    changes = {
        each: np.where(np.abs(move) > settings.change_tolerance, move, 0.0)[order]
        for each, move in moves.items()
    }
    estimates = _estimates(arrays, labels, order, reformed, year, settings)

    share_families = tuple(family for family in FAMILIES if family != FAMILY_CHANGE)
    ids = [result.swap.scenario.id for result in results]
    shares = _Checks(estimates, labels, nestings, share_families, settings, [set(labels)])
    # Gaining and losing together give the share that sees no change.
    unchanged = [
        ((each, FAMILY_LOSING), (each, FAMILY_GAINING), (changes[each] == 0).astype(float))
        for each in ids
    ]
    in_share = {
        (each, family): inside
        for each in ids
        for family, inside in ((FAMILY_GAINING, changes[each] > 0),
                               (FAMILY_LOSING, changes[each] < 0))
    }
    # Each share must pass on both sides, as a single one does.
    own = [
        (key, key, side.astype(float))
        for key, inside in in_share.items()
        for side in (inside, ~inside)
    ]
    same_side = {
        key: lambda area, inside=inside: inside[area].all() or not inside[area].any()
        for key, inside in in_share.items()
    }
    shares.settle(lambda: [
        *shares.for_sums(weights, sources, [*unchanged, *own]),
        *shares.for_uniform_areas(sources, same_side),
    ])
    differences = {}
    for first, second in combinations(results, 2):
        pair = first.swap.scenario.id, second.swap.scenario.id
        before, after = moves[pair[0]], moves[pair[1]]
        combined = {f"{pair[1]}.less.{pair[0]}": after - before}
        rates = first.swap.rate, second.swap.rate
        if rates[0] != rates[1]:
            # The rates are published, so a reader can cancel the land value tax.
            combined[f"{pair[1]}.without_land.{pair[0]}"] = (
                rates[1] * before - rates[0] * after
            ) / (rates[1] - rates[0])
        for name, amounts in combined.items():
            differences[name] = pair
            changes[name] = np.where(
                np.abs(amounts) > settings.change_tolerance, amounts, 0.0
            )[order]
        estimates += _estimates(
            arrays, labels, order, {name: base + each for name, each in combined.items()}, year,
            settings,
        )
    local = [estimate for estimate in estimates if estimate.level != "national"]
    # Check averages one total at a time. All constituencies less one wealth
    # tenth, say, is another sum that nearly cancels, and the layer would
    # withhold a constituency for it. The checks on each total cover it.
    cuts = [
        {child} if parent == "national" else {child, parent} for child, parent in nestings
    ]
    averages = _Checks(local, labels, nestings, (FAMILY_CHANGE,), settings, cuts, differences)
    pairs = [
        ((first, FAMILY_CHANGE), (second, FAMILY_CHANGE), changes[name])
        for name, (first, second) in {**{each: (each, each) for each in ids}, **differences}.items()
    ]
    no_change = {
        (name, FAMILY_CHANGE): lambda area, amounts=amounts: not amounts[area].any()
        for name, amounts in changes.items()
    }
    averages.settle(lambda: [
        *averages.for_sums(weights, sources, pairs),
        *averages.for_uniform_areas(sources, no_change),
    ])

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

    It has the average cash saving in year one and the share still losing, for the
    council tax swap only. A region where no main home has a land value is left
    out, because nobody there can defer. The share gaining is left out too:
    with it, a reader could work out how many households deferral moves in or
    out of no change, often very few. The estimates returned hold unrounded
    figures, and include the differences from the static swap.
    """
    arrays = _checked_arrays(results)
    settings = (settings or DisclosureSettings()).revalidated()
    baseline, scenario = arrays["baseline_net_income"], deferral.params.scenario
    reformed = {each.swap.scenario.id: _reformed_income(each, baseline) for each in results}
    [result] = [each for each in results if each.swap.scenario.id == scenario]
    if result.sdlt_method == "annualised":
        raise ValueError("deferral uses the engine's own income, not the annualised swap's")
    design = deferral.run(result.arrays)
    if design.swap.rate != result.swap.rate:
        raise ValueError("deferral must use the static swap's rate")
    not_covered = regions_not_covered(result.arrays)
    if set(not_covered) == set(arrays["region"][arrays["weight"] > 0]):
        raise ValueError("no main home has a land value, so nobody can defer")
    reform = f"{scenario}.deferral"
    before = reformed[scenario]
    after = before + design.amount_deferred
    # The layer counts whoever loses more than its tolerance.
    lost, still = (each - baseline < -settings.change_tolerance for each in (before, after))
    differences = {
        f"{reform}.amount": baseline + design.amount_deferred,
        f"{reform}.no_longer_losing": np.where(
            lost & ~still, baseline - 2 * settings.change_tolerance, baseline
        ),
    }
    labels, nestings, order = _sorted_levels(arrays, after, *reformed.values())
    weights = arrays["weight"][order]
    sources = np.unique(arrays["source_household_id"][order].astype(str), return_inverse=True)[1]
    around_thin = _areas_around_thin_ones(labels, sources, settings.min_sources)
    # Everyone knows that nobody can defer in a region that isn't covered, or in
    # a tenure the rule leaves out.
    around_thin = {
        level: [code for code in codes if code.partition("|")[0] not in not_covered]
        for level, codes in around_thin.items()
    }
    if deferral.params.eligibility.owner_occupier:
        around_thin["national_by_tenure"] = [
            code for code in around_thin["national_by_tenure"]
            if code.partition("|")[2] in OWNER_OCCUPIER_TENURES
        ]
    # Never by constituency.
    del labels["constituency"]
    nestings = [pair for pair in nestings if "constituency" not in pair]
    stamp_duty = {}
    for other in results:
        if other.swap.rate != result.swap.rate:
            # Council tax cancels out, and so does land value tax for those who defer.
            # Each swap's change is from its own income, so the gap is stamp duty alone:
            # what the second swap replaces, and a share of the buyers' charge that the
            # deferral test adds back. A reader only has income after that charge.
            share = deferral.params.amount_share_of_income or 0
            stamp_duty[other.swap.scenario.id] = (
                reformed[other.swap.scenario.id] - before
                + (other.swap.rate / result.swap.rate - 1)
                * (design.amount_deferred + share * baseline)
            )
    estimates = _estimates(
        arrays, labels, order,
        {
            reform: after, **differences,
            **{f"{reform}.{other}": baseline + each for other, each in stamp_duty.items()},
        },
        year, settings,
    )
    change = (after - baseline)[order]
    change = np.where(np.abs(change) > settings.change_tolerance, change, 0)
    frames = []
    for difference, family, outcomes, sides in (
        (f"{reform}.amount", FAMILY_CHANGE, (AVERAGE_CHANGE, RELATIVE_CHANGE), [change]),
        (
            f"{reform}.no_longer_losing", FAMILY_LOSING, (FAMILY_LOSING,),
            [change < 0, change >= 0],
        ),
    ):
        amounts = (differences[difference] - baseline)[order]
        differs = np.abs(amounts) > settings.change_tolerance
        checks = _DeferralChecks(
            difference, differs, [e for e in estimates if e.reform in (reform, difference)],
            labels, nestings, (family,), settings, [set(labels)],
        )
        withheld = static.loc[(static["outcome"] == outcomes[0]) & (static["tier"] == WITHHELD)]
        unseen = {
            (row.level, row.area_code, row.reform) for row in withheld.itertuples()
            # Everyone knows Great Britain's static average: it is zero.
            if row.level in labels and (row.level, family) != ("national", FAMILY_CHANGE)
        }
        checks.around_thin = around_thin
        checks.unseen = {(level, code) for level, code, each in unseen if each == scenario}
        checks.withhold((*cell, reform, year, family) for cell in checks.unseen)
        # What each household adds to a sum: to the difference from the static
        # table, and to the figure itself.
        pairs = [
            ((name, family), (name, family), each.astype(float))
            for name, each in (
                (difference, np.where(differs, amounts, 0)), *((reform, side) for side in sides)
            )
        ]
        for other, each in stamp_duty.items():
            if family != FAMILY_CHANGE:
                continue
            checks.hidden |= {(*cell, year, family) for cell in unseen if cell[2] == other}
            checks.withhold(
                (estimate.level, code, reform, year, family)
                for estimate in estimates if estimate.reform == f"{reform}.{other}"
                for code, tier in estimate.family_tiers(family).items()
                if tier == WITHHELD and (estimate.level, code, other) not in unseen
            )
            each = np.where(np.abs(each) > settings.change_tolerance, each, 0)[order]
            pairs.append(((other, family), (reform, family), each))
        # Whether everyone in an area is alike: nobody defers, say, or all lose.
        alike = {
            (difference, family): lambda area, differs=differs: not differs[area].any(),
            (reform, family): lambda area, sides=sides: any(
                not side[area].any() for side in sides
            ),
        }
        checks.settle(lambda: [
            *checks.for_sums(weights, sources, pairs),
            *checks.for_uniform_areas(sources, alike),
        ])
        rows = checks.rows()
        frames.append(rows.loc[(rows["reform"] == reform) & rows["outcome"].isin(outcomes)])
    frame = pd.concat(frames)
    regions = frame["area_code"].str.partition("|")[0]
    frame = _finished(frame.loc[~regions.isin(not_covered)], {})
    return frame, {(e.level, e.reform): e for e in estimates}


def check_totals_method(sdlt_method: str | None) -> None:
    """Refuse national totals beside stamp duty charged to drawn main-home buyers."""
    if sdlt_method != "annualised":
        raise ValueError(
            "national totals need annualised stamp duty: with the published rates, any one of "
            "them gives the stamp duty total, and the drawn one can rest on few buyers"
        )


def national_totals(
    results: Sequence[SimulationResult], *, year: int, settings: DisclosureSettings
) -> dict:
    """Great Britain's council tax, land and stamp duty, if every part passes the rules.

    Both tax rates are published in full and share one land base. So council tax
    is the first rate times the land, and stamp duty is the land times the gap
    between the rates. One total gives the others, more finely than their own
    rounding. Leaving out only the one that fails would protect nothing, so if
    any fails, none is written.

    A total also turns published shares into amounts:

    * Company land is a published share of the land. Company land and company
      stamp duty both follow shareholdings, and their UK totals are public model
      parameters. So a reader gets Great Britain's part of each, households' own
      stamp duty, and Northern Ireland's part as what is left.
    * Main-home land with a supplied value is a published share too, which leaves
      the other land held directly.
    * The annualised charge on main homes rests on many owners, so a reader could
      estimate it from public tables. That leaves the stamp duty on second homes
      and leases, which rests on the drawn buyers.

    Each of these must pass the same rules as a published figure. No figure for a
    smaller area can be solved for from the totals. Great Britain's change under
    each swap was already known to be zero, so they only add the scale of the
    three amounts, and no other published figure is an amount of one of them alone.
    """
    by_id = {result.swap.scenario.id: result for result in results}
    second = by_id.get(SCENARIOS["B"].id)
    if second is None or SCENARIOS["A"].id not in by_id:
        raise ValueError("national totals need both swaps")
    check_totals_method(second.sdlt_method)
    if second.northern_ireland != "exclude":
        raise ValueError("national totals cover Great Britain, so Northern Ireland must be left out")
    if second.other_homes_sdlt is None or second.left_out is None:
        raise ValueError("national totals need the parts of stamp duty that they are checked on")
    arrays, left_out = second.arrays, second.left_out
    household, company = arrays["sdlt_annualised"], arrays["residential_corporate_sdlt"]
    totals = {
        "council_tax_gbp": arrays["council_tax"],
        "land_base_gbp": arrays["land_value"],
        "sdlt_gbp": household + company,
        "household_sdlt_gbp": household,
        "company_sdlt_gbp": company,
    }
    derived = {
        "company land": arrays["land_value"] - arrays["direct_land_value"],
        "supplied main-home land": arrays["supplied_home_land"],
        "other land held directly": arrays["direct_land_value"] - arrays["supplied_home_land"],
        "stamp duty on second homes and leases": second.other_homes_sdlt,
    }
    checks = {name: (arrays, amounts) for name, amounts in {**totals, **derived}.items()}
    checks["Northern Ireland's company stamp duty"] = (
        left_out, left_out["residential_corporate_sdlt"]
    )
    for name, (households, amounts) in checks.items():
        # Rounding can leave pennies where a household has none.
        amounts = np.where(np.abs(amounts) > settings.change_tolerance, amounts, 0.0)
        tier, _ = cell_tier(
            family_supports(
                households["weight"], amounts, households["source_household_id"].astype(str),
                FAMILY_CHANGE,
            ),
            settings, one_area_per_record=True, noise=False,
        )
        if tier == WITHHELD:
            raise DisclosureError(
                f"national totals can't be published: {name} rests on too few survey households"
            )
    return {
        "area_code": GREAT_BRITAIN_CODE,
        "year": year,
        **{
            name: round(fsum(arrays["weight"] * amounts) / TOTAL_STEPS[name]) * TOTAL_STEPS[name]
            for name, amounts in totals.items()
        },
        "rounding_gbp": TOTAL_STEPS,
        "notes": TOTAL_NOTES,
    }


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
        # From the swap's own income, as in the table.
        change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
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
    include_national_totals: bool = False,
) -> dict[str, Path]:
    """Write results.csv and results.meta.json once both pass every check.

    With a ``deferral`` design, also write transitions.csv. With
    ``include_national_totals``, the metadata also has ``national_totals``.
    """
    if not manifest.illustrative and not confirm_public:
        raise ValueError("real results need --confirm-public")
    settings = DisclosureSettings()
    # First, since a refusal is quick and the table is slow.
    totals = (
        national_totals(results, year=year, settings=settings) if include_national_totals else None
    )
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
        "relative_change_income": RELATIVE_CHANGE_INCOME,
        "income_tenths_income": INCOME_TENTHS_INCOME[
            "annualised" if any(each.sdlt_method == "annualised" for each in results) else "drawn"
        ],
        "disclosure": settings.model_dump(
            include={
                "min_sources", "max_top_share", "min_rest_share", "noise", "interval",
                "change_tolerance",
            }
        ),
        "scenarios": [
            {
                "reform": block["id"],
                "label": block["label"],
                "lvt_rate": block["lvt_rate"],
                "replaces": block["replaces"],
                "revenue_neutral": block["revenue_neutral"],
                "sdlt_method": method,
                "year": year,
            }
            for block, method in (
                (result.swap.scenario_block(year), result.sdlt_method) for result in results
            )
        ],
    }
    if totals:
        metadata["national_totals"] = totals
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
            metadata["transitions"] = {
                "reform": f"{deferral.params.scenario}.deferral",
                "scenario": deferral.params.scenario,
                "year": year,
                "measures": DEFERRAL_MEASURES,
                "notes": DEFERRAL_NOTES,
                "regions_not_covered": regions_not_covered(first.arrays),
                "params": deferral.contents,
                "params_sha256": deferral.sha256,
            }
        staged["meta"] = meta = Path(staging) / "results.meta.json"
        meta.write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n")
        return {name: path.replace(output_dir / path.name) for name, path in staged.items()}
