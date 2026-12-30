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

from uk_land_value_tax.land_pattern import LandPattern  # noqa: E402
from uk_land_value_tax.release import DataFile, ReleaseManifest, VerifiedRelease  # noqa: E402
from uk_land_value_tax.sdlt import _RESIDENTIAL_SCALES  # noqa: E402
from uk_land_value_tax.simulate import (  # noqa: E402
    PolicyEngineUKEngine,
    simulate,
    simulate_scenarios,
)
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
        "main_residence_purchase_probability": [0.05, 0.1, 0.0, 0.1],
        "main_residence_first_purchase_share": [0.25, 0.5, 0.0, 0.5],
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


def write(path, household=HOUSEHOLDS, declared=True, people=PEOPLE, year=2024, **claims):
    with pd.HDFStore(path, mode="w") as store:
        store["person"] = people
        store["benunit"] = pd.DataFrame({"benunit_id": people["person_benunit_id"], **claims})
        store["household"] = household
        store["time_period"] = pd.Series([str(year)])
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


def release_of(data_file):
    manifest = ReleaseManifest(
        release="made-up",
        files=(DataFile(name=data_file.name, sha256="0" * 64, role="dataset"),),
        policyengine_version="unused",
        policyengine_uk_version="unused",
        land_dataset_commit="unused",
        illustrative=True,
    )
    return VerifiedRelease(manifest, data_file.parent, {data_file.name: data_file})


@pytest.mark.parametrize(
    "scenario, method", [("A", "annualised"), ("B", "annualised"), ("B", "drawn")]
)
def test_each_scenario_completes_and_balances(data_file, scenario, method):
    result = simulate(
        release_of(data_file), SCENARIOS[scenario], year=2025, home_land_factor=0.933,
        # So few households can't show how far apart the two totals should be.
        sdlt_method=method, allow_sdlt_gap=True,
    )
    change = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
    assert abs(result.arrays["weight"] @ change) < 1e-5 * result.swap.revenue_replaced
    assert 0 < result.supplied_home_land_share < 1
    assert result.data_year == 2024
    assert len(change) == 3  # Northern Ireland is left out.


# Homes worth £400,000 in 2026, with land worth £300,000. Buying one costs a
# first-time buyer £5,000 and anyone else £10,000. In order: an owner who may
# buy; one drawn as a buyer of this home and a £200,000 second home, but with no
# yearly chance; one sure to buy; one sure to buy for the first time; owners in
# Scotland and Wales; a tenant with a long lease; and an owner in Northern Ireland.
OWNER_COLUMNS = {
    "household_weight": 1_000.0,
    "tenure_type": "OWNED_OUTRIGHT",
    "main_residence_value": 400_000.0,
    "main_residence_land_value": 300_000.0,
    "main_residence_land_value_supplied": True,
    "owned_land": 0.0,
    "corporate_wealth": 0.0,
    "council_tax": 1_500.0,
    "council_tax_band": "E",
    "additional_residential_property_purchased": 0.0,
    "rent": 0.0,
    # What stamp duty charges a lease on. policyengine-uk replaced the first input
    # with the second, where -1 means none is given. Each version ignores the other.
    "cumulative_residential_rent": 0.0,
    "new_residential_lease_rent_net_present_value_reported": -1.0,
    "mortgage_interest_repayment": 0.0,
    "mortgage_capital_repayment": 0.0,
}
BUYERS = pd.DataFrame(
    [
        # region, area region, constituency, chance, first-time share, drawn, first home
        ("LONDON", "E12000007", "E14000001", 0.125, 0.25, False, False),
        ("NORTH_WEST", "E12000002", "E14000002", 0.0, 0.0, True, False),
        ("NORTH_WEST", "E12000002", "E14000002", 1.0, 0.0, True, False),
        ("LONDON", "E12000007", "E14000001", 1.0, 1.0, True, True),
        ("SCOTLAND", "S99999999", "S14000001", 0.5, 0.25, True, False),
        ("WALES", "W99999999", "W07000001", 0.5, 0.25, True, False),
        ("LONDON", "E12000007", "E14000001", 0.0, 0.0, False, False),
        ("NORTHERN_IRELAND", "N99999999", "N05000001", 0.5, 0.25, True, False),
    ],
    columns=[
        "region", "region_code_oa", "constituency_code_oa",
        "main_residence_purchase_probability", "main_residence_first_purchase_share",
        "property_purchased", "main_residential_property_purchased_is_first_home",
    ],
).assign(household_id=range(1, 9), **OWNER_COLUMNS)
BUYERS["source_household_key"] = [f"2026:{number}" for number in BUYERS["household_id"]]
BUYERS.loc[1, "additional_residential_property_purchased"] = 200_000.0
BUYERS.loc[6, [
    "tenure_type", "main_residence_value", "main_residence_land_value", "owned_land",
    "rent", "cumulative_residential_rent",
    "new_residential_lease_rent_net_present_value_reported",
]] = ["RENT_PRIVATELY", 0.0, 0.0, 107_187.5, 5_000.0, 130_000.0, 130_000.0]
# All companies belong to Northern Ireland, so no company duty reaches the swap.
BUYERS.loc[7, "corporate_wealth"] = 10_000.0
BUYER_PEOPLE = pd.DataFrame(
    {
        "person_id": range(1, 9),
        "person_benunit_id": range(1, 9),
        "person_household_id": range(1, 9),
        "age": 40,
        "is_household_head": True,
        "employment_income": 60_000.0,
    }
)
# Second homes: 5% of £125,000 and 7% of the next £75,000. Lease: 1% of £5,000.
SECOND_HOME, LEASE = 11_500, 50
PURCHASE_INPUTS = ["main_residence_purchase_probability", "main_residence_first_purchase_share"]


