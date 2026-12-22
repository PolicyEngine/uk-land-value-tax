"""An illustrative synthetic stand-in for policyengine-uk, for tests only.

It holds a handful of made-up households cloned the way Microcosm UK clones
survey households (``household_id = source_id + clone_index * 100``) and
answers ``calculate`` with simple closed-form arithmetic. Nothing here runs
the real engine or reads real data.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ILLUSTRATIVE = True
SYNTHETIC_CLONE_ID_MULTIPLIER = 100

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
)


def synthetic_microcosm_households() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Three synthetic survey households, each cloned into two constituencies."""
    sources = [
        # id, region, tenure, net income, council tax bill, surcharge, sdlt,
        # land, gross
        (1, "LONDON", "OWNED_OUTRIGHT", 40_000.0, 2_000.0, 250.0, 500.0, 300_000.0, 50_000.0),
        (2, "WALES", "RENT_PRIVATELY", 20_000.0, 1_200.0, 0.0, 0.0, 0.0, 22_000.0),
        (3, "LONDON", "RENT_FROM_HA", 15_000.0, 600.0, 0.0, 0.0, 50_000.0, 16_000.0),
    ]
    clone_constituencies = {
        1: ["E14000001", "E14000002"],
        2: ["W07000001", "W07000001"],
        3: ["E14000002", "E14000001"],
    }
    rows = []
    for source_id, region, tenure, net, council_tax, surcharge, sdlt, land, gross in sources:
        for clone_index, constituency in enumerate(clone_constituencies[source_id]):
            rows.append(
                {
                    "household_id": source_id + clone_index * SYNTHETIC_CLONE_ID_MULTIPLIER,
                    "clone_index": clone_index,
                    "constituency_code_oa": constituency,
                    "household_weight": 10.0 * source_id,
                    "region": region,
                    "tenure_type": tenure,
                    "household_net_income": net,
                    "equiv_household_net_income": net / 1.2,
                    "total_wealth": land + gross,
                    "council_tax": council_tax,
                    "council_tax_benefit": 0.0,
                    "high_value_council_tax_surcharge": surcharge,
                    "scottish_high_value_council_tax": 0.0,
                    "stamp_duty_land_tax": sdlt,
                    "corporate_sdlt": 0.0,
                    "universal_credit": 0.0,
                    "household_land_value": land,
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
    def __init__(self, households, persons, reform, single_precision=False):
        self.single_precision = single_precision
        self.households = households
        self.persons = persons
        self.reform = dict(reform or {})

    def _lvt(self):
        household_rate = self.reform.get(
            "gov.contrib.ubi_center.land_value_tax.household_rate", 0.0
        )
        rate = self.reform.get("gov.contrib.ubi_center.land_value_tax.rate", 0.0)
        return (
            household_rate * self.households["household_land_value"].to_numpy()
            + rate * self.households["land_value"].to_numpy()
        )

    def corporate_sdlt_revenues(self):
        path = "gov.hmrc.stamp_duty.statistics.residential.corporate.revenue"
        return self.reform.get(path, 75.0), 25.0

    def calculate(self, variable, map_to="household"):
        values = np.asarray(self._calculate(variable, map_to))
        # The real engine stores every money amount as a 32-bit float.
        if self.single_precision and values.dtype.kind == "f":
            return values.astype(np.float32)
        return values

    def _calculate(self, variable, map_to):
        if map_to == "person":
            return self.persons[variable].to_numpy()
        if variable == "LVT":
            return self._lvt()
        if variable == "sdlt_liable":
            return ~self.households["region"].isin(["WALES", "SCOTLAND"]).to_numpy()
        if variable == "sdlt_on_residential_property_transactions":
            if "gov.hmrc.stamp_duty.residential.purchase.main.first.rate[0].rate" in self.reform:
                return np.zeros(len(self.households))
            return self.households["stamp_duty_land_tax"].to_numpy()
        if variable.startswith("sdlt_on_"):
            return np.zeros(len(self.households))
        if variable in ("expected_sdlt", "stamp_duty_land_tax"):
            return self.calculate("sdlt_liable") * self.calculate(
                "sdlt_on_residential_property_transactions"
            )
        if variable == "shareholding":
            return self.households["corporate_sdlt"].to_numpy() / 100
        if variable == "corporate_sdlt":
            return self.calculate("shareholding") * sum(self.corporate_sdlt_revenues())
        if variable in ("household_market_income", "pension_contributions"):
            return np.zeros(len(self.households))
        if variable in ("household_tax", "household_benefits"):
            sign = 1 if variable == "household_benefits" else -1
            terms = [name for name, value in self.budget_terms().items() if value == sign]
            return sum(self.calculate(name) for name in terms)
        if variable == "household_net_income":
            net = self.households["household_net_income"].to_numpy().copy()
            if self.reform.get("gov.contrib.abolish_council_tax"):
                net += self.households["council_tax"].to_numpy()
                net += self.households["high_value_council_tax_surcharge"].to_numpy()
                net += self.households["scottish_high_value_council_tax"].to_numpy()
                net -= self.households["council_tax_benefit"].to_numpy()
            for tax in ("stamp_duty_land_tax", "corporate_sdlt"):
                net += self.households[tax].to_numpy() - self.calculate(tax)
            return net - self._lvt()
        if variable == "is_SP_age":
            counts = self.persons.groupby("household_id")["is_SP_age"].sum()
            return counts.reindex(self.households["household_id"]).to_numpy()
        return self.households[variable].to_numpy()

    def council_tax_terms(self, *, abolished):
        if self.reform.get("gov.contrib.abolish_council_tax", False) != abolished:
            raise ValueError("the reform has not removed council tax")
        return {
            "council_tax": 1,
            "high_value_council_tax_surcharge": 1,
            "scottish_high_value_council_tax": 1,
            "council_tax_benefit": -1,
        }

    def budget_terms(self):
        terms = {"LVT": -1, "expected_sdlt": -1, "corporate_sdlt": -1, "universal_credit": 1}
        if not self.reform.get("gov.contrib.abolish_council_tax"):
            council_tax = self.council_tax_terms(abolished=False)
            terms.update({name: -sign for name, sign in council_tax.items()})
        return terms

    def household_column(self, column):
        if column not in DATASET_COLUMNS or column not in self.households.columns:
            return None
        return self.households[column].to_numpy()


class SyntheticEngine:
    """Records every run request and answers from the synthetic households."""

    def __init__(
        self, households=None, persons=None, reform_households=None, single_precision=False
    ):
        self.single_precision = single_precision
        default_households, default_persons = synthetic_microcosm_households()
        self.households = default_households if households is None else households
        self.persons = default_persons if persons is None else persons
        self.reform_households = reform_households
        self.calls = []

    def run(self, dataset_path, *, year, dataset_year, reform):
        self.calls.append(
            {
                "dataset_path": dataset_path,
                "year": year,
                "dataset_year": dataset_year,
                "reform": None if reform is None else dict(reform),
            }
        )
        households = self.households
        if reform is not None and self.reform_households is not None:
            households = self.reform_households
        return SyntheticRun(households, self.persons, reform, self.single_precision)


def expected_rate(households: pd.DataFrame, replaces_sdlt: bool) -> float:
    weights = households["household_weight"].to_numpy()
    replaced = (
        households["council_tax"].to_numpy()
        + households["high_value_council_tax_surcharge"].to_numpy()
        + households["scottish_high_value_council_tax"].to_numpy()
        - households["council_tax_benefit"].to_numpy()
    )
    if replaces_sdlt:
        replaced = (
            replaced
            + households["stamp_duty_land_tax"].to_numpy()
            + 0.75 * households["corporate_sdlt"].to_numpy()
        )
    land = households["land_value"].to_numpy()
    return float(np.dot(weights, replaced) / np.dot(weights, land))
