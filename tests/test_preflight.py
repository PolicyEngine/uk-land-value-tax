"""Preflight against made-up HDF5 files, and publish on the real engine beside it.

Skipped unless the ``simulation`` extra is installed.
"""

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("policyengine_uk")
pytest.importorskip("policyengine.disclosure")

from test_land_pattern import write_land_file  # noqa: E402
from test_real_engine import BUYER_PEOPLE, BUYERS, PURCHASE_INPUTS, write  # noqa: E402

from uk_land_value_tax import cli, preflight, release  # noqa: E402
from uk_land_value_tax.release import sha256_of  # noqa: E402

PARAMS = Path(__file__).resolve().parents[1] / "params" / "transition"
PINS = {"policyengine": "6.28.11", "policyengine-uk": "3.12.3"}
NAMES = "".join(
    f"{code},Made up {code}\n" for code in ["code", *sorted(set(BUYERS["constituency_code_oa"]))]
).replace("Made up code", "name")


@pytest.fixture(autouse=True)
def pinned_versions(monkeypatch):
    monkeypatch.setattr(release, "installed_version", PINS.get)


@pytest.fixture
def command(tmp_path):
    """The same options for either subcommand, on a file with the usual columns."""
    (tmp_path / ".gitignore").write_text(".internal/\n")
    data = tmp_path / "data"
    data.mkdir()

    def build(
        subcommand="preflight", *extra, household=BUYERS, people=BUYER_PEOPLE, names=NAMES,
        declared=True, table_format=False, **manifest
    ):
        dataset = write(data / "households.h5", household, declared, people, year=2026)
        if table_format:
            with pd.HDFStore(dataset, mode="r") as store:
                tables = {key: store[key] for key in ("person", "benunit", "household")}
            with pd.HDFStore(dataset, mode="a") as store:
                for key, table in tables.items():
                    store.put(key, table, format="table", data_columns=True, track_times=False)
        files = {"households.h5": "dataset"}
        if names:
            (data / "names.csv").write_text(names)
            files["names.csv"] = "constituency_names"
        path = tmp_path / "manifest.json"
        path.write_text(json.dumps({
            "release": "made-up",
            "files": [
                {"name": name, "role": role, "sha256": sha256_of(data / name)}
                for name, role in files.items()
            ],
            "engine": {"policyengine": "6.28.11", "policyengine_uk": "3.12.3"},
            "land_dataset_commit": "0" * 40,
            "dataset_year": 2026,
            **manifest,
        }))
        return [
            subcommand, "--manifest", str(path), "--data-dir", str(data), "--confirm-public",
            "--output-dir", str(tmp_path / "out"), "--internal-dir", str(tmp_path / ".internal"),
            *extra,
        ]

    return build


def printed(capsys, arguments):
    """The exit code, the problems and the warnings."""
    code = cli.main(arguments)
    out = capsys.readouterr().out
    problems, _, warnings = out.partition("Warnings (")
    return code, problems if code else "", warnings


@pytest.mark.parametrize("table_format", [False, True])
def test_a_usable_file_passes_in_both_hdf5_layouts(command, tmp_path, capsys, table_format):
    arguments = command(
        "preflight", "--transition-params", str(PARAMS), table_format=table_format
    )
    code, _, warnings = printed(capsys, arguments)
    assert code == 0
    assert not warnings
    assert not (tmp_path / "out").exists() and not (tmp_path / ".internal").exists()


RENTING_BUYER = ["RENT_PRIVATELY" if i == 3 else "OWNED_OUTRIGHT" for i in range(8)]


@pytest.mark.parametrize("household, extra", [
    (BUYERS, ()),
    # Without the buying chances, and with a tenant drawn as a buyer.
    (
        BUYERS.drop(columns=PURCHASE_INPUTS).assign(tenure_type=RENTING_BUYER),
        ("--sdlt-method", "drawn"),
    ),
])
def test_publish_accepts_what_preflight_passes(command, tmp_path, capsys, household, extra):
    arguments = command(
        "preflight", "--transition-params", str(PARAMS), *extra, household=household
    )
    assert cli.main(arguments) == 0
    assert cli.main(["publish", *arguments[1:]]) == 0, capsys.readouterr().err
    assert (tmp_path / "out" / "transitions.csv").exists()
    # The next run would replace those results.
    code, _, warnings = printed(capsys, arguments)
    assert code == 0 and "publish replaces" in warnings


