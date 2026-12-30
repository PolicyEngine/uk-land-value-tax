"""The constituencies subcommand end to end, with a mocked engine.

Every input here is an illustrative synthetic fixture; nothing runs the real
engine or reads real data.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from synthetic_engine import (
    SYNTHETIC_CLONE_ID_MULTIPLIER,
    SyntheticEngine,
    SyntheticRun,
    council_tax_removed,
    with_northern_ireland,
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
    "N05000001,Synthetic Across\n"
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


def test_cli_records_the_home_land_factor_in_the_table_and_file_name(
    tmp_path, internal_root, mocked_engine, pinned_engine_versions
):
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    output_dir = tmp_path / ".internal" / "constituency"
    for extra in ((), ("--home-land-factor", "0.933")):
        assert cli.main(cli_args(manifest_path, data_dir, output_dir, *extra)) == 0
    # A second file, so the run at route (b) never overwrites the central one.
    stem = "synthetic-release-1_council_tax_swap_2026_land_value"
    tables = {
        path.name: json.loads(path.read_text())["home_land_factor"] for path in output_dir.iterdir()
    }
    assert tables == {f"{stem}.table.json": 1.0, f"{stem}_homes-x0.933.table.json": 0.933}
    assert [call["home_land_factor"] for call in mocked_engine.calls] == [1.0, 1.0, 0.933, 0.933]


def test_cli_writes_the_internal_table(
    tmp_path, internal_root, mocked_engine, pinned_engine_versions, capsys
):
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    output_dir = tmp_path / ".internal" / "constituency"

    code = cli.main(cli_args(manifest_path, data_dir, output_dir, "--scenario", "B"))

    assert code == 0
    assert "internal" in capsys.readouterr().out
    written = sorted(path.name for path in output_dir.iterdir())
    stem = "synthetic-release-1_council_tax_sdlt_swap_2026_land_value_sdlt-annualised"
    assert written == [f"{stem}.table.json"]
    table = json.loads((output_dir / written[0]).read_text())
    assert "source_household_id" not in json.dumps(table)

    assert table["internal"] is True and table["illustrative"] is True
    assert table["scenario"]["replaces"] == ["council_tax", "stamp_duty_land_tax"]
    assert table["provenance"]["microcosm_release"] == "synthetic-release-1"
    assert table["data_year"] == 2023
    assert [call["reform"] is None for call in mocked_engine.calls] == [True, False]

    rows = {(row["table"], row["code"]): row for row in table["rows"]}
    assert rows[("constituency", "E14000001")]["name"] == "Synthetic North"
    assert rows[("constituency", "S14000001")]["distinct_survey_households"] == 0
    assert rows[("national", "K03000001")]["distinct_survey_households"] == 3
    assert table["company_land_share"] > 0
    assert table["northern_ireland"] == "exclude"


def test_cli_records_the_stamp_duty_method_in_the_table_and_file_name(
    internal_root, mocked_engine, pinned_engine_versions, capsys
):
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal" / "constituency"
    args = cli_args(manifest, data, output, "--scenario", "B")
    for method in ("annualised", "drawn"):
        assert cli.main([*args, "--sdlt-method", method]) == 0
    stem = "synthetic-release-1_council_tax_sdlt_swap_2026_land_value_sdlt"
    tables = {
        path.name: json.loads(path.read_text())["sdlt_method"] for path in output.iterdir()
    }
    assert tables == {
        f"{stem}-{method}.table.json": method for method in ("annualised", "drawn")
    }

    totals = {
        path.name: json.loads(path.read_text()).get("main_home_sdlt_totals_gbp")
        for path in output.iterdir()
    }
    assert totals == {
        f"{stem}-annualised.table.json": {"annualised": pytest.approx(7_000), "drawn": 10_000},
        f"{stem}-drawn.table.json": None,
    }

    column = "main_residence_purchase_probability"
    households = mocked_engine.households
    mocked_engine.households = households.assign(**{column: 0.05 * (households[column] > 0)})
    assert cli.main(args) == 2
    assert "--allow-sdlt-gap" in capsys.readouterr().err
    assert cli.main([*args, "--allow-sdlt-gap"]) == 0
    mocked_engine.households = mocked_engine.households.drop(columns=column)
    assert cli.main(args) == 2
    assert column in capsys.readouterr().err


def test_the_council_tax_swap_is_the_same_file_under_either_stamp_duty_method(
    internal_root, mocked_engine, pinned_engine_versions
):
    manifest, data = write_synthetic_release(internal_root)
    inputs = ["main_residence_purchase_probability", "main_residence_first_purchase_share"]
    written = set()
    for households in (mocked_engine.households, mocked_engine.households.drop(columns=inputs)):
        mocked_engine.households = households
        for method in ("annualised", "drawn"):
            path = constituency_pipeline.run(
                manifest, data, year=2026, output_dir=internal_root / ".internal",
                sdlt_method=method, built_at="2026-12-24T00:00:00Z",
            )["table"]
            written.add((path.name, path.read_bytes()))
    ((name, body),) = written
    assert name == "synthetic-release-1_council_tax_swap_2026_land_value.table.json"
    assert "sdlt_method" not in json.loads(body)


def test_cli_leaves_northern_ireland_out_of_every_table(
    internal_root, mocked_engine, pinned_engine_versions
):
    mocked_engine.households.loc[0, ["region", "constituency_code_oa"]] = [
        "NORTHERN_IRELAND", "N05000001"
    ]
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal" / "constituency"
    assert cli.main(cli_args(manifest, data, output)) == 0
    (path,) = output.glob("*.table.json")
    rows = {(row["table"], row["code"]): row for row in json.loads(path.read_text())["rows"]}
    assert not [code for _, code in rows if code.startswith("N")]
    # The household left out had a weight of 10.
    national = rows[("national", "K03000001")]
    assert national["name"] == "Great Britain"
    assert national["households"] == mocked_engine.households["household_weight"].sum() - 10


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
    internal_root, mocked_engine, pinned_engine_versions
):
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal"
    assert cli.main(cli_args(manifest, data, output)) == 0
    households = mocked_engine.households
    weights = households["household_weight"]
    target = weights @ council_tax_removed(households)
    (path,) = output.glob("*.table.json")
    table = json.loads(path.read_text())
    scenario = table["scenario"]
    lvt = scenario["lvt_rate"] * households["land_value"].to_numpy(np.float32)
    expected = abs(weights @ lvt - target) / target
    assert 0 < expected < scenario["revenue_relative_tolerance"]
    assert scenario["revenue_relative_gap"] == pytest.approx(expected)
    assert scenario["revenue_neutral"] is True
    gap = np.abs(lvt - scenario["lvt_rate"] * households["land_value"]).max()
    assert table["closed_form_gap_gbp"] == pytest.approx(gap) and gap > 0


def test_cli_replaces_domestic_rates_in_a_file_of_its_own(
    internal_root, mocked_engine, pinned_engine_versions
):
    mocked_engine.households = with_northern_ireland(mocked_engine.households)
    manifest, data = write_synthetic_release(internal_root)
    output = internal_root / ".internal"
    for extra in ((), ("--northern-ireland", "replace_domestic_rates")):
        assert cli.main(cli_args(manifest, data, output, *extra)) == 0
    stem = "synthetic-release-1_council_tax_swap_2026_land_value"
    left_out, table = (
        json.loads((output / f"{stem}{each}.table.json").read_text())
        for each in ("", "_replace_domestic_rates")
    )
    assert left_out["scenario"]["replaces"] == ["council_tax"]
    assert table["scenario"]["replaces"] == ["council_tax", "domestic_rates"]
    assert table["northern_ireland"] == "replace_domestic_rates"
    # Two households with a weight of 10 and a £900 bill.
    assert table["domestic_rates_total_gbp"] == 18_000
    assert "provisional" in table["northern_ireland_note"]
    assert set(table) - set(left_out) == {"domestic_rates_total_gbp", "northern_ireland_note"}
    rows = {(row["table"], row["code"]): row for row in table["rows"]}
    assert rows["constituency", "N05000001"]["name"] == "Synthetic Across"
    assert rows["region", "N92000002"]["distinct_survey_households"] == 1
    assert ("national", "K02000001") in rows and ("national", "K03000001") not in rows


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
