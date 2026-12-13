"""The constituencies subcommand end to end, with a mocked engine.

Every input here is an illustrative synthetic fixture; nothing runs the real
engine or reads real data.
"""

import hashlib
import json
from pathlib import Path

import jsonschema
import pytest
from synthetic_engine import SYNTHETIC_CLONE_ID_MULTIPLIER, SyntheticEngine

from uk_land_value_tax import cli, constituency_pipeline, release

ROOT = Path(__file__).resolve().parents[1]
PINS = {"policyengine": "9.9.9", "policyengine-uk": "8.8.8"}
NAMES_CSV = (
    "code,name\n"
    "E14000001,Synthetic North\n"
    "E14000002,Synthetic South\n"
    "W07000001,Synthetic West\n"
    "S14000001,Synthetic Empty\n"
)


def write_synthetic_release(tmp_path):
    data_dir = tmp_path / "synthetic-data"
    data_dir.mkdir()
    contents = {
        "synthetic_households.h5": (b"illustrative synthetic bytes", "dataset"),
        "synthetic_constituencies.csv": (NAMES_CSV.encode(), "constituency_names"),
    }
    files = []
    for name, (body, role) in contents.items():
        (data_dir / name).write_bytes(body)
        files.append({"name": name, "sha256": hashlib.sha256(body).hexdigest(), "role": role})
    manifest = {
        "release": "synthetic-release-1",
        "illustrative": True,
        "files": files,
        "engine": {"policyengine": "9.9.9", "policyengine_uk": "8.8.8"},
        "land_dataset_commit": "0" * 40,
        "dataset_year": 2023,
        "clone_id_multiplier": SYNTHETIC_CLONE_ID_MULTIPLIER,
    }
    manifest_path = tmp_path / "synthetic_manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    return manifest_path, data_dir


@pytest.fixture
def internal_root(tmp_path):
    """A synthetic project root whose .gitignore lists .internal/, like the repo's."""
    (tmp_path / ".gitignore").write_text("# synthetic\n.internal/\n")
    return tmp_path


@pytest.fixture
def mocked_engine(monkeypatch):
    engine = SyntheticEngine()
    monkeypatch.setattr(constituency_pipeline, "default_engine", lambda: engine)
    return engine


@pytest.fixture
def pinned_engine_versions(monkeypatch):
    monkeypatch.setattr(release, "installed_version", PINS.get)


def cli_args(manifest_path, data_dir, output_dir, *extra):
    return [
        "constituencies",
        "--manifest", str(manifest_path),
        "--data-dir", str(data_dir),
        "--output-dir", str(output_dir),
        *extra,
    ]


def test_cli_writes_the_internal_table_and_cells(
    tmp_path, internal_root, mocked_engine, pinned_engine_versions, capsys
):
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    output_dir = tmp_path / ".internal" / "constituency"

    code = cli.main(cli_args(manifest_path, data_dir, output_dir, "--scenario", "B"))

    assert code == 0
    assert "internal" in capsys.readouterr().out
    written = sorted(path.name for path in output_dir.iterdir())
    assert written == [
        "synthetic-release-1_lvt_replaces_council_tax_and_sdlt_2026.cells.json",
        "synthetic-release-1_lvt_replaces_council_tax_and_sdlt_2026.table.json",
    ]
    table = json.loads((output_dir / written[1]).read_text())
    cells = json.loads((output_dir / written[0]).read_text())

    assert table["internal"] is True and table["illustrative"] is True
    assert table["scenario"]["replaces"] == ["council_tax", "stamp_duty_land_tax"]
    assert table["provenance"]["microcosm_release"] == "synthetic-release-1"
    assert [call["reform"] is None for call in mocked_engine.calls] == [True, False]

    rows = {(row["table"], row["code"]): row for row in table["rows"]}
    assert rows[("constituency", "E14000001")]["name"] == "Synthetic North"
    assert rows[("constituency", "S14000001")]["distinct_survey_households"] == 0
    assert rows[("uk", "K02000001")]["distinct_survey_households"] == 3
    assert [cell["key"] for cell in cells["cells"]] == [row["code"] for row in table["rows"]]
    assert cells["cells"][0]["members"] == sorted(cells["cells"][0]["members"])

    # The header carries the published provenance and scenario objects as is.
    schema = json.loads((ROOT / "schemas" / "constituency_results.v1.json").read_text())
    jsonschema.validate(
        table["provenance"], schema["properties"]["provenance"]
    )
    jsonschema.validate(table["scenario"], schema["properties"]["scenario"])


def test_cli_refuses_to_write_outside_an_internal_folder(
    tmp_path, mocked_engine, pinned_engine_versions, capsys
):
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    output_dir = tmp_path / "published"

    code = cli.main(cli_args(manifest_path, data_dir, output_dir))

    assert code == 2
    assert ".internal/" in capsys.readouterr().err
    assert not output_dir.exists()
    assert mocked_engine.calls == []


def test_cli_refuses_an_unverified_release_before_simulating(
    tmp_path, internal_root, mocked_engine, capsys
):
    # No version pin is patched in: the installed engine (absent here, or at
    # another version) does not match the synthetic manifest.
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    (data_dir / "synthetic_households.h5").write_bytes(b"changed")
    output_dir = tmp_path / ".internal" / "constituency"

    code = cli.main(cli_args(manifest_path, data_dir, output_dir))

    error = capsys.readouterr().err
    assert code == 2
    assert "hash mismatch" in error and "policyengine" in error
    assert mocked_engine.calls == []
    assert not output_dir.exists()


def test_the_national_build_still_parses_without_a_subcommand():
    args = cli.build_parser().parse_args(["--sync-dashboard", "--year", "2027"])
    assert args.command is None
    assert args.sync_dashboard is True and args.year == 2027


def test_internal_folder_is_gitignored():
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert ".internal/" in lines
    # The repository root's .internal folder is an accepted location.
    target = ROOT / ".internal" / "constituency"
    assert constituency_pipeline.ensure_internal_dir(target) == target.resolve()


@pytest.mark.parametrize(
    "relative",
    [
        "dashboard/public/.internal",
        "dashboard/public/.internal/constituency",
        "report/.internal",
    ],
)
def test_a_nested_internal_folder_is_refused(internal_root, relative):
    with pytest.raises(constituency_pipeline.OutputLocationError, match="beside a .gitignore"):
        constituency_pipeline.ensure_internal_dir(internal_root / relative)


def test_an_internal_folder_without_a_gitignore_is_refused(tmp_path):
    with pytest.raises(constituency_pipeline.OutputLocationError, match="beside a .gitignore"):
        constituency_pipeline.ensure_internal_dir(tmp_path / ".internal" / "constituency")
    (tmp_path / ".gitignore").write_text("node_modules/\n")
    with pytest.raises(constituency_pipeline.OutputLocationError, match="beside a .gitignore"):
        constituency_pipeline.ensure_internal_dir(tmp_path / ".internal" / "constituency")


def test_default_output_dir_is_internal():
    assert constituency_pipeline.DEFAULT_OUTPUT_DIR.parts[0] == ".internal"
    assert cli.build_parser().parse_args(
        ["constituencies", "--manifest", "m.json", "--data-dir", "d"]
    ).output_dir == constituency_pipeline.DEFAULT_OUTPUT_DIR