@pytest.mark.parametrize("fault, message", [
    ({"household": BUYERS.drop(columns=PURCHASE_INPUTS)}, "which the dataset lacks"),
    ({"household": BUYERS.iloc[::-1].reset_index(drop=True)}, "order differs|order would differ"),
    (
        {
            "household": BUYERS.assign(main_residential_property_purchased=350_000.0),
            "extra": ("--sdlt-method", "drawn"),
        },
        "must be its value",
    ),
])
def test_what_preflight_reports_stops_publish(command, tmp_path, capsys, fault, message):
    fault = dict(fault)
    arguments = command("preflight", *fault.pop("extra", ()), **fault)
    code, problems, _ = printed(capsys, arguments)
    assert code == 2
    assert cli.main(["publish", *arguments[1:]]) == 2
    error = capsys.readouterr().err
    assert any(each in problems for each in message.split("|"))
    assert any(each in error for each in message.split("|"))
    assert not (tmp_path / "out").exists()


def changed(**columns):
    return {"household": BUYERS.assign(**columns)}


NO_LAND = ["main_residence_land_value", "main_residence_land_value_supplied"]
DATASET_FAULTS = {
    "purchase inputs": (
        {"household": BUYERS.drop(columns=PURCHASE_INPUTS)},
        "'main_residence_purchase_probability' and 'main_residence_first_purchase_share'",
    ),
    "no chances": (changed(main_residence_purchase_probability=0.0), "too few owners"),
    "chance above one": (changed(main_residence_purchase_probability=2.0), "between 0 and 1"),
    "buyer rents": (
        changed(tenure_type=RENTING_BUYER),
        "isn't an owner",
    ),
    "price": (changed(main_residential_property_purchased=350_000.0), "must be its value"),
    "id range": (
        {
            "household": BUYERS.assign(household_id=BUYERS["household_id"] + 2**32),
            "people": BUYER_PEOPLE.assign(
                person_household_id=BUYER_PEOPLE["person_household_id"] + 2**32
            ),
        },
        "32 bits",
    ),
    "links": (
        {"people": BUYER_PEOPLE.assign(person_household_id=99)}, "don't match between tables",
    ),
    "heads": (
        {"people": BUYER_PEOPLE.assign(is_household_head=False)}, "a household has no head",
    ),
    "lineage": (
        {"household": BUYERS.drop(columns="source_household_key")}, "cannot be traced",
    ),
    "area region": (changed(region_code_oa="E12000007"), "disagree in"),
    "seat code": (changed(constituency_code_oa="E1"), "malformed constituency codes"),
    "seat missing from names": (
        changed(constituency_code_oa=["E14000009", *BUYERS["constituency_code_oa"][1:]]),
        "1 constituencies missing from the names lookup",
    ),
    "named seat without households": (
        {"names": NAMES + "E14000009,Empty\n"}, "1 named constituencies have no households",
    ),
    "names repeat": ({"names": NAMES + "E14000001,Again\n"}, "repeats a code"),
    "names malformed": ({"names": NAMES + "X1,Odd\n"}, "1 malformed codes"),
    "names columns": ({"names": "a,b\n1,2\n"}, "lacks columns"),
    "no seat column": (
        {"household": BUYERS.drop(columns="constituency_code_oa")},
        "household.constituency_code_oa",
    ),
    "silent default": (
        {"household": BUYERS.drop(columns=["household_weight", "council_tax"])},
        "household_weight, council_tax. publish wouldn't stop",
    ),
    "land without its flag": (
        {"household": BUYERS.drop(columns=NO_LAND[1])}, f"but not {NO_LAND[1]}",
    ),
    "missing values": (changed(rent=np.nan), "refuses missing values, as in rent"),
    "tenure": (
        changed(tenure_type=["SQUAT", *BUYERS["tenure_type"][1:]]), "tenure_type has a value",
    ),
    "isa": ({"declared": False}, "ISA interest"),
    "year": ({"dataset_year": 2024}, "the file holds 2026"),
}


