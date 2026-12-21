"""Test whether exact public sums determine any withheld sum."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
from policyengine.disclosure import DisclosureError
from policyengine.disclosure.schema import (
    FAMILY_CHANGE,
    SHARE_GAINING,
    SHARE_LOSING,
    SHARE_NO_CHANGE,
)

from .swap import SCENARIOS

_ZERO_PARTS = {f"{swap.id}.other" for swap in SCENARIOS.values()} | {"difference.other"}


@dataclass(frozen=True, order=True)
class Cell:
    level: str
    area: str
    reform: str
    year: int
    family: str

    @property
    def location(self):
        return self.level, self.area


def is_known_other(reform):
    return reform in _ZERO_PARTS


def known_packages(identities, packages, areas):
    """A national package is fixed if its parts sum to a known total plus zero."""
    known = {
        replace(row, family=FAMILY_CHANGE)
        for row, terms in identities.items()
        for whole, parts in packages
        if whole == row.reform
        and is_known_other(f"{whole}.other")
        and set(parts) == {*terms, f"{whole}.other"}
    }
    # A one-region table can repeat the national selector under another
    # name. The same identity then fixes both averages. Check the actual
    # weights so a level with unassigned records cannot qualify by size.
    for cell in tuple(known):
        national = areas[cell.level].record_weights([cell.area])
        for level, geography in areas.items():
            if level == cell.level or geography.n_areas != 1:
                continue
            (code,) = geography.area_codes
            if np.array_equal(geography.record_weights([code]), national):
                known.add(replace(cell, level=level, area=code))
    return known


def change_vectors(reforms, packages, aliases):
    """One vector per reform in the space allowed by all the public equations."""
    # The difference package also uses check-only rows outside the CSV.
    names = sorted(set(reforms).union(*(set(parts) | {whole} for whole, parts in packages)))
    unit = dict(zip(names, np.eye(len(names))))
    # The household check and the layer's change threshold fix each swap's
    # other part at zero. Put its known row in the common equations once,
    # so it applies to every selector, including groups with no part rows.
    constraints = [unit[name] for name in names if is_known_other(name)]
    for whole, parts in packages:
        if parts:
            constraints.append(unit[whole] - sum(unit[p] for p in parts))
    for group in aliases:
        # The largest coefficient is a stable pivot even if one rate is zero.
        pivot = max(group, key=lambda k: abs(group[k]))
        scale = group[pivot]
        for name, factor in group.items():
            if not scale:
                constraints.append(unit[name])
            elif name != pivot:
                constraints.append(unit[name] - (factor / scale) * unit[pivot])
    if not constraints:
        return unit
    # The right null space represents every feasible set of household changes,
    # including packages that have more than one decomposition.
    _, singular, right = np.linalg.svd(constraints, full_matrices=True)
    rank = np.count_nonzero(singular > 1e-12)
    vectors = dict(zip(names, right[rank:].T))
    # Keep an exact zero (including the difference at equal rates) from
    # becoming a unit vector of round-off error when we scale the rows.
    for group in aliases:
        pivot = max(group, key=lambda k: abs(group[k]))
        scale = group[pivot]
        for name, factor in group.items():
            vectors[name] = (factor / scale if scale else 0) * vectors[pivot]
    return vectors


def _seat_blocks(areas):
    """Group equal record selectors into atoms, then partition them by seat.

    The reader knows denominators. Passing to sums and absorbing each positive
    record weight into its unknown is invertible. Within an atom only the sum
    of those unknowns ever occurs, so one column per atom suffices.
    """
    weights = None
    labels = {}
    for level, geography in areas.items():
        if not geography.one_area_per_record:
            raise DisclosureError("Joint audit needs one area per record")
        current = geography.record_weights(geography.area_codes)
        if weights is not None and not np.array_equal(current, weights):
            raise DisclosureError("Joint audit requires aligned weights")
        weights = current
        labels[level] = geography.labels[current > 0]
    atoms = pd.DataFrame(labels).drop_duplicates(ignore_index=True)
    seat = "constituency" if "constituency" in atoms else next(iter(areas))
    blocks = []
    frequency = Counter()
    for _, block in atoms.groupby(seat, sort=True):
        indicators = {}
        for level in block:
            codes = block[level].to_numpy()
            for area in np.unique(codes):
                indicators[level, area] = codes == area
        frequency.update(indicators.keys())
        blocks.append(indicators)
    return blocks, frequency


def _fixed_rows(block, endpoints):
    """Give each fixed share a local row per atom, labelled by its published source."""
    known = {}
    for cell, value in endpoints:
        # Gaining and losing span all three categories. A one fixes both,
        # even when the table omits one or more categories for this group.
        families = (SHARE_GAINING, SHARE_LOSING) if value == 1 else (cell.family,)
        for atom in np.flatnonzero(block[cell.location]):
            for family in families:
                known.setdefault((atom, family), cell)
    return known


# Subtract the known constant 1 from the no-change share.
SHARES = {SHARE_GAINING: (1, 0), SHARE_LOSING: (0, 1), SHARE_NO_CHANGE: (-1, -1)}


def determined(blocks, frequency, vectors, hidden, fixed=None):
    """Yield each determined cell and the public rows in a reconstruction.

    Published seat rows have disjoint support across seats. Project away
    their spans independently. The only remaining public rows span several
    seats. Sum their residual Gram matrices and project once more. This is
    the same orthogonal projection as a dense fit to all public rows. We
    need only the diagonal of the hidden-by-hidden block.
    """
    fixed = fixed or {}
    by_area = defaultdict(list)
    scales = {}
    for cell in sorted(vectors):
        if not frequency.get(cell.location):
            raise DisclosureError("Joint audit found a cell with no records")
        by_area[cell.location].append(cell)
        scales[cell] = np.linalg.norm(vectors[cell]) or 1.0
    broad = [c for c in sorted(vectors.keys() - hidden - fixed.keys()) if frequency[c.location] > 1]
    targets = sorted(hidden)
    public_index = {c: i for i, c in enumerate(broad)}
    hidden_index = {c: i for i, c in enumerate(targets)}
    gram = np.zeros((len(broad), len(broad)))
    cross = np.zeros((len(targets), len(broad)))
    norm = np.zeros(len(targets))
    residual_norm = np.zeros(len(targets))
    projections = []
    for block in blocks:
        rows = [cell for key in block for cell in by_area[key]]
        local = [c for c in rows if c not in public_index and c not in hidden and c not in fixed]
        upper = [c for c in rows if c in public_index]
        lower = [c for c in rows if c in hidden]
        if not upper and not lower:
            continue
        # An endpoint's aggregate row is redundant once we have its atom
        # rows. Keep them local even if the endpoint spans many seats.
        known = _fixed_rows(block, ((c, fixed[c]) for c in rows if c in fixed))
        cells = local + upper + lower
        # Each selector is a tensor product of an indicator and a short
        # coefficient vector. Its inner products factor accordingly.
        geo = np.array([block[c.location] for c in cells], dtype=float)
        coefficients = np.array([vectors[c] for c in cells], dtype=float)
        if known:
            atoms = np.array([atom for atom, family in known])
            geo = np.vstack([atoms[:, None] == np.arange(geo.shape[1]), geo])
            coefficients = np.vstack([[SHARES[family] for atom, family in known], coefficients])
            local = list(known.values()) + local
        lengths = np.linalg.norm(coefficients, axis=1, keepdims=True)
        coefficients /= np.where(lengths == 0, 1, lengths)
        matrix = (geo @ geo.T) * (coefficients @ coefficients.T)
        n, m = len(local), len(upper)
        fit = matrix[n:, :n] @ np.linalg.pinv(matrix[:n, :n], hermitian=True, rcond=1e-12)
        residual = matrix[n:, n:] - fit @ matrix[:n, n:]
        u = np.array([public_index[c] for c in upper], dtype=int)
        h = np.array([hidden_index[c] for c in lower], dtype=int)
        gram[np.ix_(u, u)] += residual[:m, :m]
        cross[np.ix_(h, u)] += residual[m:, :m]
        norm[h] += matrix.diagonal()[n + m :]
        residual_norm[h] += residual.diagonal()[m:]
        projections.append((local, u, h, fit))

    # Ignore cancellation at machine precision, including when every broad
    # row was already in the local span. Never use public rounding as slack.
    values, basis = np.linalg.eigh(gram)
    keep = values > max(1e-9, values.max(initial=0) * 1e-12)
    basis = basis[:, keep]
    fit = ((cross @ basis) / values[keep]) @ basis.T
    error = residual_norm - np.einsum("ij,ij->i", fit, cross)
    tolerance = 1e-9 * norm
    if not np.isfinite(error).all() or np.any(error < -tolerance):
        raise DisclosureError("Unstable joint disclosure projection")
    for index in np.flatnonzero(error <= tolerance):
        # Undo the first projection to name actual contributing public
        # rows, including when every broad coefficient is zero.
        weights = fit[index]
        witness = {broad[j]: weights[j] for j in np.flatnonzero(abs(weights) > 1e-8)}
        for local, u, h, projection in projections:
            if not local:
                continue
            part = -weights[u] @ projection[: len(u)]
            match = np.flatnonzero(h == index)
            if match.size:
                part += projection[len(u) + match[0]]
            for j in np.flatnonzero(abs(part) > 1e-8):
                source = local[j]
                if source in fixed:
                    # Distinct atom rows from one endpoint can have opposite
                    # signs. Count their contributions without cancelling.
                    witness[source] = witness.get(source, 0) + abs(part[j])
                else:
                    witness[source] = part[j]
        target = targets[index]
        # Return coefficients in the original units for ordinary public rows.
        yield target, {c: weight * scales[target] / scales[c] for c, weight in witness.items()}


def exposures(areas, cells, withheld, packages, aliases, identities=None, fixed=None):
    """Changes are joint across reforms. Each reform has its own share identity."""
    blocks, frequency = _seat_blocks(areas)
    identities = identities or {}
    reforms = {c.reform for c in cells}
    for parts in identities.values():
        reforms.update(parts)
    changes = change_vectors(reforms, packages, aliases)
    fixed_packages = known_packages(identities, packages, areas)
    systems = defaultdict(dict)
    # A known zero sum adds a row to the span even when none of its parts
    # is published. Use the same weighted selector as other rows at its
    # location, without imposing the equation on individual households.
    for row, parts in identities.items():
        systems[row.year, None][row] = sum(changes[part] for part in parts)
    for cell in sorted(cells):
        if cell.family == FAMILY_CHANGE:
            # These averages are known even when withheld. The equations
            # above already include them, so neither is a target or a choice.
            if is_known_other(cell.reform) or cell in fixed_packages:
                continue
            systems[cell.year, None][cell] = changes[cell.reform]
        else:
            systems[cell.year, cell.reform][cell] = SHARES[cell.family]
    for vectors in systems.values():
        if hidden := withheld.intersection(vectors):
            yield from determined(blocks, frequency, vectors, hidden, fixed)
