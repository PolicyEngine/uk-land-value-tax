"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import SectionHeading from "../SectionHeading";
import ConstituencyMap from "./ConstituencyMap";
import ConstituencySearch from "./ConstituencySearch";
import ConstituencyTable from "./ConstituencyTable";
import IllustrativeBanner from "./IllustrativeBanner";
import Downloads from "./Downloads";
import Figure from "./Figure";
import MapLegend from "./MapLegend";
import SelectedDetails, { AboutData } from "./SelectedDetails";
import { BOUNDARY_ATTRIBUTION, BOUNDARY_DESCRIPTION } from "../../lib/constituency/attribution";
import { classifyRow } from "../../lib/constituency/colorScale";
import { coverageFor } from "../../lib/constituency/coverage";
import {
  ESTIMATES_NOTE,
  getMeasure,
  LAND_MEASURE,
  MAP_MEASURES,
  NOT_MODELLED_MESSAGE,
  thresholdLabel,
} from "../../lib/constituency/measures";
import { isNorthernIreland } from "../../lib/constituency/regions";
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
  files,
  searchParams,
  onNavigate,
}) {
  const linkedView = searchParams?.get("view") === "table" ? "table" : "map";
  const [previewView, setPreviewView] = useState(linkedView);
  const view = preview ? previewView : linkedView;
  const [query, setQuery] = useState("");
  // Start from the constituency in a shared link. An unknown code is ignored.
  const linkedCode = searchParams?.get("constituency") ?? null;
  const knownCode = map.features.some((feature) => feature.code === linkedCode) ? linkedCode : null;
  const [selection, setSelection] = useState({ code: knownCode });
  const selectedCode = selection.code;
  const searchRef = useRef(null);
  const threshold = thresholdLabel(data?.meta);

  // Follow the link when it changes, as with the Back button. A choice made
  // here is already selected by the time the link catches up.
  const [followedCode, setFollowedCode] = useState(knownCode);
  if (!preview && followedCode !== knownCode) {
    setFollowedCode(knownCode);
    if (knownCode !== selectedCode) {
      setSelection({ code: knownCode });
      setQuery("");
    }
  }

  const scenarios = data?.meta.scenarios;
  const scenario = scenarios?.find((item) => item.reform === searchParams?.get("scenario")) ?? scenarios?.[0];
  // A release can leave some measures out. Offer only the ones it has.
  const measures = MAP_MEASURES.filter(({ id }) => data?.outcomes.includes(id));
  const measure = preview ? LAND_MEASURE : getMeasure(searchParams?.get("measure"), measures);
  // Keep valid links shareable even on first load or after an obsolete URL.
  useEffect(() => {
    if (!scenario || !onNavigate) return;
    if (searchParams.get("scenario") !== scenario.reform || searchParams.get("measure") !== measure.id ||
        searchParams.get("view") !== view || linkedCode !== knownCode) {
      onNavigate(resultsUrl(searchParams, {
        scenario: scenario.reform, measure: measure.id, view, constituency: knownCode,
      }), { replace: true });
    }
  }, [knownCode, linkedCode, measure, onNavigate, scenario, searchParams, view]);

  const rowsByCode = useMemo(() => {
    if (preview) {
      return new Map(preview.rows.map(({ code, name, mean_land_value_gbp }) => [
        code, { code, name, [LAND_MEASURE.id]: { value: mean_land_value_gbp } },
      ]));
    }
    const rows = new Map(data.byReform.get(scenario.reform).constituency);
    for (const { code, name } of map.features) {
      if (isNorthernIreland(code)) rows.set(code, { code, name, notModelled: true });
    }
    return rows;
  }, [preview, data, scenario, map]);
  const rows = useMemo(() => [...rowsByCode.values()], [rowsByCode]);
  const tableRows = useMemo(
    () => (query.trim() ? searchConstituencies(rows, query, null) : rows),
    [rows, query],
  );
  const statuses = useMemo(() => new Set(map.features.map((feature) =>
    classifyRow(rowsByCode.get(feature.code), measure.id))), [map, rowsByCode, measure]);

  const selectedRow = rowsByCode.get(selectedCode);
  const selectedName = selectedRow?.name ?? map.features.find((feature) => feature.code === selectedCode)?.name;

  // Change several choices in one step, so none is lost from the URL. Each new
  // choice is a step for the Back button. Zoom and search text aren't in the URL.
  function navigate(changes) {
    if (preview) return;
    const url = resultsUrl(searchParams, {
      scenario: scenario.reform, measure: measure.id, view, constituency: selectedCode, ...changes,
    });
    if (url !== `/?${searchParams}`) onNavigate(url);
  }

  // The Clear button disappears, so move the keyboard focus to the search box.
  function clear() {
    selectFromMap(null);
    searchRef.current?.focus();
  }

  function select(code, changes) {
    // Picking the same place again should undo any manual pan or zoom.
    setSelection({ code });
    navigate({ constituency: code, ...changes });
  }

  function selectFromMap(code) {
    setQuery("");
    select(code);
  }

  function chooseView(next) {
    if (preview) setPreviewView(next);
    else navigate({ view: next });
  }

  function showOnMap(code) {
    if (preview) setPreviewView("map");
    select(code, { view: "map" });
  }

  return (
    <div className="space-y-6 [overflow-wrap:anywhere]">
      {data?.meta.illustrative ? <IllustrativeBanner /> : null}
      <div className="section-card">
        <SectionHeading
          title={preview ? "Local preview of land values" : "Results by constituency"}
          description={`${measure.description(threshold)} by Westminster constituency${preview ? "" : " in Great Britain"}, using July 2024 boundaries.`}
        />
        <div className="mb-5 space-y-4">
          {scenario ? (
            <>
              <Controls
                label="Scenario"
                choices={scenarios.map(({ reform, label }) => ({ id: reform, label }))}
                current={scenario.reform}
                onChoose={(id) => navigate({ scenario: id })}
              />
              <div className="max-w-3xl space-y-2 text-sm leading-6 text-slate-600">
                {coverageFor(scenario, data.meta).map((text) => <p key={text}>{text}</p>)}
              </div>
              <Controls
                label="Measure"
                choices={measures}
                current={measure.id}
                onChoose={(id) => navigate({ measure: id })}
              />
            </>
          ) : null}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Controls
              label="View"
              choices={[{ id: "map", label: "Map" }, { id: "table", label: "Table" }]}
              current={view}
              onChoose={chooseView}
            />
            <ConstituencySearch
              items={rows}
              query={query}
              onQueryChange={setQuery}
              onSelect={(code) => select(code)}
              inputRef={searchRef}
              showNoMatch={view === "map"}
            />
          </div>
        </div>

        {preview ? null : <p className="mb-4 text-sm font-medium text-slate-800">{ESTIMATES_NOTE}</p>}
        {view === "map" ? (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
            <div className="constituency-map-frame">
              <ConstituencyMap
                features={map.features}
                fullViewBox={map.viewBox}
                rowsByCode={rowsByCode}
                measure={measure}
                illustrative={data?.meta.illustrative}
                selection={selection}
                onSelect={selectFromMap}
              />
            </div>
            <div className="space-y-6">
              <MapLegend
                measure={measure}
                threshold={threshold}
                hasValues={statuses.has("value")}
                showWithheld={statuses.has("withheld")}
                showMissing={statuses.has("missing")}
                showNotModelled={statuses.has("not-modelled")}
              />
              <div aria-live="polite">
                {selectedName ? (
                  <>
                    <p className="text-base font-semibold text-slate-900">{selectedName}</p>
                    <span className="sr-only">{measure.label}</span>
                    {selectedRow?.notModelled ? (
                      <p className="text-sm">{NOT_MODELLED_MESSAGE}</p>
                    ) : (
                      <Figure figure={selectedRow?.[measure.id]} measure={measure} />
                    )}
                    {!preview ? (
                      <a className="mt-2 inline-block text-sm" href="#constituency-details">
                        {selectedRow.notModelled ? "Why is this not modelled?" : "Compare bands and see results for the region"}
                      </a>
                    ) : null}
                  </>
                ) : (
                  <p className="text-sm leading-6 text-slate-600">
                    Select a constituency or search by name to see its {preview ? "value" : "band"}.
                  </p>
                )}
              </div>
            </div>
          </div>
        ) : (
          <ConstituencyTable
            rows={tableRows}
            columns={preview ? [measure] : [measure, ...measures.filter((m) => m !== measure)]}
            selectedCode={selectedCode}
            onShowOnMap={showOnMap}
          />
        )}

        {selectedName ? (
          <div id="constituency-details" tabIndex={-1} className="mt-6 scroll-mt-24 border-t border-slate-200 pt-5">
            <div className="flex items-start justify-between gap-3">
              <h3 className="text-lg font-semibold text-slate-900">{selectedName}</h3>
              <button type="button" className="text-sm text-slate-600 underline" onClick={clear}>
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

        {files && !preview ? <Downloads files={files} illustrative={data.meta.illustrative} /> : null}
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

function resultsUrl(params, choices) {
  const next = new URLSearchParams(params);
  next.set("tab", "constituencies");
  for (const [key, value] of Object.entries(choices)) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return `/?${next}`;
}
