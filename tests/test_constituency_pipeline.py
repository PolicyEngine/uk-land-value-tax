"""The constituencies subcommand end to end, with a mocked engine.

Every input here is an illustrative synthetic fixture; nothing runs the real
engine or reads real data.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from synthetic_engine import (
    SYNTHETIC_CLONE_ID_MULTIPLIER,
    SyntheticEngine,
    SyntheticRun,
)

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


def test_cli_writes_the_internal_table(
    tmp_path, internal_root, mocked_engine, pinned_engine_versions, capsys
):
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    output_dir = tmp_path / ".internal" / "constituency"

    code = cli.main(cli_args(manifest_path, data_dir, output_dir, "--scenario", "B"))

    assert code == 0
    assert "internal" in capsys.readouterr().out
    written = sorted(path.name for path in output_dir.iterdir())
    stem = "synthetic-release-1_council_tax_sdlt_swap_2026_land_value"
    assert written == [f"{stem}.table.json"]
    table = json.loads((output_dir / written[0]).read_text())
    assert "source_household_id" not in json.dumps(table)

    assert table["internal"] is True and table["illustrative"] is True
    assert table["scenario"]["replaces"] == ["council_tax", "stamp_duty_land_tax"]
    assert table["provenance"]["microcosm_release"] == "synthetic-release-1"
    assert [call["reform"] is None for call in mocked_engine.calls] == [True, False]

    rows = {(row["table"], row["code"]): row for row in table["rows"]}
    assert rows[("constituency", "E14000001")]["name"] == "Synthetic North"
    assert rows[("constituency", "S14000001")]["distinct_survey_households"] == 0
    assert rows[("uk", "K02000001")]["distinct_survey_households"] == 3
    assert table["company_land_share"] > 0
    assert table["northern_ireland"] == "exclude"


@pytest.mark.parametrize(
    "before, after, year",
    [
        ([], [], 2026),
        (["--year", "2028"], [], 2028),
        ([], ["--year", "2028"], 2028),
    ],
)
def test_cli_uses_the_same_year_for_both_runs_and_files(
    internal_root, mocked_engine, pinned_engine_versions, before, after, year
):
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal" / "constituency"
    assert cli.main(before + cli_args(manifest, data, output) + after) == 0

    assert [call["year"] for call in mocked_engine.calls] == [year, year]
    (path,) = output.glob(f"*_{year}_land_value.table.json")
    assert json.loads(path.read_text())["scenario"]["year"] == year


def test_cli_preserves_both_land_bases_in_the_same_directory(
    internal_root, mocked_engine, pinned_engine_versions
):
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal" / "constituency"
    bases = {
        "household_land_value": ("residential and non-residential", "separately owned land"),
        "land_value": ("companies",),
    }
    for variable in bases:
        assert cli.main(cli_args(manifest, data, output, "--land-variable", variable)) == 0

    for variable, terms in bases.items():
        (path,) = output.glob(f"*_2026_{variable}.table.json")
        header = json.loads(path.read_text())
        assert header["land_variable"] == variable
        for term in terms:
            assert term in header["land_base_description"]


def test_cli_records_the_measured_float32_gap(
    internal_root, mocked_engine, pinned_engine_versions, monkeypatch
):
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal"
    original = SyntheticRun._lvt
    monkeypatch.setattr(SyntheticRun, "_lvt", lambda run: original(run).astype(np.float32))
    assert cli.main(cli_args(manifest, data, output)) == 0
    households = mocked_engine.households
    weights = households["household_weight"]
    target = weights @ (
        households["council_tax_less_benefit"] + households["high_value_council_tax_surcharge"]
    )
    (path,) = output.glob("*.table.json")
    scenario = json.loads(path.read_text())["scenario"]
    lvt = (households["land_value"] * scenario["lvt_rate"]).astype(np.float32)
    expected = abs(weights @ lvt - target) / target
    assert 0 < expected < scenario["revenue_relative_tolerance"]
    assert scenario["revenue_relative_gap"] == pytest.approx(expected)
    assert scenario["revenue_neutral"] is True


def test_cli_writes_nothing_if_the_engine_ignores_the_lvt_rate(
    internal_root, mocked_engine, pinned_engine_versions, monkeypatch, capsys
):
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal"
    monkeypatch.setattr(SyntheticRun, "_lvt", lambda run: np.zeros(len(run.households)))
    assert cli.main(cli_args(manifest, data, output)) == 2
    assert "does not match replaced revenue" in capsys.readouterr().err
    assert not output.exists()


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


def test_publish_checks_confirmation_and_pins_before_running(
    tmp_path, mocked_engine, pinned_engine_versions, capsys
):
    manifest, data = write_synthetic_release(tmp_path)
    raw = json.loads(manifest.read_text())
    raw["illustrative"] = False
    manifest.write_text(json.dumps(raw))
    out = tmp_path / "public"
    args = ["publish", *cli_args(manifest, data, out)[1:]]
    assert cli.main(args) == 2
    assert "--confirm-public" in capsys.readouterr().err
    (data / "synthetic_households.h5").write_bytes(b"changed")
    assert cli.main([*args, "--confirm-public"]) == 2
    assert "hash mismatch" in capsys.readouterr().err
    assert not out.exists() and not mocked_engine.calls
    with pytest.raises(SystemExit):
        cli.main(["publish", "--manifest", str(manifest), "--data-dir", str(data)])


def test_publish_cli_runs_both_swaps_and_omits_ni(tmp_path, mocked_engine, pinned_engine_versions):
    disclosure = pytest.importorskip("policyengine.disclosure")
    manifest, data = write_synthetic_release(tmp_path)
    mocked_engine.households.loc[0, ["region", "constituency_code_oa"]] = [
        "NORTHERN_IRELAND", "N05000001",
    ]
    out = tmp_path / "public"
    args = ["publish", *cli_args(manifest, data, out)[1:]]
    assert cli.main([*args, "--northern-ireland", "replace_domestic_rates"]) == 2
    assert not out.exists() and not mocked_engine.calls
    assert cli.main([*args, "--northern-ireland", "exclude"]) == 0
    assert [call["reform"] is None for call in mocked_engine.calls] == [True, False, False]
    assert disclosure.validate_public(out / "results.csv") == []
    assert "N05000001" not in (out / "results.csv").read_text()
    assert "N92000002" not in (out / "results.csv").read_text()
    assert not (tmp_path / ".internal").exists()
    assert json.loads((out / "results.meta.json").read_text())["illustrative"]


def test_publish_cli_includes_transition_directory(
    tmp_path, mocked_engine, pinned_engine_versions, monkeypatch
):
    disclosure = pytest.importorskip("policyengine.disclosure")
    from test_transition_publish import synthetic_designs

    manifest, data = write_synthetic_release(tmp_path)
    out = tmp_path / "public"
    args = ["publish", *cli_args(manifest, data, out)[1:], "--transition-params"]
    assert cli.main([*args, str(tmp_path / "missing")]) == 2
    assert not mocked_engine.calls and not out.exists()
    # Use the same well-supported household arrays as the joint release
    # test. The small engine fixture has only three distinct sources.
    monkeypatch.setattr(
        "uk_land_value_tax.simulate.simulate_scenarios", lambda *args, **kwargs: synthetic_designs()
    )
    assert cli.main([*args, str(ROOT / "params" / "transition")]) == 0
    assert disclosure.validate_public(out / "results.csv") == []
    assert disclosure.validate_public(out / "transitions.csv") == []
    meta = json.loads((out / "results.meta.json").read_text())
    assert meta["transitions_sha256"] == release.sha256_of(out / "transitions.csv")
    static = pd.read_csv(out / "results.csv")
    csv = pd.read_csv(out / "transitions.csv")
    assert set(static.reform) == {
        name for s in meta["scenarios"] for name in (s["reform"], *s["components"])
    }
    assert len(meta["transitions"]) == 6
    for design in meta["transitions"]:
        params = ROOT / "params" / "transition" / f"{design['design']}.json"
        assert design["params_sha256"] == release.sha256_of(params)
        assert all(name.startswith(design["scenario"] + ".") for name in design["reforms"])
    assert {name for d in meta["transitions"] for name in d["reforms"]} == set(csv.reform)
    assert not csv.reform.str.contains("phase_in.year_0", regex=False).any()
    for scenario in ("council_tax_swap", "council_tax_sdlt_swap"):
        assert f"{scenario}.deferral.amount_deferred" in set(csv.reform)
        assert f"{scenario}.phase_in.year_5" in set(csv.reform)
        assert f"{scenario}.rate_factor_1p25" in set(csv.reform)
