"use client";

import { useEffect, useMemo, useState } from "react";
import SectionHeading from "../SectionHeading";
import ConstituencyMap from "./ConstituencyMap";
import ConstituencySearch from "./ConstituencySearch";
import ConstituencyTable from "./ConstituencyTable";
import IllustrativeBanner from "./IllustrativeBanner";
import Figure from "./Figure";
import MapLegend from "./MapLegend";
import SelectedDetails, { AboutData } from "./SelectedDetails";
import { BOUNDARY_ATTRIBUTION, BOUNDARY_DESCRIPTION } from "../../lib/constituency/attribution";
import { buildColorScale, classifyRow } from "../../lib/constituency/colorScale";
import { getMeasure, LAND_MEASURE, MAP_MEASURES } from "../../lib/constituency/measures";
import { searchConstituencies } from "../../lib/constituency/search";

function Controls({ label, choices, current, onChoose }) {
  return (
    <div role="group" aria-label={label} className="flex min-w-0 flex-wrap items-center gap-2">
      <span className="text-sm font-semibold text-slate-700">{label}</span>
      {choices.map(({ id, label }) => (
        <button
          key={id}
          type="button"
          className={`toggle-button ${id === current ? "active" : ""}`}
          aria-pressed={id === current}
          onClick={() => onChoose(id)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

export default function ConstituencyView({
  data,
  preview,
  map,
  searchParams,
  onNavigate,
  initialView = "map",
}) {
  const [view, setView] = useState(initialView);
  const [query, setQuery] = useState("");
  const [selection, setSelection] = useState({ code: null });
  const selectedCode = selection.code;

  const scenarios = data?.meta.scenarios;
  const scenario = scenarios?.find((item) => item.reform === searchParams?.get("scenario")) ?? scenarios?.[0];
  const measure = preview ? LAND_MEASURE : getMeasure(searchParams?.get("measure"));
  // Keep valid links shareable even on first load or after an obsolete URL.
  useEffect(() => {
    if (!scenario || !onNavigate) return;
    if (searchParams.get("scenario") !== scenario.reform || searchParams.get("measure") !== measure.id) {
      onNavigate(resultsUrl(searchParams, scenario.reform, measure.id));
    }
  }, [measure, onNavigate, scenario, searchParams]);

  const rowsByCode = useMemo(() => {
    if (!preview) return data.byReform.get(scenario.reform).constituency;
    return new Map(preview.rows.map(({ code, name, mean_land_value_gbp }) => [
      code, { code, name, [LAND_MEASURE.id]: { value: mean_land_value_gbp } },
    ]));
  }, [preview, data, scenario]);
  const rows = useMemo(() => [...rowsByCode.values()], [rowsByCode]);
  const scale = useMemo(() => buildColorScale(rows, measure), [rows, measure]);
  const tableRows = useMemo(
    () => (query.trim() ? searchConstituencies(rows, query, null) : rows),
    [rows, query],
  );
  const statuses = useMemo(() => new Set(map.features.map((feature) =>
    classifyRow(rowsByCode.get(feature.code), measure.id))), [map, rowsByCode, measure]);

  const selectedRow = rowsByCode.get(selectedCode);
  const selectedName = selectedRow?.name ?? map.features.find((feature) => feature.code === selectedCode)?.name;

  function select(code) {
    // Picking the same place again should undo any manual pan or zoom.
    setSelection({ code });
  }

  function selectFromMap(code) {
    setQuery("");
    select(code);
  }

  function showOnMap(code) {
    setView("map");
    select(code);
  }

  return (
    <div className="space-y-6 [overflow-wrap:anywhere]">
      {data?.meta.illustrative ? <IllustrativeBanner /> : null}
      <div className="section-card">
        <SectionHeading
          title={preview ? "Local preview of land values" : "Results by constituency"}
          description={`${measure.description}, for each of the ${map.features.length} Westminster constituencies in force from July 2024.`}
        />
        <div className="mb-5 space-y-4">
          {scenario ? (
            <>
              <Controls
                label="Scenario"
                choices={scenarios.map(({ reform, label }) => ({ id: reform, label }))}
                current={scenario.reform}
                onChoose={(id) => onNavigate(resultsUrl(searchParams, id, measure.id))}
              />
              <Controls
                label="Measure"
                choices={MAP_MEASURES}
                current={measure.id}
                onChoose={(id) => onNavigate(resultsUrl(searchParams, scenario.reform, id))}
              />
            </>
          ) : null}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Controls
              label="View"
              choices={[{ id: "map", label: "Map" }, { id: "table", label: "Table" }]}
              current={view}
              onChoose={setView}
            />
            <ConstituencySearch
              items={rows}
              query={query}
              onQueryChange={setQuery}
              onSelect={select}
            />
          </div>
        </div>

        {view === "map" ? (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
            <div className="constituency-map-frame">
              <ConstituencyMap
                features={map.features}
                fullViewBox={map.viewBox}
                rowsByCode={rowsByCode}
                measure={measure}
                scale={scale}
                selection={selection}
                onSelect={selectFromMap}
              />
            </div>
            <div className="space-y-6">
              <MapLegend
                measure={measure}
                scale={scale}
                showWithheld={statuses.has("withheld")}
                showMissing={statuses.has("missing")}
              />
              <div aria-live="polite">
                {selectedName ? (
                  <>
                    <p className="text-base font-semibold text-slate-900">{selectedName}</p>
                    <span className="sr-only">{measure.label}</span>
                    <Figure figure={selectedRow?.[measure.id]} measure={measure} />
                    {!preview ? (
                      <a className="mt-2 inline-block text-sm" href="#constituency-details">Compare figures and see the breakdown</a>
                    ) : null}
                  </>
                ) : (
                  <p className="text-sm leading-6 text-slate-600">
                    Select a constituency or search by name to see its figures.
                  </p>
                )}
              </div>
            </div>
          </div>
        ) : (
          <ConstituencyTable
            rows={tableRows}
            columns={preview ? [measure] : [measure, ...MAP_MEASURES.filter((m) => m !== measure)]}
            selectedCode={selectedCode}
            onShowOnMap={showOnMap}
          />
        )}

        {selectedName ? (
          <div id="constituency-details" tabIndex={-1} className="mt-6 scroll-mt-24 border-t border-slate-200 pt-5">
            <div className="flex items-start justify-between gap-3">
              <h3 className="text-lg font-semibold text-slate-900">{selectedName}</h3>
              <button type="button" className="text-sm text-slate-600 underline" onClick={() => selectFromMap(null)}>
                Clear
              </button>
            </div>
            {preview ? (
              <Figure figure={selectedRow?.[measure.id]} measure={measure} />
            ) : (
              <SelectedDetails data={data} code={selectedCode} scenario={scenario} measure={measure} />
            )}
          </div>
        ) : null}

        <AboutData preview={preview} meta={data?.meta} scenario={scenario} figure={selectedRow?.[measure.id]} />
        <footer className="mt-4 border-t border-slate-200 pt-4 text-xs leading-5 text-slate-500">
          <p>{BOUNDARY_DESCRIPTION}</p>
          {BOUNDARY_ATTRIBUTION.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </footer>
      </div>
    </div>
  );
}

function resultsUrl(params, scenario, measure) {
  const next = new URLSearchParams(params);
  next.set("tab", "constituencies");
  next.set("scenario", scenario);
  next.set("measure", measure);
  return `/?${next}`;
}
