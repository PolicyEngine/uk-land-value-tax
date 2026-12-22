"""The engine adapter against the installed policyengine-uk, on made-up households.

Skipped unless the ``simulation`` extra is installed.
"""

import json

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("policyengine_uk")
h5py = pytest.importorskip("h5py")

from policyengine_uk.data.isa_income import (  # noqa: E402
    ADDITIVE_CONTRACT,
    ISA_INCOME_CONTRACT_KEY,
)

from uk_land_value_tax.release import DataFile, ReleaseManifest, VerifiedRelease  # noqa: E402
from uk_land_value_tax.simulate import PolicyEngineUKEngine, simulate  # noqa: E402
from uk_land_value_tax.swap import SCENARIOS  # noqa: E402

HOUSEHOLDS = pd.DataFrame(
    {
        "household_id": [1, 2, 3, 4],
        "household_weight": [1_000.0] * 4,
        "region": ["LONDON", "NORTH_WEST", "SCOTLAND", "NORTHERN_IRELAND"],
        "region_code_oa": ["E12000007", "E12000002", "S99999999", "N99999999"],
        "constituency_code_oa": ["E14000001", "E14000002", "S14000001", "N05000001"],
        "source_household_key": ["2024:1", "2024:2", "2024:3", "2024:4"],
        "tenure_type": ["OWNED_OUTRIGHT", "OWNED_OUTRIGHT", "RENT_FROM_COUNCIL", "OWNED_OUTRIGHT"],
        "main_residence_value": [500_000.0, 200_000.0, 0.0, 150_000.0],
        "main_residence_land_value": [300_000.0, 0.0, 0.0, 0.0],
        "main_residence_land_value_supplied": [True, False, False, False],
        "owned_land": [0.0, 10_000.0, 0.0, 0.0],
        "corporate_wealth": [40_000.0, 5_000.0, 0.0, 0.0],
        "council_tax": [2_000.0, 1_500.0, 1_200.0, 0.0],
        "council_tax_band": ["E", "C", "B", "A"],
        "property_purchased": [True, False, False, False],
        "rent": [0.0, 0.0, 5_000.0, 0.0],
        "mortgage_interest_repayment": [0.0] * 4,
        "mortgage_capital_repayment": [0.0] * 4,
    }
)
PEOPLE = pd.DataFrame(
    {
        "person_id": [1, 2, 3, 4],
        "person_benunit_id": [1, 2, 3, 4],
        "person_household_id": [1, 2, 3, 4],
        "age": [70, 40, 35, 50],
        "is_household_head": [True] * 4,
        "employment_income": [0.0, 30_000.0, 15_000.0, 20_000.0],
        "savings_interest_income": [8_000.0, 0.0, 0.0, 0.0],
        "tax_free_savings_income": [5_000.0, 0.0, 0.0, 0.0],
    }
)


def write(path, household=HOUSEHOLDS, declared=True):
    with pd.HDFStore(path, mode="w") as store:
        store["person"] = PEOPLE
        store["benunit"] = pd.DataFrame({"benunit_id": [1, 2, 3, 4]})
        store["household"] = household
        store["time_period"] = pd.Series(["2024"])
    if declared:
        with h5py.File(path, "a") as file:
            file.attrs[ISA_INCOME_CONTRACT_KEY] = json.dumps(ADDITIVE_CONTRACT)
    return path


@pytest.fixture(scope="module")
def data_file(tmp_path_factory):
    return write(tmp_path_factory.mktemp("made-up") / "households.h5")


def run(path, year=2024, **kwargs):
    return PolicyEngineUKEngine().run(path, year=year, reform=None, **{"dataset_year": None, **kwargs})


def test_the_files_isa_declaration_holds(data_file):
    # Savings interest excludes the £5,000 of ISA interest, so both count.
    # Scaling land rewrites the household table, and must keep the declaration.
    for factor in (1.0, 0.933):
        income = run(data_file, home_land_factor=factor).calculate("household_market_income")
        assert income[0] == pytest.approx(13_000)


def test_amounts_are_uprated_from_the_files_own_year(data_file):
    before = run(data_file).calculate("council_tax")
    after = run(data_file, year=2028).calculate("council_tax")
    assert (after[:3] > 1.05 * before[:3]).all()


def test_a_manifest_year_that_differs_from_the_file_stops_the_run(data_file):
    with pytest.raises(ValueError, match="the file holds 2024"):
        run(data_file, dataset_year=2028)


def test_the_home_land_factor_scales_property_land_only(data_file):
    central, scaled = run(data_file), run(data_file, home_land_factor=0.933)
    owned = HOUSEHOLDS["owned_land"].to_numpy()
    direct = central.calculate("household_land_value")
    assert direct[0] == pytest.approx(300_000)
    assert direct[1] > owned[1]
    np.testing.assert_allclose(
        scaled.calculate("household_land_value"), 0.933 * (direct - owned) + owned, rtol=1e-6
    )
    np.testing.assert_array_equal(
        scaled.calculate("corporate_land_value"), central.calculate("corporate_land_value")
    )


def test_the_home_land_factor_scales_every_regions_share(data_file):
    def shares(factor):
        system = run(data_file, home_land_factor=factor)._simulation.tax_benefit_system
        node = system.parameters("2024").household.wealth.land.intensity.property_wealth_by_region
        return {region: node[region] for region in node}

    central, scaled = shares(1.0), shares(0.933)
    assert len(central) == 13  # Twelve regions and UNKNOWN.
    assert scaled == pytest.approx({region: 0.933 * share for region, share in central.items()})


def test_a_file_without_its_isa_declaration_stops_the_run(tmp_path):
    with pytest.raises(ValueError, match="ISA interest"):
        run(write(tmp_path / "undeclared.h5", declared=False))


def test_land_values_without_their_flag_stop_the_run(tmp_path):
    unflagged = HOUSEHOLDS.drop(columns="main_residence_land_value_supplied")
    with pytest.raises(ValueError, match="main_residence_land_value_supplied"):
        run(write(tmp_path / "unflagged.h5", unflagged))


@pytest.mark.parametrize("scenario", ["A", "B"])
def test_each_scenario_completes_and_balances(data_file, scenario):
    manifest = ReleaseManifest(
        release="made-up",
        files=(DataFile(name=data_file.name, sha256="0" * 64, role="dataset"),),
        policyengine_version="unused",
        policyengine_uk_version="unused",
        land_dataset_commit="unused",
        illustrative=True,
    )
    release = VerifiedRelease(manifest, data_file.parent, {data_file.name: data_file})
    result = simulate(release, SCENARIOS[scenario], year=2025, home_land_factor=0.933)
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    assert abs(result.arrays["weight"] @ change) < 1e-5 * result.swap.revenue_replaced
    assert 0 < result.supplied_home_land_share < 1
    assert result.data_year == 2024
    assert len(change) == 3  # Northern Ireland is left out.