@pytest.mark.parametrize("fault", DATASET_FAULTS)
def test_each_dataset_fault_is_the_only_problem(command, capsys, fault):
    build, message = DATASET_FAULTS[fault]
    code, problems, _ = printed(capsys, command(**build))
    assert code == 2
    assert message in problems
    assert "Problems (1):" in problems, problems


def test_a_stored_price_from_an_earlier_year_stops_both_commands(command, capsys):
    paid = BUYERS["main_residence_value"] * BUYERS["property_purchased"]
    arguments = command(
        "preflight", "--year", "2027", "--sdlt-method", "drawn",
        household=BUYERS.assign(main_residential_property_purchased=paid),
    )
    code, problems, _ = printed(capsys, arguments)
    assert code == 2 and "a price wouldn't be its home's value" in problems
    assert "Problems (1):" in problems
    assert cli.main(["publish", *arguments[1:]]) == 2
    assert "must be its value" in capsys.readouterr().err


def test_a_year_before_the_data_stops_both_commands(command, capsys):
    arguments = command("preflight", "--year", "2025")
    code, problems, _ = printed(capsys, arguments)
    assert code == 2 and "before the file's year, 2026" in problems
    assert cli.main(["publish", *arguments[1:]]) == 2
    assert "before the file's year, 2026" in capsys.readouterr().err


def test_ids_that_are_not_numbers_are_not_printed(command, capsys):
    household = BUYERS.assign(household_id="H" + BUYERS["household_id"].astype(str))
    people = BUYER_PEOPLE.assign(
        person_household_id="H" + BUYER_PEOPLE["person_household_id"].astype(str)
    )
    code, problems, _ = printed(capsys, command(household=household, people=people))
    assert code == 2 and "household_id isn't a whole number" in problems
    assert not re.search(r"\bH\d", problems)


def test_deferral_needs_land_under_main_homes(command, capsys):
    build = {"household": BUYERS.drop(columns=NO_LAND)}
    code, problems, warnings = printed(
        capsys, command("preflight", "--transition-params", str(PARAMS), **build)
    )
    assert code == 2 and "nobody can defer" in problems and "regional shares" in warnings
    code, _, warnings = printed(capsys, command(**build))
    assert code == 0 and "regional shares" in warnings
    scotland = changed(main_residence_land_value=np.where(BUYERS["region"] == "SCOTLAND", 0, 1e5))
    code, _, warnings = printed(
        capsys, command("preflight", "--transition-params", str(PARAMS), **scotland)
    )
    assert code == 0 and "owners' homes: Scotland." in warnings


AUTHORITIES = ["E1", "E2", "E2", "E1", "S1", "W1", "E1", "N1"]


def test_publish_accepts_mhclgs_pattern_when_preflight_does(command, tmp_path, capsys):
    options = ("--land-pattern", "mhclg", "--land-file", str(write_land_file(tmp_path / "land.json")))
    arguments = command("preflight", *options, **changed(la_code_oa=AUTHORITIES))
    code, problems, warnings = printed(capsys, arguments)
    assert code == 0 and not warnings, problems
    assert cli.main(["publish", *arguments[1:]]) == 0, capsys.readouterr().err
    meta = json.loads((tmp_path / "out" / "results.meta.json").read_text())
    assert meta["land_pattern"] == "mhclg"


@pytest.mark.parametrize("authorities, message", [
    (["E3", *AUTHORITIES[1:]], "lacks the local authority of 1 households"),
    (None, "needs la_code_oa, which the dataset lacks"),
])
def test_an_authority_the_land_file_lacks_stops_both_commands(
    command, tmp_path, capsys, authorities, message
):
    options = ("--land-pattern", "mhclg", "--land-file", str(write_land_file(tmp_path / "land.json")))
    arguments = command(
        "preflight", *options, **(changed(la_code_oa=authorities) if authorities else {})
    )
    code, problems, _ = printed(capsys, arguments)
    assert code == 2 and message in problems and "Problems (1):" in problems
    assert cli.main(["publish", *arguments[1:]]) == 2
    assert message in capsys.readouterr().err


