"""The constituency map's shipped data files follow the published contract."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas" / "constituency_results.v1.json"
FIXTURE = ROOT / "dashboard" / "public" / "data" / "constituency_results.json"
GEOMETRY = ROOT / "dashboard" / "public" / "data" / "geo" / "westminster_2024_buc.geo.json"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_illustrative_fixture_validates_against_schema():
    schema = load(SCHEMA)
    Draft202012Validator.check_schema(schema)
    errors = sorted(Draft202012Validator(schema).iter_errors(load(FIXTURE)), key=str)
    assert errors == []


def test_fixture_is_marked_illustrative():
    fixture = load(FIXTURE)
    assert fixture["illustrative"] is True
    assert "illustrative" in fixture["scenario"]["id"]


def test_fixture_covers_the_boundary_file():
    fixture_codes = sorted(row["code"] for row in load(FIXTURE)["rows"])
    geometry_codes = sorted(feature["properties"]["code"] for feature in load(GEOMETRY)["features"])
    assert len(geometry_codes) == 650
    assert fixture_codes == geometry_codes


def test_geometry_is_under_one_megabyte():
    assert GEOMETRY.stat().st_size < 1_000_000
