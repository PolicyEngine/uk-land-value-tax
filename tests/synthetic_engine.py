"""An illustrative synthetic stand-in for policyengine-uk, for tests only.

It holds a handful of made-up households cloned the way Microcosm UK clones
survey households (``household_id = source_id + clone_index * 100``) and
answers ``calculate`` with simple closed-form arithmetic. Like the real
engine it stores money as 32-bit floats and adds net income in the same order.
Nothing here runs the real engine or reads real data.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ILLUSTRATIVE = True
SYNTHETIC_CLONE_ID_MULTIPLIER = 100

ABOLISH_COUNCIL_TAX = "gov.contrib.abolish_council_tax"
# The model's registry of household net income's taxes (-1) and benefits (+1),
# with the switch, if any, that takes each one out.
BUDGET_TERMS = {
    "expected_sdlt": (-1, None),
    "corporate_sdlt": (-1, None),
    "council_tax": (-1, ABOLISH_COUNCIL_TAX),
    "high_value_council_tax_surcharge": (-1, ABOLISH_COUNCIL_TAX),
    "domestic_rates": (-1, None),
    "income_tax": (-1, None),
    "LVT": (-1, None),
    "council_tax_benefit": (1, ABOLISH_COUNCIL_TAX),
    "universal_credit": (1, None),
}

# Columns the synthetic dataset can carry outside the model's variables; a
# column absent from the frame reads as None, as in a real dataset.
DATASET_COLUMNS = (
    "household_id",
    "constituency_code_oa",
    "clone_index",
    "region_code_oa",
    "source_household_id",
    "source_year",
    "source_household_key",
    "main_residence_purchase_probability",
    "main_residence_first_purchase_share",
    "domestic_rates",
)


def synthetic_microcosm_households() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Three synthetic survey households, each cloned into two constituencies."""
    sources = [
        # id, region, tenure, market income, council tax, reduction, surcharge,
        # sdlt, land, gross. The third household's reduction exceeds its bill.
        (1, "LONDON", "OWNED_OUTRIGHT", 50_000.0, 2_000.0, 0.0, 250.0, 500.0, 300_000.0, 50_000.0),
        (2, "WALES", "RENT_PRIVATELY", 20_000.0, 1_500.0, 300.0, 0.0, 0.0, 0.0, 22_000.0),
        (3, "LONDON", "RENT_FROM_HA", 9_000.0, 600.0, 800.0, 0.0, 0.0, 50_000.0, 16_000.0),
    ]
    clone_constituencies = {
        1: ["E14000001", "E14000002"],
        2: ["W07000001", "W07000001"],
        3: ["E14000002", "E14000001"],
    }
    rows = []
    for (
        source_id, region, tenure, market, council_tax, reduction, surcharge, sdlt, land, gross
    ) in sources:
        for clone_index, constituency in enumerate(clone_constituencies[source_id]):
            rows.append(
                {
                    "household_id": source_id + clone_index * SYNTHETIC_CLONE_ID_MULTIPLIER,
                    "clone_index": clone_index,
                    "constituency_code_oa": constituency,
                    "household_weight": 10.0 * source_id,
                    "region": region,
                    "tenure_type": tenure,
                    "household_market_income": market,
                    "pension_contributions": 0.04 * market,
                    "income_tax": 0.1 * market,
                    "universal_credit": 4_000.0 if source_id == 3 else 0.0,
                    "equiv_household_net_income": market / 1.2,
                    "household_equivalisation_bhc": 1.2,
                    "total_wealth": land + gross,
                    "council_tax": council_tax,
                    "council_tax_benefit": reduction,
                    "high_value_council_tax_surcharge": surcharge,
                    "stamp_duty_land_tax": sdlt,
                    "non_residential_sdlt": 0.0,
                    "corporate_sdlt": 0.0,
                    # Only the owner may buy, a quarter first-time. Both its clones are
                    # drawn as buyers, so the chance is high enough to match.
                    "main_residence_purchase_probability": 0.8 if source_id == 1 else 0.0,
                    "main_residence_first_purchase_share": 0.25 if source_id == 1 else 0.0,
                    "household_land_value": land,
                    # The first household's home land is supplied by the dataset.
                    "main_residence_land_value": 200_000.0 if source_id == 1 else 0.0,
                    "main_residence_land_value_supplied": source_id == 1,
                    "corporate_land_value": 1_000.0,
                    "household_gross_income": gross,
                }
            )
    households = pd.DataFrame(rows)
    households["land_value"] = (
        households["household_land_value"] + households["corporate_land_value"]
    )

    people = []
    for household_id, source in zip(households["household_id"], households["household_id"] % 100):
        head_age = {1: 70, 2: 30, 3: 45}[int(source)]
        people.append({"household_id": household_id, "age": head_age, "is_household_head": True})
        people.append({"household_id": household_id, "age": 8, "is_household_head": False})
    persons = pd.DataFrame(people)
    persons["is_SP_age"] = persons["age"] >= 66
    return households, persons


