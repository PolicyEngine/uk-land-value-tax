"""Pinned release manifest for constituency runs, and its verification.

A constituency run reads Microcosm UK's local-area household data through
policyengine-uk. The manifest pins everything that run depends on, so a table
can always be traced back to exact inputs:

``release``
    The release identifier (for example a Microcosm UK release tag).
``files``
    Each data file's ``name`` (a path relative to the data directory),
    ``sha256`` and ``role``. Exactly one file has the role ``dataset``: the
    household dataset the engine reads. A file with the role
    ``constituency_names`` (a CSV with ``code`` and ``name`` columns) is
    optional.
``engine``
    The ``policyengine`` and ``policyengine_uk`` versions the run must use.
    policyengine-uk must be 3.12.3 or later. Versions before 3.11.0 silently
    ignore the land value a dataset supplies for each main home, those before
    3.12.0 have no annualised stamp duty, and those before 3.12.3 stop some
    Welsh households' energy payment when council tax is abolished.
``land_dataset_commit``
    The Microcosm commit that built the land data.
``dataset_year``
    The fiscal year the dataset represents (optional). The run reads the year
    from the file, and stops if this is given and differs.
``clone_id_multiplier``
    Microcosm UK clones each survey household into several local areas and
    gives clone ``k`` the id ``source_id + k * clone_id_multiplier``. The
    multiplier lets the pipeline recover source survey household ids when the
    dataset has no explicit ``source_household_id`` column (optional).
``illustrative``
    ``true`` for synthetic manifests used in tests.
``domestic_rates_checks``
    What was found by each check of Northern Ireland's domestic rates in this
    release: ``gross_or_net`` and ``total`` (optional). Publishing real results
    that replace them needs both. Record a check only once it has passed.

``verify`` refuses to proceed on a missing file, a hash mismatch or an
installed engine version that differs from the pin. Nothing in this module
downloads anything.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from packaging.version import InvalidVersion, Version

DATASET_ROLE = "dataset"
CONSTITUENCY_NAMES_ROLE = "constituency_names"
MIN_POLICYENGINE_UK_VERSION = Version("3.12.3")
ENGINE_DISTRIBUTIONS = {
    "policyengine": "policyengine",
    "policyengine_uk": "policyengine-uk",
}
DOMESTIC_RATES_CHECKS = {
    "gross_or_net": "whether the bills are before or after rate rebate and reliefs",
    "total": "the weighted total against Land & Property Services' domestic rates receipts",
}
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_BYTES = 1 << 20


class ManifestError(ValueError):
    """The manifest file is malformed."""


class ReleaseVerificationError(RuntimeError):
    """The local inputs or installed engine do not match the pinned release."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        message = "Release verification failed:\n" + "\n".join(
            f"  - {problem}" for problem in self.problems
        )
        super().__init__(message)


@dataclass(frozen=True)
class DataFile:
    name: str
    sha256: str
    role: str = "data"


@dataclass(frozen=True)
class ReleaseManifest:
    release: str
    files: tuple[DataFile, ...]
    policyengine_version: str
    policyengine_uk_version: str
    land_dataset_commit: str
    dataset_year: int | None = None
    clone_id_multiplier: int | None = None
    illustrative: bool = False
    domestic_rates_checks: Mapping[str, str] = field(default_factory=dict)

    def require_domestic_rates_checks(self) -> None:
        """Refuse real results that replace domestic rates until both checks are recorded."""
        missing = [
            f"'{name}' ({meaning})" for name, meaning in DOMESTIC_RATES_CHECKS.items()
            if name not in self.domestic_rates_checks
        ]
        if missing and not self.illustrative:
            raise ValueError(
                "real results can't be published with Northern Ireland's domestic rates "
                "replaced until the manifest's 'domestic_rates_checks' records "
                + " and ".join(missing)
            )

    def file_with_role(self, role: str) -> DataFile | None:
        matches = [data_file for data_file in self.files if data_file.role == role]
        return matches[0] if matches else None

    def provenance(self, built_at: str) -> dict:
        """The inputs a table was built from."""
        return {
            "microcosm_release": self.release,
            "engine": {
                "policyengine": self.policyengine_version,
                "policyengine_uk": self.policyengine_uk_version,
            },
            "land_dataset_commit": self.land_dataset_commit,
            "built_at": built_at,
        }


@dataclass(frozen=True)
class VerifiedRelease:
    """A manifest whose files and engine versions have been checked."""

    manifest: ReleaseManifest
    data_dir: Path
    paths: Mapping[str, Path] = field(default_factory=dict)

    def path_for_role(self, role: str) -> Path | None:
        data_file = self.manifest.file_with_role(role)
        return None if data_file is None else self.paths[data_file.name]

    @property
    def dataset_path(self) -> Path:
        path = self.path_for_role(DATASET_ROLE)
        assert path is not None  # load_manifest guarantees one dataset file
        return path


