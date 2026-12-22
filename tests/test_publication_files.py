"""Failure injection for an illustrative synthetic release."""

from pathlib import Path

import pytest

pytest.importorskip("policyengine.disclosure")

from uk_land_value_tax.publish import _replace_outputs


def synthetic_files(tmp_path, *names):
    directory = tmp_path / "public"
    directory.mkdir()
    staged = {name: tmp_path / name for name in names}
    for path in staged.values():
        path.write_text("new")
    return directory, staged


@pytest.mark.parametrize(
    "failures",
    [
        pytest.param({1}, id="first-replace"),
        pytest.param({2}, id="second-replace"),
        pytest.param({2, 3}, id="second-replace-and-restore"),
    ],
)
def test_failed_publish_keeps_previous_pair(tmp_path, monkeypatch, failures):
    previous = {"results.csv": b"old data", "results.meta.json": b"old metadata"}
    directory, staged = synthetic_files(tmp_path, *previous)
    for name, contents in previous.items():
        (directory / name).write_bytes(contents)
    replace = Path.replace
    attempts = []

    def fail_at_position(path, dest):
        attempts.append(dest.name)
        if len(attempts) in failures:
            raise OSError(f"synthetic failure {len(attempts)}")
        return replace(path, dest)

    monkeypatch.setattr(Path, "replace", fail_at_position)
    with pytest.raises(OSError, match=f"synthetic failure {min(failures)}"):
        _replace_outputs(directory, staged)
    expected = ["results.csv"]
    if 2 in failures:
        expected += ["results.meta.json", "results.csv"]
    assert attempts == expected
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == previous


@pytest.mark.parametrize("last_installed", ["results.csv", "results.meta.json"])
def test_interruption_after_replace_restores_previous_links(tmp_path, monkeypatch, last_installed):
    directory, staged = synthetic_files(tmp_path, "results.csv", "results.meta.json")
    target = tmp_path / "original.csv"
    target.write_text("old data")
    csv = directory / "results.csv"
    csv.symlink_to(target)
    meta = directory / "results.meta.json"
    meta.write_text("old metadata")
    replace = Path.replace

    def interrupt_after_install(path, dest):
        result = replace(path, dest)
        if path == staged[last_installed]:
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(Path, "replace", interrupt_after_install)
    with pytest.raises(KeyboardInterrupt):
        _replace_outputs(directory, staged)
    assert csv.is_symlink() and csv.readlink() == target
    assert target.read_text() == "old data"
    assert meta.read_text() == "old metadata"
    assert set(directory.iterdir()) == {csv, meta}


def test_rollback_removes_new_files_and_restores_existing_ones(tmp_path, monkeypatch):
    files = ("results.csv", "transitions.csv", "results.meta.json")
    directory, staged = synthetic_files(tmp_path, *files)
    (directory / "results.csv").write_text("old")
    replace = Path.replace

    def fail_metadata(path, dest):
        if dest.name == "results.meta.json":
            raise OSError("synthetic metadata failure")
        return replace(path, dest)

    monkeypatch.setattr(Path, "replace", fail_metadata)
    with pytest.raises(OSError, match="metadata failure"):
        _replace_outputs(directory, staged)
    assert {p.name: p.read_text() for p in directory.iterdir()} == {"results.csv": "old"}


def test_persistent_restore_failure_keeps_backup_and_restores_other_files(tmp_path, monkeypatch):
    files = ("results.csv", "transitions.csv", "results.meta.json")
    directory, staged = synthetic_files(tmp_path, *files)
    for name in files:
        (directory / name).write_text("old")
    replace = Path.replace

    def fail_metadata_and_restore(path, dest):
        if dest.name == "results.meta.json":
            raise OSError("synthetic metadata failure")
        if dest.name == "transitions.csv" and path != staged[dest.name]:
            raise OSError("synthetic restore failure")
        return replace(path, dest)

    monkeypatch.setattr(Path, "replace", fail_metadata_and_restore)
    monkeypatch.setattr(Path, "rename", fail_metadata_and_restore)
    with pytest.raises(OSError, match="metadata failure") as exc:
        _replace_outputs(directory, staged)
    assert (directory / "results.csv").read_text() == "old"
    assert (directory / "results.meta.json").read_text() == "old"
    backup, = directory.glob(".previous-*")
    assert (backup / "transitions.csv").read_text() == "old"
    assert str(backup) in exc.value.__notes__[0]