def swap_buyers(path, buyers=BUYERS, scenario="B", **kwargs):
    write(path, buyers, people=BUYER_PEOPLE, year=2026)
    return simulate(
        release_of(path), SCENARIOS[scenario], year=2026,
        land_variable="household_land_value", **kwargs,
    )


def change_in(result):
    return result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]


def test_annualised_stamp_duty_matches_a_hand_worked_swap(tmp_path):
    result = swap_buyers(tmp_path / "buyers.h5")
    # 0.125 x (0.25 x £5,000 + 0.75 x £10,000) is £1,093.75. The second home is
    # charged in full, and Scotland and Wales have no stamp duty land tax.
    np.testing.assert_allclose(
        result.arrays["sdlt_annualised"], [1_093.75, SECOND_HOME, 10_000, 5_000, 0, 0, LEASE]
    )
    np.testing.assert_allclose(result.arrays["council_tax"], 1_500)
    np.testing.assert_array_equal(result.arrays["residential_corporate_sdlt"], 0)
    # £10,500 of council tax and £27,643.75 of stamp duty, on £1,907,187.50 of land.
    assert result.swap.rate == pytest.approx(0.02)
    np.testing.assert_allclose(
        change_in(result), [-3_406.25, 7_000, 5_500, 500, -4_500, -4_500, -593.75], atol=0.01
    )
    assert abs(result.arrays["weight"] @ change_in(result)) < 1e-6 * result.swap.revenue_replaced
    assert result.closed_form_gap < 0.01


def test_the_two_methods_differ_only_by_the_main_home_charge(tmp_path):
    annualised = swap_buyers(tmp_path / "buyers.h5")
    drawn = swap_buyers(tmp_path / "buyers.h5", sdlt_method="drawn")
    np.testing.assert_allclose(
        drawn.arrays["sdlt_annualised"], [0, 10_000 + SECOND_HOME, 10_000, 5_000, 0, 0, LEASE]
    )
    np.testing.assert_allclose(
        annualised.arrays["baseline_net_income"] - drawn.arrays["baseline_net_income"],
        [-1_093.75, 10_000, 0, 0, 0, 0, 0],
        atol=0.01,
    )


def test_every_run_saves_the_main_home_charge_taken_off_income(tmp_path):
    # Not the £11,500 second home, nor the tax buyers pay in Scotland and Wales.
    charged = [0, 10_000, 10_000, 5_000, 0, 0, 0]
    path = tmp_path / "buyers.h5"
    without_chances = BUYERS.drop(columns=PURCHASE_INPUTS)
    for result in (
        swap_buyers(path, without_chances, scenario="A"),
        swap_buyers(path, without_chances, sdlt_method="drawn"),
    ):
        np.testing.assert_allclose(result.arrays["main_home_sdlt_in_income"], charged)
    write(path, BUYERS, people=BUYER_PEOPLE, year=2026)
    both = simulate_scenarios(
        release_of(path), tuple(SCENARIOS.values()), year=2026,
        land_variable="household_land_value",
    )
    # The annualised swap's income has the yearly charge off it instead.
    for result, expected in zip(both, (charged, 0)):
        np.testing.assert_allclose(result.arrays["main_home_sdlt_in_income"], expected)


def test_a_certain_purchase_gives_the_drawn_charge(tmp_path):
    # Chances of 0 and 1 that repeat the draw must repeat its results.
    certain = BUYERS.assign(
        main_residence_purchase_probability=BUYERS["property_purchased"].astype(float),
        main_residence_first_purchase_share=BUYERS[
            "main_residential_property_purchased_is_first_home"
        ].astype(float),
    )
    annualised, drawn = (
        swap_buyers(tmp_path / "buyers.h5", certain, sdlt_method=method)
        for method in ("annualised", "drawn")
    )
    assert annualised.swap.rate == drawn.swap.rate
    # Only the annualised run ranks households on income before the drawn charge.
    ranking = {"equivalised_net_income", "income_tenth", "main_home_sdlt_in_income"}
    for name in drawn.arrays.keys() - ranking:
        np.testing.assert_array_equal(annualised.arrays[name], drawn.arrays[name], err_msg=name)
    added = annualised.arrays["equivalised_net_income"] - drawn.arrays["equivalised_net_income"]
    # A second home's charge is in sdlt_annualised but isn't added back.
    assert (added >= 0).all() and added.any()
    assert not added[drawn.arrays["sdlt_annualised"] == 0].any()