class SyntheticRun:
    data_year = 2023

    def __init__(self, households, persons, reform):
        self.households = households
        self.persons = persons
        self.reform = dict(reform or {})

    def _lvt(self):
        household_rate = self.reform.get(
            "gov.contrib.ubi_center.land_value_tax.household_rate", 0.0
        )
        rate = self.reform.get("gov.contrib.ubi_center.land_value_tax.rate", 0.0)
        # A Python rate times a 32-bit column rounds both the rate and the tax.
        return household_rate * self.calculate("household_land_value") + rate * self.calculate(
            "land_value"
        )

    def corporate_sdlt_revenues(self):
        path = "gov.hmrc.stamp_duty.statistics.residential.corporate.revenue"
        return self.reform.get(path, 75.0), 25.0

    def calculate(self, variable, map_to="household"):
        if map_to == "person":
            return self.persons[variable].to_numpy()
        values = self._formula(variable)
        return values.astype(np.float32) if values.dtype.kind == "f" else values

    def _formula(self, variable):
        if variable == "LVT":
            return self._lvt()
        if variable == "sdlt_liable":
            return ~self.households["region"].isin(["WALES", "SCOTLAND"]).to_numpy()
        if variable == "sdlt_on_residential_property_transactions":
            if "gov.hmrc.stamp_duty.residential.purchase.main.first.rate[0].rate" in self.reform:
                return np.zeros(len(self.households))
            return self.households["stamp_duty_land_tax"].to_numpy()
        if variable == "main_residential_property_purchased":
            return (self.households["stamp_duty_land_tax"] > 0).to_numpy(float)
        if variable == "main_residence_value":
            return np.ones(len(self.households))
        if variable in (
            "main_residential_property_purchased_is_first_home",
            "additional_residential_property_purchased",
        ):
            return np.zeros(len(self.households))
        if variable == "main_residence_sdlt_if_other_purchase":
            # The tax this year's buyers pay, and £500 for anyone else.
            if "gov.hmrc.stamp_duty.residential.purchase.main.first.rate[0].rate" in self.reform:
                return np.zeros(len(self.households))
            charge = self.households["stamp_duty_land_tax"].to_numpy()
            return self.calculate("sdlt_liable") * np.where(charge > 0, charge, 500.0)
        if variable == "main_residence_sdlt_if_first_purchase":
            return self.calculate("main_residence_sdlt_if_other_purchase") / 2
        if variable == "annualised_main_residence_sdlt":
            chance = self.households["main_residence_purchase_probability"].to_numpy()
            share = self.households["main_residence_first_purchase_share"].to_numpy()
            return chance * (
                share * self.calculate("main_residence_sdlt_if_first_purchase")
                + (1 - share) * self.calculate("main_residence_sdlt_if_other_purchase")
            )
        if variable == "sdlt_on_non_residential_property_transactions":
            return self.households["non_residential_sdlt"].to_numpy()
        if variable.startswith("sdlt_on_"):
            return np.zeros(len(self.households))
        if variable in ("expected_sdlt", "stamp_duty_land_tax"):
            return self.calculate("sdlt_liable") * (
                self.calculate("sdlt_on_residential_property_transactions")
                + self.calculate("sdlt_on_non_residential_property_transactions")
            )
        if variable == "shareholding":
            return self.households["corporate_sdlt"].to_numpy() / 100
        if variable == "corporate_sdlt":
            return self.calculate("shareholding") * sum(self.corporate_sdlt_revenues())
        if variable in ("household_tax", "household_benefits"):
            wanted = -1 if variable == "household_tax" else 1
            terms = [term for term, sign in self.budget_terms().items() if sign == wanted]
            return sum(self.calculate(term).astype(np.float64) for term in terms)
        if variable == "household_net_income":
            gross = self.calculate("household_market_income") + self.calculate("household_benefits")
            after_tax = gross - self.calculate("household_tax")
            # Pension contributions are per person, so they come off in 64 bits.
            return after_tax.astype(np.float64) - self.calculate("pension_contributions")
        if variable == "domestic_rates" and variable not in self.households:
            return np.zeros(len(self.households))
        if variable == "is_SP_age":
            counts = self.persons.groupby("household_id")["is_SP_age"].sum()
            return counts.reindex(self.households["household_id"]).to_numpy()
        return self.households[variable].to_numpy()

    def budget_terms(self):
        # As in the real model, a dropped term keeps its raw amounts.
        return {
            term: sign for term, (sign, switch) in BUDGET_TERMS.items()
            if not self.reform.get(switch)
        }

    def terms_dropped_by(self, switch):
        return {term: sign for term, (sign, drop) in BUDGET_TERMS.items() if drop == switch}

    def household_column(self, column):
        if column not in DATASET_COLUMNS or column not in self.households.columns:
            return None
        return self.households[column].to_numpy()


