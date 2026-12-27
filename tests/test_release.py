import hashlib
import json

import pytest

from uk_land_value_tax.release import (
    ManifestError,
    ReleaseVerificationError,
    load_manifest,
    parse_manifest,
    sha256_of,
    verify,
)

PINNED = {"policyengine": "9.9.9", "policyengine-uk": "8.8.8"}


def pinned_versions(distribution):
    return PINNED.get(distribution)


def write_synthetic_release(tmp_path, *, extra_files=None):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    contents = {"synthetic_households.h5": b"synthetic household bytes"}
    contents.update(extra_files or {})
    files = []
    for index, (name, body) in enumerate(contents.items()):
        (data_dir / name).write_bytes(body)
        files.append(
            {
                "name": name,
                "sha256": hashlib.sha256(body).hexdigest(),
                "role": "dataset" if index == 0 else "data",
            }
        )
    raw = {
        "release": "synthetic-release-1",
        "illustrative": True,
        "files": files,
        "engine": {"policyengine": "9.9.9", "policyengine_uk": "8.8.8"},
        "land_dataset_commit": "0" * 40,
        "dataset_year": 2023,
        "clone_id_multiplier": 1000,
    }
    manifest_path = tmp_path / "synthetic_manifest.json"
    manifest_path.write_text(json.dumps(raw))
    return manifest_path, data_dir, raw


def test_sha256_of_matches_hashlib(tmp_path):
    path = tmp_path / "blob.bin"
    body = bytes(range(256)) * 5000
    path.write_bytes(body)
    assert sha256_of(path) == hashlib.sha256(body).hexdigest()


def test_real_results_with_domestic_rates_need_both_checks(tmp_path):
    raw = {**write_synthetic_release(tmp_path)[2], "illustrative": False}
    checks = {"gross_or_net": "made-up finding", "total": "made-up finding"}
    for recorded in ({}, {"total": "made-up finding"}, {"gross_or_net": "made-up finding"}):
        manifest = parse_manifest({**raw, "domestic_rates_checks": recorded})
        with pytest.raises(ValueError, match="domestic_rates_checks") as error:
            manifest.require_domestic_rates_checks()
        assert {name for name in checks if f"'{name}'" in str(error.value)} == (
            checks.keys() - recorded.keys()
        )
    parse_manifest({**raw, "domestic_rates_checks": checks}).require_domestic_rates_checks()
    parse_manifest({**raw, "illustrative": True}).require_domestic_rates_checks()


@pytest.mark.parametrize("checks", ["done", {"total": ""}, {"total": True}, {"totals": "done"}])
def test_malformed_domestic_rates_checks_are_refused(tmp_path, checks):
    raw = write_synthetic_release(tmp_path)[2]
    with pytest.raises(ManifestError, match="domestic_rates_checks"):
        parse_manifest({**raw, "domestic_rates_checks": checks})


def test_verify_accepts_matching_files_and_versions(tmp_path):
    manifest_path, data_dir, _ = write_synthetic_release(tmp_path)
    manifest = load_manifest(manifest_path)

    verified = verify(manifest, data_dir, version_lookup=pinned_versions)

    assert verified.dataset_path == data_dir / "synthetic_households.h5"
    assert verified.manifest.illustrative is True
    assert verified.manifest.clone_id_multiplier == 1000
    assert verified.manifest.provenance("2026-12-13T00:00:00Z") == {
        "microcosm_release": "synthetic-release-1",
        "engine": {"policyengine": "9.9.9", "policyengine_uk": "8.8.8"},
        "land_dataset_commit": "0" * 40,
        "built_at": "2026-12-13T00:00:00Z",
    }


def test_verify_refuses_a_missing_file(tmp_path):
    manifest_path, data_dir, _ = write_synthetic_release(tmp_path)
    (data_dir / "synthetic_households.h5").unlink()

    with pytest.raises(ReleaseVerificationError, match="missing file: synthetic_households.h5"):
        verify(load_manifest(manifest_path), data_dir, version_lookup=pinned_versions)


def test_verify_refuses_a_hash_mismatch(tmp_path):
    manifest_path, data_dir, _ = write_synthetic_release(tmp_path)
    (data_dir / "synthetic_households.h5").write_bytes(b"tampered")

    with pytest.raises(ReleaseVerificationError, match="hash mismatch"):
        verify(load_manifest(manifest_path), data_dir, version_lookup=pinned_versions)