def _require_str(raw: Mapping, key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{where}: '{key}' must be a non-empty string")
    return value


def parse_manifest(raw: Mapping) -> ReleaseManifest:
    """Build a manifest from parsed JSON, refusing anything malformed."""
    if not isinstance(raw, Mapping):
        raise ManifestError("manifest must be a JSON object")
    release = _require_str(raw, "release", "manifest")
    land_dataset_commit = _require_str(raw, "land_dataset_commit", "manifest")

    engine = raw.get("engine")
    if not isinstance(engine, Mapping):
        raise ManifestError("manifest: 'engine' must be an object")
    policyengine_version = _require_str(engine, "policyengine", "manifest.engine")
    policyengine_uk_version = _require_str(
        engine, "policyengine_uk", "manifest.engine"
    )

    raw_files = raw.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise ManifestError("manifest: 'files' must be a non-empty list")
    files: list[DataFile] = []
    for index, raw_file in enumerate(raw_files):
        where = f"manifest.files[{index}]"
        if not isinstance(raw_file, Mapping):
            raise ManifestError(f"{where} must be an object")
        name = _require_str(raw_file, "name", where)
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ManifestError(
                f"{where}: 'name' must be a relative path inside the data directory"
            )
        sha256 = _require_str(raw_file, "sha256", where).lower()
        if not _SHA256_PATTERN.match(sha256):
            raise ManifestError(f"{where}: 'sha256' must be 64 hex characters")
        role = raw_file.get("role", "data")
        if not isinstance(role, str) or not role:
            raise ManifestError(f"{where}: 'role' must be a non-empty string")
        files.append(DataFile(name=name, sha256=sha256, role=role))

    names = [data_file.name for data_file in files]
    if len(set(names)) != len(names):
        raise ManifestError("manifest: file names must be unique")
    for role in (DATASET_ROLE, CONSTITUENCY_NAMES_ROLE):
        count = sum(data_file.role == role for data_file in files)
        if role == DATASET_ROLE and count != 1:
            raise ManifestError(
                f"manifest: exactly one file must have role '{DATASET_ROLE}', found {count}"
            )
        if count > 1:
            raise ManifestError(f"manifest: at most one file may have role '{role}'")

    dataset_year = raw.get("dataset_year")
    if dataset_year is not None and (
        not isinstance(dataset_year, int) or isinstance(dataset_year, bool)
    ):
        raise ManifestError("manifest: 'dataset_year' must be an integer")
    clone_id_multiplier = raw.get("clone_id_multiplier")
    if clone_id_multiplier is not None and (
        not isinstance(clone_id_multiplier, int)
        or isinstance(clone_id_multiplier, bool)
        or clone_id_multiplier <= 0
    ):
        raise ManifestError("manifest: 'clone_id_multiplier' must be a positive integer")
    illustrative = raw.get("illustrative", False)
    if not isinstance(illustrative, bool):
        raise ManifestError("manifest: 'illustrative' must be true or false")

    checks = raw.get("domestic_rates_checks", {})
    if not isinstance(checks, Mapping):
        raise ManifestError("manifest: 'domestic_rates_checks' must be an object")
    if unknown := sorted(set(checks) - set(DOMESTIC_RATES_CHECKS)):
        raise ManifestError(f"manifest.domestic_rates_checks: unknown checks {unknown}")
    checks = {
        name: _require_str(checks, name, "manifest.domestic_rates_checks") for name in checks
    }

    return ReleaseManifest(
        release=release,
        files=tuple(files),
        policyengine_version=policyengine_version,
        policyengine_uk_version=policyengine_uk_version,
        land_dataset_commit=land_dataset_commit,
        dataset_year=dataset_year,
        clone_id_multiplier=clone_id_multiplier,
        illustrative=illustrative,
        domestic_rates_checks=checks,
    )


def load_manifest(path: Path) -> ReleaseManifest:
    path = Path(path)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise ManifestError(f"manifest not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(f"manifest is not valid JSON: {path}: {exc}") from exc
    return parse_manifest(raw)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def installed_version(distribution: str) -> str | None:
    """The installed version of a distribution, or None when it is absent."""
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def verify(
    manifest: ReleaseManifest,
    data_dir: Path,
    *,
    version_lookup: Callable[[str], str | None] = installed_version,
) -> VerifiedRelease:
    """Check every pinned file and engine version, or raise.

    Collects every problem before raising, so one run reports all of them:
    a missing file, a hash mismatch, an unsupported policyengine-uk pin,
    and an engine that is absent or installed at a different version.
    """
    data_dir = Path(data_dir)
    problems: list[str] = []
    paths: dict[str, Path] = {}
    for data_file in manifest.files:
        path = data_dir / data_file.name
        paths[data_file.name] = path
        if not path.is_file():
            problems.append(f"missing file: {data_file.name} (looked in {data_dir})")
            continue
        actual = sha256_of(path)
        if actual != data_file.sha256:
            problems.append(
                f"hash mismatch: {data_file.name} has sha256 {actual}, "
                f"the manifest pins {data_file.sha256}"
            )

    try:
        uk_version = Version(manifest.policyengine_uk_version)
    except InvalidVersion:
        problems.append(
            f"invalid policyengine-uk version: {manifest.policyengine_uk_version}"
        )
    else:
        if uk_version < MIN_POLICYENGINE_UK_VERSION:
            problems.append(
                f"constituency runs need policyengine-uk >= {MIN_POLICYENGINE_UK_VERSION} "
                f"(the manifest pins {uk_version})"
            )

    pins = {
        "policyengine": manifest.policyengine_version,
        "policyengine_uk": manifest.policyengine_uk_version,
    }
    for key, distribution in ENGINE_DISTRIBUTIONS.items():
        found = version_lookup(distribution)
        if found is None:
            problems.append(
                f"engine not installed: {distribution} (the manifest pins {pins[key]})"
            )
        elif found != pins[key]:
            problems.append(
                f"engine version mismatch: {distribution} {found} is installed, "
                f"the manifest pins {pins[key]}"
            )

    if problems:
        raise ReleaseVerificationError(problems)
    return VerifiedRelease(manifest=manifest, data_dir=data_dir, paths=paths)