class SyntheticEngine:
    """Records every run request and answers from the synthetic households."""

    def __init__(self, households=None, persons=None, reform_households=None):
        default_households, default_persons = synthetic_microcosm_households()
        self.households = default_households if households is None else households
        self.persons = default_persons if persons is None else persons
        self.reform_households = reform_households
        self.calls = []

    def run(
        self, dataset_path, *, year, dataset_year, reform, home_land_factor=1.0,
        zero_domestic_rates=False,
    ):
        self.calls.append(
            {
                "dataset_path": dataset_path,
                "year": year,
                "dataset_year": dataset_year,
                "reform": None if reform is None else dict(reform),
                "home_land_factor": home_land_factor,
            }
        )
        households = self.households
        if reform is not None and self.reform_households is not None:
            households = self.reform_households
        if zero_domestic_rates:
            households = households.assign(domestic_rates=0.0)
        return SyntheticRun(households, self.persons, reform)


def with_northern_ireland(households: pd.DataFrame) -> pd.DataFrame:
    """The first source household moved to Northern Ireland, with a £900 rates bill."""
    here = households["household_id"] % SYNTHETIC_CLONE_ID_MULTIPLIER == 1
    columns = ["region", "constituency_code_oa", "council_tax",
               "high_value_council_tax_surcharge"]
    households = households.copy()
    households.loc[here, columns] = ["NORTHERN_IRELAND", "N05000001", 0.0, 0.0]
    return households.assign(domestic_rates=np.where(here, 900.0, 0.0))


def council_tax_removed(households: pd.DataFrame) -> pd.Series:
    return (
        households["council_tax"]
        + households["high_value_council_tax_surcharge"]
        - households["council_tax_benefit"]
    )


def expected_rate(households: pd.DataFrame, replaces_sdlt: bool) -> float:
    weights = households["household_weight"].to_numpy()
    replaced = council_tax_removed(households).to_numpy()
    if replaces_sdlt:
        replaced = (
            replaced
            + households["stamp_duty_land_tax"].to_numpy()
            + 0.75 * households["corporate_sdlt"].to_numpy()
        )
    land = households["land_value"].to_numpy()
    return float(np.dot(weights, replaced) / np.dot(weights, land))
