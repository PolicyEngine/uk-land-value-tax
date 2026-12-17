import { GROUP_OUTCOMES, GROUPS } from "../../lib/constituency/contract";
import { getMeasure, NOT_MODELLED_MESSAGE } from "../../lib/constituency/measures";
import { GB_CODE, GB_NAME, isNorthernIreland, regionFor, REGION_NAMES } from "../../lib/constituency/regions";
import Figure from "./Figure";

const AVERAGE = getMeasure("average_change");
const PART_LABELS = {
  council_tax: "Council tax removed",
  stamp_duty: "Residential stamp duty land tax removed",
  land_value_tax: "Land value tax",
  other: "Other changes",
};
const TENTHS = { lower: [1, 2, 3], middle: [4, 5, 6, 7], upper: [8, 9, 10] };

function comparison(levels, places, measure, group, kind) {
  return places.map(({ level, code }) => {
    const grouped = level === "national" ? `national_by_${kind}_group` : `${level}_by_${kind}`;
    const rows = levels[group ? grouped : level];
    return rows?.get(group ? `${code}|${group}` : code)?.[measure.id];
  });
}

function Comparison({ title, places, figures, measure, fallback, tenths }) {
  return (
    <div className="grid gap-2 border-b border-slate-200 py-4 text-sm md:grid-cols-4">
      <h5 className="font-semibold text-slate-800">{title}</h5>
      <dl className="grid gap-3 sm:grid-cols-3 md:col-span-3">
        {places.map(({ level, name }, i) => (
          <div key={level}>
            <dt className="mb-1 text-xs font-medium text-slate-600">{name}</dt>
            <dd>
              {level === "national" && tenths ? tenths : <Figure figure={figures[i]} measure={measure} />}
              {level === "region" && fallback ? (
                <p className="mt-1 text-xs font-semibold text-primary-700">Use this regional figure for this group.</p>
              ) : null}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

// When the release includes only national tenths, show them individually. Their
// published intervals cannot be combined into an interval for a group.
function HouseholdGroups({ kind, levels, places, measure }) {
  const tenths = levels[`national_by_${kind}`];
  if (!levels[`constituency_by_${kind}`] && !levels[`region_by_${kind}`] &&
      !levels[`national_by_${kind}_group`] && !tenths) return null;

  const groupMeasure = GROUP_OUTCOMES.includes(measure.id) ? measure : AVERAGE;
  const income = kind === "income";
  return (
    <section className="mt-6">
      <h4 className="font-semibold text-slate-900">{income ? "Income groups" : "Wealth groups"}</h4>
      <p className="mt-1 text-sm leading-6 text-slate-600">
        UK-wide tenths 1 to 3, 4 to 7 and 8 to 10, ranked before the reform by{" "}
        {income ? "net income adjusted for household size and composition" : "household wealth"}.
      </p>
      <p className="mt-2 text-sm font-medium">{groupMeasure.label}</p>
      {GROUPS.map((group) => {
        const figures = comparison(levels, places, groupMeasure, group, kind);
        const [seat, region, national] = figures;
        const fallback = !Number.isFinite(seat?.value) && Number.isFinite(region?.value);
        return (
          <Comparison
            key={group}
            title={group[0].toUpperCase() + group.slice(1)}
            places={places}
            figures={figures}
            measure={groupMeasure}
            fallback={fallback}
            tenths={!national && tenths && TENTHS[group].map((n) => (
              <div key={n} className="mb-2">
                Tenth {n}
                <Figure figure={tenths.get(`${GB_CODE}|${n}`)?.[groupMeasure.id]} measure={groupMeasure} />
              </div>
            ))}
          />
        );
      })}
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
  const region = regionFor(code);
  const places = [
    { level: "constituency", code, name: levels.constituency.get(code).name },
    { level: "region", code: region, name: REGION_NAMES[region] },
    { level: "national", code: GB_CODE, name: GB_NAME },
  ];
  const parts = scenario.components.map((id) => ({
    title: PART_LABELS[id.split(".")[1]],
    figures: comparison(data.byReform.get(id), places, AVERAGE),
  }));
  const visible = parts.filter((part) => part.figures[0].tier !== "withheld");
  const withheld = parts.some((part) => part.figures.some((figure) => figure.tier === "withheld"));
  const totals = comparison(levels, places, AVERAGE);
  const mismatch = totals.some((total, i) => {
    if (!Number.isFinite(total.value)) return false;
    const shown = visible.map((part) => part.figures[i].value).filter(Number.isFinite);
    return shown.length > 0 && shown.reduce((sum, value) => sum + Math.round(value), 0) !== Math.round(total.value);
  });

  return (
    <>
      <section className="mt-4">
        <h4 className="font-semibold text-slate-900">Average change per household (£ a year)</h4>
        {data.meta.scenarios.map(({ reform, label }) => (
          <Comparison
            key={reform}
            title={label}
            places={places}
            figures={comparison(data.byReform.get(reform), places, AVERAGE)}
            measure={AVERAGE}
          />
        ))}
      </section>
      <section className="mt-6">
        <h4 className="font-semibold text-slate-900">{scenario.label}</h4>
        {measure !== AVERAGE ? (
          <Comparison title={measure.label} places={places} figures={comparison(levels, places, measure)} measure={measure} />
        ) : null}
        <p className="mt-3 text-sm text-slate-600">How each part changes household income on average (£ a year)</p>
        {visible.map((part) => (
          <Comparison key={part.title} {...part} places={places} measure={AVERAGE} />
        ))}
        {withheld ? (
          <p className="mt-3 text-sm text-slate-600">
            Some parts are withheld to protect survey respondents.
            {mismatch ? " The parts shown may not add up to the total because of withholding or rounding." : null}
          </p>
        ) : mismatch ? (
          <p className="mt-3 text-sm text-slate-600">The parts shown do not add up to the total because of rounding.</p>
        ) : null}
      </section>
      {["income", "wealth"].map((kind) => (
        <HouseholdGroups key={kind} kind={kind} levels={levels} places={places} measure={measure} />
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
            Each estimate uses survey households from the area itself. The 90% interval shows sampling uncertainty.
            A gain or loss means a change in net income of more than £1 a year.
          </p>
          <p>{meta.disclosure.noise
            ? "Small random adjustments were added to protect survey respondents."
            : "No random adjustments were added to the figures."}</p>
          {figure?.support_band ? (
            <p>The selected figure is based on {BANDS[figure.support_band]} survey households.</p>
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
