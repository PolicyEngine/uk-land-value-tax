"use client";

import { useMemo, useState } from "react";
import SectionHeading from "../SectionHeading";
import ConstituencyMap from "./ConstituencyMap";
import ConstituencySearch from "./ConstituencySearch";
import ConstituencyTable from "./ConstituencyTable";
import IllustrativeBanner from "./IllustrativeBanner";
import MapLegend from "./MapLegend";
import { BOUNDARY_ATTRIBUTION, BOUNDARY_DESCRIPTION } from "../../lib/constituency/attribution";
import { buildColorScale, classifyRow, initialMeasureId } from "../../lib/constituency/colorScale";
import { isIllustrative } from "../../lib/constituency/contract";
import { prepareMapFeatures } from "../../lib/constituency/geometry";
import {
  DEFAULT_MEASURE_ID,
  getMeasure,
  MAP_MEASURES,
  TABLE_COLUMNS,
  WITHHELD_MESSAGE,
} from "../../lib/constituency/measures";
import { searchConstituencies } from "../../lib/constituency/search";

const LAND_MEASURES = [getMeasure("mean_land_value_gbp")];

function SelectedDetails({ row, name, columns, onClear }) {
  if (!name) {
    return (
      <p className="text-sm leading-6 text-slate-500">
        Select a constituency on the map, or search for one by name, to see all of its figures.
      </p>
    );
  }
  return (
    <div>
      <div className="flex items-start justify-between gap-3">
        <p className="text-base font-semibold text-slate-900">{name}</p>
        <button type="button" className="text-xs text-slate-500 underline" onClick={onClear}>
          Clear
        </button>
      </div>
      {row?.withheld ? (
        <p className="mt-2 text-sm text-slate-700">{WITHHELD_MESSAGE}.</p>
      ) : (
        <dl className="mt-3 grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
          {columns.map((column) => (
            <div key={column.id} className="contents">
              <dt className="text-slate-500">{column.label}</dt>
              <dd className="text-right tabular-nums text-slate-900">
                {typeof row?.[column.id] === "number" ? column.format(row[column.id]) : "No data"}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function ProvenanceDetails({ provenance = {}, scenario = {} }) {
  const items = [
    ["Scenario", scenario.label],
    ["Year", scenario.year],
    ["Replaces", (scenario.replaces ?? []).join(", ").replace(/_/g, " ")],
    ["Microcosm release", provenance.microcosm_release],
    ["policyengine", provenance.engine?.policyengine],
    ["policyengine-uk", provenance.engine?.policyengine_uk],
    ["Land data set", provenance.land_dataset_commit],
    ["Built", provenance.built_at],
  ].filter(([, value]) => value !== undefined && value !== null && value !== "");
  return (
    <details className="mt-4 text-xs text-slate-500">
      <summary className="cursor-pointer">About this data</summary>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        {items.map(([label, value]) => (
          <div key={label} className="contents">
            <dt>{label}</dt>
            <dd className="break-all text-slate-700">{String(value)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export default function ConstituencyView({
  data,
  geojson,
  preferredMeasureId = DEFAULT_MEASURE_ID,
  initialView = "map",
}) {
  // The preview fills required scenario fields with placeholders. Only the
  // year describes the land inputs.
  const landOnly = Boolean(data.provenance?.local_preview) || data.scenario?.id === "local-land-preview";
  const scenario = landOnly ? { year: data.scenario?.year } : data.scenario;
  const measures = landOnly ? LAND_MEASURES : MAP_MEASURES;
  const columns = landOnly ? LAND_MEASURES : TABLE_COLUMNS;
  const [measureId, setMeasureId] = useState(() =>
    initialMeasureId(data.rows ?? [], measures, preferredMeasureId),
  );
  const [view, setView] = useState(initialView);
  const [query, setQuery] = useState("");
  const [selection, setSelection] = useState({ code: null });
  const selectedCode = selection.code;

  const rows = useMemo(() => data.rows ?? [], [data]);
  const measure = getMeasure(measureId);
  const map = useMemo(() => prepareMapFeatures(geojson), [geojson]);
  const rowsByCode = useMemo(() => new Map(rows.map((row) => [row.code, row])), [rows]);
  const scale = useMemo(() => buildColorScale(rows, measure), [rows, measure]);
  const tableRows = useMemo(
    () => (query.trim() ? searchConstituencies(rows, query, null) : rows),
    [rows, query],
  );
  const statusCounts = useMemo(() => {
    const counts = { withheld: 0, missing: 0 };
    for (const feature of map.features) {
      const status = classifyRow(rowsByCode.get(feature.code), measure.id);
      if (status in counts) counts[status] += 1;
    }
    return counts;
  }, [map.features, rowsByCode, measure.id]);

  const selectedFeature = selectedCode ? map.features.find((f) => f.code === selectedCode) : null;
  const selectedRow = selectedCode ? rowsByCode.get(selectedCode) : null;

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
    <div className="space-y-6">
      {isIllustrative(data) ? <IllustrativeBanner label={scenario?.label} /> : null}

      <div className="section-card">
        <SectionHeading
          title={landOnly ? "Local preview of land values" : "Results by constituency"}
          description={`${measure.description}, for each of the ${map.features.length} Westminster constituencies in force from July 2024.`}
        />

        <div className="mb-5 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap gap-2" role="group" aria-label="Measure shown">
            {measures.map((option) => (
              <button
                key={option.id}
                type="button"
                className={`toggle-button ${option.id === measure.id ? "active" : ""}`}
                aria-pressed={option.id === measure.id}
                onClick={() => setMeasureId(option.id)}
              >
                {option.label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex gap-2" role="group" aria-label="View">
              {[
                ["map", "Map"],
                ["table", "Table"],
              ].map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`toggle-button ${view === id ? "active" : ""}`}
                  aria-pressed={view === id}
                  onClick={() => setView(id)}
                >
                  {label}
                </button>
              ))}
            </div>
            <ConstituencySearch
              items={rows}
              query={query}
              onQueryChange={setQuery}
              onSelect={select}
            />
          </div>
        </div>

        {view === "map" ? (
          <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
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
                showWithheld={statusCounts.withheld > 0}
                showMissing={statusCounts.missing > 0}
              />
              <div aria-live="polite">
                <SelectedDetails
                  columns={columns}
                  row={selectedRow}
                  name={selectedFeature?.name ?? selectedRow?.name}
                  onClear={() => selectFromMap(null)}
                />
              </div>
            </div>
          </div>
        ) : (
          <ConstituencyTable
            rows={tableRows}
            columns={columns}
            selectedCode={selectedCode}
            onShowOnMap={showOnMap}
          />
        )}

        <ProvenanceDetails provenance={data.provenance} scenario={scenario} />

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
