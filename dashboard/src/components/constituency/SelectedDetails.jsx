import { GROUPS } from "../../lib/constituency/contract";
import { getMeasure, NOT_MODELLED_MESSAGE, thresholdLabel, ZERO_CHANGE_MESSAGE } from "../../lib/constituency/measures";
import { GB_CODE, GB_NAME, isNorthernIreland, regionFor, REGION_NAMES } from "../../lib/constituency/regions";
import Figure from "./Figure";

const AVERAGE = getMeasure("average_change");
const CHANGES = ["average_change", "relative_change"];

function Comparison({ title, places, figures, measure, zeroNationally }) {
  return (
    <div className="grid gap-2 border-b border-slate-200 py-4 text-sm md:grid-cols-4">
      <h5 className="font-semibold text-slate-800">{title}</h5>
      <dl className="grid gap-3 sm:grid-cols-3 md:col-span-3">
        {places.map(({ level, name }, i) => (
          <div key={level}>
            <dt className="mb-1 text-xs font-medium text-slate-600">{name}</dt>
            <dd>
              {level === "national" && zeroNationally
                ? <span className="block text-sm text-slate-800">{ZERO_CHANGE_MESSAGE}</span>
                : <Figure figure={figures[i]} measure={measure} />}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

// Constituencies have overall results only, so show the groups for the
// region and for Great Britain.
function RegionGroups({ kind, levels, seat, region, national, scenario, measure }) {
  const income = kind === "income";
  return (
    <section className="mt-6">
      <h4 className="font-semibold text-slate-900">{income ? "Income" : "Wealth"} groups in the region: {region.name}</h4>
      <p className="mt-1 text-sm leading-6 text-slate-600">
        These figures cover the whole region, not {seat.name} on its own. We don’t publish groups for single constituencies.
      </p>
      <p className="mt-1 text-sm leading-6 text-slate-600">
        Groups are UK-wide tenths 1 to 3, 4 to 7 and 8 to 10, ranked before the reform by{" "}
        {income ? "net income adjusted for household size and composition" : "household wealth"}.
      </p>
      <p className="mt-2 text-sm font-medium">{scenario.label}: {measure.label}</p>
      {GROUPS.map((group) => (
        <Comparison
          key={group}
          title={group[0].toUpperCase() + group.slice(1)}
          places={[region, national]}
          figures={[
            levels[`region_by_${kind}`].get(`${region.code}|${group}`)[measure.id],
            levels[`national_by_${kind}_group`].get(`${national.code}|${group}`)[measure.id],
          ]}
          measure={measure}
        />
      ))}
    </section>
  );
}

export default function SelectedDetails({ data, code, scenario, measure }) {
  if (isNorthernIreland(code)) {
    return (
      <p className="mt-3 text-sm text-slate-600">
        <strong>{NOT_MODELLED_MESSAGE}.</strong> We do not model domestic rates in Northern Ireland.
      </p>
    );
  }
  const levels = data.byReform.get(scenario.reform);
  const regionCode = regionFor(code);
  const seat = { level: "constituency", code, name: levels.constituency.get(code).name };
  const region = { level: "region", code: regionCode, name: REGION_NAMES[regionCode] };
  const national = { level: "national", code: GB_CODE, name: GB_NAME };
  const places = [seat, region, national];
  // Compare the swaps on the average, or on the chosen measure if the release
  // has no averages.
  const main = data.outcomes.includes(AVERAGE.id) ? AVERAGE : measure;

  // Great Britain's average is withheld in every release, because gains and
  // losses cancel out. Every swap raises the same revenue as the taxes it
  // replaces, so that zero is no secret.
  function overall({ reform }, title, shown) {
    const results = data.byReform.get(reform);
    const figures = places.map((place) => results[place.level].get(place.code)[shown.id]);
    return (
      <Comparison
        key={reform}
        title={title}
        places={places}
        figures={figures}
        measure={shown}
        zeroNationally={CHANGES.includes(shown.id) && figures.at(-1).tier === "withheld"}
      />
    );
  }

  return (
    <>
      <section className="mt-4">
        <h4 className="font-semibold text-slate-900">{main === AVERAGE ? "Average change per household (£ a year)" : main.label}</h4>
        {data.meta.scenarios.map((item) => overall(item, item.label, main))}
      </section>
      {measure !== main ? (
        <section className="mt-6">
          <h4 className="font-semibold text-slate-900">{scenario.label}</h4>
          {overall(scenario, measure.label, measure)}
        </section>
      ) : null}
      {["income", "wealth"].map((kind) => (
        <RegionGroups
          key={kind}
          kind={kind}
          levels={levels}
          seat={seat}
          region={region}
          national={national}
          scenario={scenario}
          measure={measure}
        />
      ))}
    </>
  );
}

const BANDS = { "<10": "fewer than 10", "10–29": "10 to 29", "30+": "30 or more" };

export function AboutData({ meta, scenario, preview, figure }) {
  const items = preview ? [["Microcosm commit", preview.microcosm_commit]] : [
    ["Scenario", scenario.label],
    ["Year", scenario.year],
    ["Land value tax rate", scenario.lvt_rate.toLocaleString("en-GB", { style: "percent", maximumFractionDigits: 4 })],
    ["Microcosm release", meta.microcosm_release],
    ["PolicyEngine", meta.engine.policyengine],
    ["PolicyEngine UK", meta.engine.policyengine_uk],
    ["Land dataset", meta.land_dataset_commit],
    ["Built", meta.built_at],
  ];
  return (
    <details className="mt-5 text-sm leading-6 text-slate-600">
      <summary className="cursor-pointer font-medium">About this data</summary>
      {meta ? (
        <div className="mt-2 space-y-1">
          <p>
            Each estimate uses the survey households assigned to that area. The page shows the band it falls in. The download has the estimate and its 90% interval, which shows sampling uncertainty.
            A gain or loss means a change in net income of more than {thresholdLabel(meta)} a year.
          </p>
          <p>{meta.disclosure.noise
            ? "Small random adjustments were added to protect survey respondents."
            : "No random adjustments were added to the figures."}</p>
          {figure?.support_band ? (
            <p>The selected band is based on {BANDS[figure.support_band]} survey households.</p>
          ) : null}
        </div>
      ) : null}
      <dl className="mt-3 grid gap-x-4 gap-y-1 sm:grid-cols-[auto_minmax(0,1fr)]">
        {items.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="font-medium">{label}</dt>
            <dd className="text-slate-700">{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