def test_preflight_lists_faults_in_the_pattern_and_its_file_together(command, tmp_path, capsys):
    (tmp_path / "land.json").write_text("{}")
    arguments = command(
        "preflight", "--land-pattern", "mhclg", "--land-file", str(tmp_path / "land.json"),
        "--home-land-factor", "0.933", "--transition-params", str(PARAMS),
    )
    code, problems, _ = printed(capsys, arguments)
    assert code == 2 and "Problems (2):" in problems
    for message in ("with --home-land-factor", "with --transition-params", "isn't Microcosm's"):
        assert message in problems


def test_the_drawn_method_needs_no_purchase_inputs_but_warns(command, capsys):
    build = {"household": BUYERS.drop(columns=PURCHASE_INPUTS)}
    code, _, warnings = printed(capsys, command("preflight", "--sdlt-method", "drawn", **build))
    assert code == 0
    assert "from the drawn stamp duty method" in warnings


def test_every_problem_is_listed_at_once(command, tmp_path, capsys, monkeypatch):
    (tmp_path / "out").write_text("a file, not a folder")
    arguments = command(
        "preflight", "--transition-params", str(tmp_path / "missing"), "--home-land-factor", "-1",
        household=BUYERS.drop(columns=PURCHASE_INPUTS), names=None, declared=False,
    )
    arguments.remove("--confirm-public")
    arguments[arguments.index(str(tmp_path / ".internal"))] = str(tmp_path / "private")
    monkeypatch.setattr(release, "installed_version", {"policyengine": "1"}.get)
    code, problems, _ = printed(capsys, arguments)
    assert code == 2
    for message in (
        "home land factor", "exactly one deferral file", "can't write to", "'.internal/' folder",
        "--confirm-public", "constituency_names file", "policyengine 1 is installed",
        "engine not installed: policyengine-uk", "ISA interest", "which the dataset lacks",
    ):
        assert message in problems, message
    assert "Problems (10):" in problems


def test_the_public_folder_must_be_public_and_hold_no_old_deferral_file(
    command, tmp_path, capsys
):
    arguments = command()
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "transitions.csv").write_text("")
    assert "remove the old transitions.csv" in printed(capsys, arguments)[1]
    arguments[arguments.index(str(tmp_path / "out"))] = str(tmp_path / ".internal" / "out")
    assert "outside .internal/" in printed(capsys, arguments)[1]


def test_a_file_that_differs_from_its_hash_is_not_opened(command, tmp_path, capsys, monkeypatch):
    arguments = command()
    (tmp_path / "data" / "households.h5").write_bytes(b"something else")
    (tmp_path / "data" / "names.csv").unlink()

    def opened(*_):
        raise AssertionError("opened an unverified file")

    monkeypatch.setattr(preflight, "_check_dataset", opened)
    code, problems, warnings = printed(capsys, arguments)
    assert code == 2 and "Problems (2):" in problems
    assert "hash mismatch: households.h5" in problems and "missing file: names.csv" in problems
    assert "contents weren't checked" in warnings


def test_a_file_that_is_not_a_dataset_is_a_problem(command, tmp_path, capsys):
    arguments = command()
    dataset = tmp_path / "data" / "households.h5"
    dataset.write_bytes(b"not HDF5")
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest["files"][0]["sha256"] = sha256_of(dataset)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert printed(capsys, arguments)[0] == 2


def test_microcosms_own_manifest_is_refused_with_a_pointer(command, tmp_path, capsys):
    arguments = command()
    (tmp_path / "manifest.json").write_text('{"release": "x"}')
    code, problems, _ = printed(capsys, arguments)
    assert code == 2 and "release_manifest.json is a different file" in problems


def test_settings_the_report_does_not_describe_are_warnings(command, capsys):
    arguments = command(
        "preflight", "--home-land-factor", "0.8", illustrative=True,
        engine={"policyengine": "6.28.11", "policyengine_uk": "3.20.0"},
    )
    arguments.remove("--confirm-public")
    code, problems, warnings = printed(capsys, arguments)
    assert code == 2 and "Problems (1):" in problems and "3.12.3 is installed" in problems
    for message in ("0.933 for route (b)", "data is made up", "not 3.20.0"):
        assert message in warnings