def test_verify_refuses_a_different_engine_version(tmp_path):
    manifest_path, data_dir, _ = write_synthetic_release(tmp_path)

    def other_versions(distribution):
        return {"policyengine": "9.9.9", "policyengine-uk": "8.8.7"}[distribution]

    with pytest.raises(ReleaseVerificationError) as error:
        verify(load_manifest(manifest_path), data_dir, version_lookup=other_versions)
    assert error.value.problems == [
        "engine version mismatch: policyengine-uk 8.8.7 is installed, the manifest pins 8.8.8"
    ]


@pytest.mark.parametrize("version", ["2.175.0", "3.10.0", "3.11.1", "3.12.2", "3.12.3rc1"])
def test_verify_refuses_matching_versions_below_the_minimum(tmp_path, version):
    _, data_dir, raw = write_synthetic_release(tmp_path)
    raw["engine"]["policyengine_uk"] = version
    installed = {**PINNED, "policyengine-uk": version}

    with pytest.raises(ReleaseVerificationError, match=r"need policyengine-uk >= 3\.12\.3"):
        verify(parse_manifest(raw), data_dir, version_lookup=installed.get)


def test_verify_refuses_invalid_policyengine_uk_pin_even_if_installed(tmp_path):
    _, data_dir, raw = write_synthetic_release(tmp_path)
    raw["engine"]["policyengine_uk"] = "unknown"
    installed = {**PINNED, "policyengine-uk": "unknown"}

    with pytest.raises(ReleaseVerificationError, match="invalid policyengine-uk version"):
        verify(parse_manifest(raw), data_dir, version_lookup=installed.get)


def test_verify_accepts_the_minimum_release(tmp_path):
    _, data_dir, raw = write_synthetic_release(tmp_path)
    raw["engine"]["policyengine_uk"] = "3.12.3"
    installed = {**PINNED, "policyengine-uk": "3.12.3"}

    verified = verify(parse_manifest(raw), data_dir, version_lookup=installed.get)

    assert verified.manifest.policyengine_uk_version == "3.12.3"


def test_verify_refuses_an_absent_engine(tmp_path):
    manifest_path, data_dir, _ = write_synthetic_release(tmp_path)

    with pytest.raises(ReleaseVerificationError, match="engine not installed: policyengine"):
        verify(load_manifest(manifest_path), data_dir, version_lookup=lambda name: None)


def test_verify_uses_installed_metadata_by_default(tmp_path):
    # The test environment has no policyengine packages, or has them at
    # versions other than this synthetic pin, so the default lookup refuses.
    manifest_path, data_dir, _ = write_synthetic_release(tmp_path)

    with pytest.raises(ReleaseVerificationError, match="policyengine"):
        verify(load_manifest(manifest_path), data_dir)


def test_verify_reports_every_problem_at_once(tmp_path):
    manifest_path, data_dir, _ = write_synthetic_release(
        tmp_path, extra_files={"synthetic_land.csv": b"code,land\n"}
    )
    (data_dir / "synthetic_households.h5").unlink()
    (data_dir / "synthetic_land.csv").write_bytes(b"changed")

    with pytest.raises(ReleaseVerificationError) as error:
        verify(load_manifest(manifest_path), data_dir, version_lookup=lambda name: None)
    assert len(error.value.problems) == 4


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda raw: raw.pop("release"), "'release'"),
        (lambda raw: raw.update(files=[]), "'files'"),
        (lambda raw: raw["files"][0].update(sha256="abc"), "64 hex"),
        (lambda raw: raw["files"][0].update(name="../escape.h5"), "relative path"),
        (lambda raw: raw["files"][0].update(role="data"), "exactly one file"),
        (lambda raw: raw["engine"].pop("policyengine_uk"), "'policyengine_uk'"),
        (lambda raw: raw.update(clone_id_multiplier=0), "positive integer"),
        (lambda raw: raw.update(dataset_year="2023"), "'dataset_year'"),
    ],
)
def test_parse_manifest_refuses_malformed_input(tmp_path, mutate, message):
    _, _, raw = write_synthetic_release(tmp_path)
    mutate(raw)
    with pytest.raises(ManifestError, match=message):
        parse_manifest(raw)


def test_load_manifest_refuses_missing_or_invalid_json(tmp_path):
    with pytest.raises(ManifestError, match="not found"):
        load_manifest(tmp_path / "absent.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ManifestError, match="not valid JSON"):
        load_manifest(bad)