def test_mhclgs_pattern_moves_only_english_main_home_land_and_keeps_the_rates(tmp_path):
    # Four English owners have £300,000 each. London's can hold £360,000, so the
    # North West's keep £240,000 each, and not the £150,000 of the first scaling.
    authorities = ["E1", "E2", "E2", "E1", "S1", "W1", "E1", "N1"]
    path = write(
        tmp_path / "buyers.h5", BUYERS.assign(la_code_oa=authorities), people=BUYER_PEOPLE, year=2026
    )
    pattern = LandPattern("mhclg", "0" * 64, {"E1": 1.5, "E2": 0.5})
    central, moved = (
        run(path, year=2026, **options).calculate("household_land_value")
        for options in ({}, {"land_pattern": pattern})
    )
    np.testing.assert_allclose(moved - central, [6e4, -6e4, -6e4, 6e4, 0, 0, 0, 0], atol=0.1)
    main, [result] = (
        simulate_scenarios(
            release_of(path), (SCENARIOS["A"],), year=2026,
            land_variable="household_land_value", **options,
        )
        for options in ({}, {"land_pattern": pattern})
    )
    assert result.swap.rate == pytest.approx(main[0].swap.rate)
    both_rates = [
        simulate_scenarios(
            release_of(path), (SCENARIOS["B"],), year=2026, sdlt_method="drawn",
            land_variable="household_land_value", **options,
        )[0].swap.rate
        for options in ({}, {"land_pattern": pattern})
    ]
    assert both_rates[1] == pytest.approx(both_rates[0])
    assert result.land_pattern_effect == pytest.approx({"land_over_limit_share": 0.15, "scale": 1.6})
    np.testing.assert_allclose(
        change_in(result) - change_in(main[0]), -result.swap.rate * (moved - central)[:7], atol=0.01
    )


@pytest.mark.parametrize("column", PURCHASE_INPUTS)
def test_a_file_without_a_purchase_input_stops_the_annualised_swap(tmp_path, column):
    with pytest.raises(ValueError, match=f"{column}.*dataset lacks"):
        swap_buyers(tmp_path / "buyers.h5", BUYERS.drop(columns=column))


def test_the_council_tax_swap_ignores_the_purchase_inputs(tmp_path):
    first, *others = (
        swap_buyers(tmp_path / "buyers.h5", buyers, scenario="A", sdlt_method=method)
        for buyers in (BUYERS, BUYERS.drop(columns=PURCHASE_INPUTS))
        for method in ("annualised", "drawn")
    )
    for other in others:
        assert other.swap.rate == first.swap.rate
        for name, values in first.arrays.items():
            np.testing.assert_array_equal(other.arrays[name], values, err_msg=name)


def test_a_main_home_bought_at_another_price_stops_the_annualised_swap(tmp_path):
    prices = BUYERS["property_purchased"] * 350_000.0
    with pytest.raises(ValueError, match="must be its value"):
        swap_buyers(
            tmp_path / "buyers.h5", BUYERS.assign(main_residential_property_purchased=prices)
        )


def test_the_reform_covers_every_residential_bracket():
    from policyengine_uk.system import system

    residential = system.parameters.gov.hmrc.stamp_duty.residential
    for scale, count in _RESIDENTIAL_SCALES.items():
        node = residential
        for part in scale.split("."):
            node = getattr(node, part)
        assert len(node.brackets) == count, scale


def test_abolishing_council_tax_keeps_the_welsh_energy_payment(tmp_path):
    # Band F, so the £100 comes only through Council Tax Reduction. policyengine-uk
    # before 3.12.3 stopped it with council tax, which stopped the run.
    path = write(
        tmp_path / "reduction.h5",
        BUYERS.assign(council_tax_band="F"),
        people=BUYER_PEOPLE.assign(employment_income=[60_000.0] * 5 + [0.0] + [60_000.0] * 2),
        year=2026,
        would_claim_council_tax_reduction=True,
        would_claim_uc=False,
    )
    result = simulate(release_of(path), SCENARIOS["A"], year=2026)
    assert result.arrays["council_tax"][5] == 0  # The reduction covers the whole bill.
    assert run(path, year=2026).calculate("household_energy_payment")[5] == 100
    assert result.closed_form_gap < 0.01
