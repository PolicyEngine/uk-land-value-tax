"use client";

import { useEffect, useState } from "react";
import ConstituencyView from "./ConstituencyView";
import { ReleaseError, readResults } from "../../lib/constituency/contract";
import { prepareMapFeatures } from "../../lib/constituency/geometry";
import { readLocalPreview } from "../../lib/constituency/localPreview";

const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH || "";

export async function loadConstituencies(signal) {
  async function request(file) {
    const response = await fetch(`${BASE_PATH}/data/${file}`, { signal });
    if (!response.ok) throw new ReleaseError("A data file is missing", { url: response.url || file, status: response.status });
    return response;
  }

  const [metaFile, geojson, csv] = await Promise.all([
    request("constituency/results.meta.json").then((res) => res.blob()),
    request("geo/westminster_2024_buc.geo.json").then((res) => res.json()),
    request("constituency/results.csv").then((res) => res.blob()),
  ]);
  const meta = JSON.parse(await metaFile.text());
  // A cached CSV from an earlier release can expose a newly withheld figure.
  const digest = await crypto.subtle.digest("SHA-256", await csv.arrayBuffer());
  const checksum = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
  if (checksum !== meta.results_sha256) {
    throw new ReleaseError("The results don’t match the checksum in their metadata", {
      expected: meta.results_sha256, actual: checksum,
    });
  };

  // Leave the BOM in the decoded text so the CSV reader handles it once.
  const chunks = csv.stream().pipeThrough(new TextDecoderStream("utf-8", { fatal: true, ignoreBOM: true }));
  const data = await readResults(meta, geojson, chunks);
  return { data, geojson, map: prepareMapFeatures(geojson), files: { csv, meta: metaFile } };
}

// Development only. The file stays in the browser.
function LocalPreviewPicker({ onLoad, geojson }) {
  const [message, setMessage] = useState(null);
  return (
    <div className="mb-6 rounded-2xl border border-dashed border-slate-300 bg-white p-4 text-sm text-slate-600">
      <label className="flex flex-wrap items-center gap-3">
        <span>Development only. Open a local land preview</span>
        <input
          className="max-w-full"
          type="file"
          accept="application/json,.json"
          onChange={async (event) => {
            const file = event.target.files?.[0];
            if (!file) return;
            try {
              const preview = readLocalPreview(JSON.parse(await file.text()), geojson);
              setMessage(`Showing ${file.name} from this computer. It is not published anywhere.`);
              onLoad(preview);
            } catch {
              setMessage("Could not open this file. Choose a valid local land preview.");
            }
          }}
        />
      </label>
      {message ? <p role="status" className="mt-2 text-xs break-all text-slate-600">{message}</p> : null}
    </div>
  );
}

export default function ConstituencyTab({ searchParams, onNavigate } = {}) {
  const [state, setState] = useState({ status: "loading" });
  const [local, setLocal] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    const links = {};
    loadConstituencies(controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        for (const [name, file] of Object.entries(result.files)) links[name] = URL.createObjectURL(file);
        setState({ status: "ready", ...result, files: links });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        console.error("Could not show constituency results.", error, error.detail ?? "");
        const reason = error instanceof ReleaseError ? error.message : "The data files could not be read";
        setState({ status: "error", reason });
      });
    return () => {
      controller.abort();
      Object.values(links).forEach((link) => URL.revokeObjectURL(link));
    };
  }, []);

  if (state.status === "loading") {
    return (
      <p role="status" className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
        Loading constituency results...
      </p>
    );
  }
  if (state.status === "error") {
    return (
      <p role="alert" className="rounded-2xl border border-red-200 bg-red-50 p-6 text-sm text-red-700">
        {`Could not show constituency results. ${state.reason}.`}
      </p>
    );
  }

  return (
    <>
      {process.env.NODE_ENV === "development" ? (
        <LocalPreviewPicker
          geojson={state.geojson}
          onLoad={(preview) => setLocal((old) => ({ preview, key: (old?.key ?? 0) + 1 }))}
        />
      ) : null}
      <ConstituencyView
        key={local?.key ?? "published"}
        preview={local?.preview}
        data={local ? null : state.data}
        map={state.map}
        files={state.files}
        searchParams={searchParams}
        onNavigate={onNavigate}
      />
    </>
  );
}
