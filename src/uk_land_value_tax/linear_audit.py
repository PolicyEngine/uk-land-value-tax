"""Test whether exact public sums determine any withheld sum."""

from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
import pandas as pd
from policyengine.disclosure import DisclosureError
from policyengine.disclosure.schema import (
    FAMILY_CHANGE,
    SHARE_GAINING,
    SHARE_LOSING,
    SHARE_NO_CHANGE,
)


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


def change_vectors(reforms, packages, aliases):
    """One vector per reform in the space allowed by all the public equations."""
    # The difference package also uses check-only rows outside the CSV.
    names = sorted(set(reforms).union(*(set(parts) | {whole} for whole, parts in packages)))
    unit = dict(zip(names, np.eye(len(names))))
    constraints = []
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
    return dict(zip(names, right[rank:].T))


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


def determined(blocks, frequency, vectors, hidden):
    """Yield each determined cell and the public rows in a reconstruction.

    Published seat rows have disjoint support across seats. Project away
    their spans independently. The only remaining public rows span several
    seats. Sum their residual Gram matrices and project once more. This is
    the same orthogonal projection as a dense fit to all public rows. We
    need only the diagonal of the hidden-by-hidden block.
    """
    by_area = defaultdict(list)
    for cell in sorted(vectors):
        if not frequency.get(cell.location):
            raise DisclosureError("Joint audit found a cell with no records")
        by_area[cell.location].append(cell)
    broad = [c for c in sorted(vectors.keys() - hidden) if frequency[c.location] > 1]
    targets = sorted(hidden)
    public_index = {c: i for i, c in enumerate(broad)}
    hidden_index = {c: i for i, c in enumerate(targets)}
    gram = np.zeros((len(broad), len(broad)))
    cross = np.zeros((len(targets), len(broad)))
    norm = np.zeros(len(targets))
    projections = []
    for block in blocks:
        rows = [cell for key in block for cell in by_area[key]]
        local = [c for c in rows if c not in public_index and c not in hidden]
        upper = [c for c in rows if c in public_index]
        lower = [c for c in rows if c in hidden]
        if not upper and not lower:
            continue
        cells = local + upper + lower
        # Each selector is a tensor product of an indicator and a short
        # coefficient vector. Its inner products factor accordingly.
        geo = np.array([block[c.location] for c in cells], dtype=float)
        coefficients = np.array([vectors[c] for c in cells])
        matrix = (geo @ geo.T) * (coefficients @ coefficients.T)
        n, m = len(local), len(upper)
        fit = matrix[n:, :n] @ np.linalg.pinv(matrix[:n, :n], hermitian=True, rcond=1e-12)
        residual = matrix[n:, n:] - fit @ matrix[:n, n:]
        u = np.array([public_index[c] for c in upper], dtype=int)
        h = np.array([hidden_index[c] for c in lower], dtype=int)
        gram[np.ix_(u, u)] += residual[:m, :m]
        cross[np.ix_(h, u)] += residual[m:, :m]
        norm[h] += residual.diagonal()[m:]
        projections.append((local, u, h, fit))

    # Ignore cancellation at machine precision, including when every broad
    # row was already in the local span. Never use public rounding as slack.
    values, basis = np.linalg.eigh(gram)
    keep = values > max(1e-9, values.max(initial=0) * 1e-12)
    basis = basis[:, keep]
    fit = ((cross @ basis) / values[keep]) @ basis.T
    error = norm - np.einsum("ij,ij->i", fit, cross)
    if not np.isfinite(error).all() or np.any(error < -1e-6):
        raise DisclosureError("Unstable joint disclosure projection")
    for index in np.flatnonzero(error < 1e-6):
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
            witness.update({local[j]: part[j] for j in np.flatnonzero(abs(part) > 1e-8)})
        yield targets[index], witness


def exposures(areas, cells, withheld, packages, aliases, identities=None):
    """Changes are joint across reforms. Each reform has its own share identity."""
    blocks, frequency = _seat_blocks(areas)
    identities = identities or {}
    reforms = {c.reform for c in cells}
    for parts in identities.values():
        reforms.update(parts)
    changes = change_vectors(reforms, packages, aliases)
    # Subtract the known constant 1 from the no-change share.
    shares = {SHARE_GAINING: (1, 0), SHARE_LOSING: (0, 1), SHARE_NO_CHANGE: (-1, -1)}
    systems = defaultdict(dict)
    # A known zero sum adds a row to the span even when none of its parts
    # is published. Use the same weighted selector as other rows at its
    # location, without imposing the equation on individual households.
    for row, parts in identities.items():
        systems[row.year, None][row] = sum(changes[part] for part in parts)
    for cell in sorted(cells):
        if cell.family == FAMILY_CHANGE:
            systems[cell.year, None][cell] = changes[cell.reform]
        else:
            systems[cell.year, cell.reform][cell] = shares[cell.family]
    for vectors in systems.values():
        if hidden := withheld.intersection(vectors):
            yield from determined(blocks, frequency, vectors, hidden)
