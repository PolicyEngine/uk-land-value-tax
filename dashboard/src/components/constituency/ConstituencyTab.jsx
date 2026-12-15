"use client";

import { useEffect, useState } from "react";
import ConstituencyView from "./ConstituencyView";
import { checkContractShape } from "../../lib/constituency/contract";

const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH || "";
export const RESULTS_URL = `${BASE_PATH}/data/constituency_results.json`;
export const GEOMETRY_URL = `${BASE_PATH}/data/geo/westminster_2024_buc.geo.json`;

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`${url} returned ${response.status}`);
  }
  return response.json();
}

// Development only: open a file written by scripts/local_land_preview.js
// (dashboard/.local-preview/) in this browser. It never leaves the browser,
// and production builds drop this control.
function LocalPreviewPicker({ onLoad }) {
  const [message, setMessage] = useState(null);
  return (
    <div className="mb-6 rounded-2xl border border-dashed border-slate-300 bg-white p-4 text-sm text-slate-600">
      <label className="flex flex-wrap items-center gap-3">
        <span>Development only: open a local preview file</span>
        <input
          type="file"
          accept="application/json,.json"
          onChange={async (event) => {
            const file = event.target.files?.[0];
            if (!file) return;
            try {
              const parsed = JSON.parse(await file.text());
              const errors = checkContractShape(parsed);
              if (errors.length > 0) {
                setMessage(`Not a constituency results file: ${errors.slice(0, 3).join("; ")}`);
                return;
              }
              setMessage(`Showing ${file.name} from this computer. It is not published anywhere.`);
              onLoad(parsed);
            } catch (error) {
              setMessage(`Could not read ${file.name}: ${error.message}`);
            }
          }}
        />
      </label>
      {message ? <p role="status" className="mt-2 text-xs text-slate-500">{message}</p> : null}
    </div>
  );
}

export default function ConstituencyTab() {
  const [state, setState] = useState({ status: "loading" });
  const [localData, setLocalData] = useState(null);
  const [localLoads, setLocalLoads] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([fetchJson(RESULTS_URL), fetchJson(GEOMETRY_URL)])
      .then(([data, geojson]) => {
        const errors = checkContractShape(data);
        if (errors.length > 0) {
          throw new Error(`constituency_results.json is not valid: ${errors.slice(0, 3).join("; ")}`);
        }
        if (!cancelled) setState({ status: "ready", data, geojson });
      })
      .catch((error) => {
        if (!cancelled) setState({ status: "error", message: error.message });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (state.status === "loading") {
    return (
      <p className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
        Loading constituency results...
      </p>
    );
  }
  if (state.status === "error") {
    return (
      <p className="rounded-2xl border border-red-200 bg-red-50 p-6 text-sm text-red-700">
        Error: {state.message}
      </p>
    );
  }

  const picker =
    process.env.NODE_ENV === "development" ? (
      <LocalPreviewPicker
        onLoad={(parsed) => {
          setLocalData(parsed);
          setLocalLoads((count) => count + 1);
        }}
      />
    ) : null;

  return (
    <>
      {picker}
      <ConstituencyView
        key={localData ? `local-${localLoads}` : "published"}
        data={localData ?? state.data}
        geojson={state.geojson}
      />
    </>
  );
}
