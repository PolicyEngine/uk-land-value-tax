// Convert ONS Westminster constituency boundaries (Esri JSON in British National
// Grid) into the quantised GeoJSON the constituency map reads.
//
// Usage:
//   bun scripts/build_constituency_geometry.js <esri-json-path> [output-path]
//
// The input is the response of the ONS Open Geography Portal query recorded in
// public/data/geo/README.md. Coordinates are British National Grid metres
// (EPSG:27700). The output stores them divided by GRID_METRES and rounded, so
// a map can draw them directly as SVG coordinates.

import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const GRID_METRES = 100;

const CODE_FIELD = "PCON24CD";
const NAME_FIELD = "PCON24NM";

// Twice the signed area of a closed ring; positive when counterclockwise in a
// y-up coordinate system such as British National Grid.
export function signedArea2(ring) {
  let total = 0;
  for (let i = 0; i < ring.length - 1; i += 1) {
    const [x1, y1] = ring[i];
    const [x2, y2] = ring[i + 1];
    total += x1 * y2 - x2 * y1;
  }
  return total;
}

export function quantiseRing(ring, gridMetres = GRID_METRES) {
  const out = [];
  for (const [x, y] of ring) {
    const point = [Math.round(x / gridMetres), Math.round(y / gridMetres)];
    const last = out[out.length - 1];
    if (!last || last[0] !== point[0] || last[1] !== point[1]) {
      out.push(point);
    }
  }
  const first = out[0];
  const last = out[out.length - 1];
  if (out.length > 0 && (first[0] !== last[0] || first[1] !== last[1])) {
    out.push([first[0], first[1]]);
  }
  // A closed ring needs at least three distinct points and some area.
  if (out.length < 4 || signedArea2(out) === 0) {
    return null;
  }
  return out;
}

// Even-odd ray casting; points on the boundary count as outside, which is
// fine because callers try several vertices.
export function pointInRing(point, ring) {
  const [px, py] = point;
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    const crosses = yi > py !== yj > py && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi;
    if (crosses) {
      inside = !inside;
    }
  }
  return inside;
}

function orient(ring, counterclockwise) {
  const isCounterclockwise = signedArea2(ring) > 0;
  return isCounterclockwise === counterclockwise ? ring : [...ring].reverse();
}

// Esri polygons list outer rings clockwise and holes counterclockwise.
// GeoJSON (RFC 7946) wants each polygon as [outer, ...holes] with outer rings
// counterclockwise and holes clockwise.
export function esriRingsToGeometry(rings, gridMetres = GRID_METRES) {
  const quantised = rings.map((ring) => quantiseRing(ring, gridMetres)).filter(Boolean);
  const outers = quantised.filter((ring) => signedArea2(ring) < 0);
  const holes = quantised.filter((ring) => signedArea2(ring) > 0);
  if (outers.length === 0) {
    return null;
  }

  const polygons = outers.map((ring) => ({ outer: ring, holes: [] }));
  for (const hole of holes) {
    const candidates = polygons.filter((polygon) =>
      hole.slice(0, -1).some((vertex) => pointInRing(vertex, polygon.outer)),
    );
    if (candidates.length === 0) {
      // A hole that no longer sits inside any outer ring after quantisation
      // is a sliver; dropping it keeps the geometry valid.
      continue;
    }
    candidates.sort((a, b) => Math.abs(signedArea2(a.outer)) - Math.abs(signedArea2(b.outer)));
    candidates[0].holes.push(hole);
  }

  const coordinates = polygons.map((polygon) => [
    orient(polygon.outer, true),
    ...polygon.holes.map((hole) => orient(hole, false)),
  ]);
  if (coordinates.length === 1) {
    return { type: "Polygon", coordinates: coordinates[0] };
  }
  return { type: "MultiPolygon", coordinates };
}

export function esriToQuantisedGeoJSON(esri, { gridMetres = GRID_METRES, source = null } = {}) {
  const wkid = esri?.spatialReference?.latestWkid ?? esri?.spatialReference?.wkid;
  if (wkid !== 27700) {
    throw new Error(`Expected British National Grid (EPSG:27700) coordinates, got wkid ${wkid}`);
  }
  if (!Array.isArray(esri.features) || esri.features.length === 0) {
    throw new Error("Input has no features");
  }
  if (esri.exceededTransferLimit) {
    throw new Error("Input is a partial page (exceededTransferLimit); fetch every feature first");
  }

  const seen = new Set();
  const features = esri.features.map((feature) => {
    const code = feature.attributes?.[CODE_FIELD];
    const name = feature.attributes?.[NAME_FIELD];
    if (typeof code !== "string" || typeof name !== "string") {
      throw new Error(`Feature is missing ${CODE_FIELD} or ${NAME_FIELD}`);
    }
    if (seen.has(code)) {
      throw new Error(`Duplicate constituency code ${code}`);
    }
    seen.add(code);
    const geometry = esriRingsToGeometry(feature.geometry?.rings ?? [], gridMetres);
    if (!geometry) {
      throw new Error(`Constituency ${code} lost every ring during quantisation`);
    }
    return { type: "Feature", properties: { code, name }, geometry };
  });
  features.sort((a, b) => a.properties.code.localeCompare(b.properties.code));

  return {
    type: "FeatureCollection",
    metadata: {
      crs: "EPSG:27700",
      grid_metres: gridMetres,
      coordinates:
        "British National Grid eastings and northings in metres, divided by grid_metres and rounded to integers",
      ...(source ? { source } : {}),
    },
    features,
  };
}

function main() {
  const [inputPath, outputPath] = process.argv.slice(2);
  if (!inputPath) {
    console.error("Usage: bun scripts/build_constituency_geometry.js <esri-json-path> [output-path]");
    process.exit(2);
  }
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  const target =
    outputPath ?? path.join(scriptDir, "..", "public", "data", "geo", "westminster_2024_buc.geo.json");
  const esri = JSON.parse(readFileSync(inputPath, "utf8"));
  const geojson = esriToQuantisedGeoJSON(esri, {
    source: "ONS Open Geography Portal, Westminster Parliamentary Constituencies (July 2024) Boundaries UK BUC; see README.md",
  });
  writeFileSync(target, `${JSON.stringify(geojson)}\n`);
  const vertices = geojson.features.reduce((sum, feature) => {
    const polygons =
      feature.geometry.type === "Polygon" ? [feature.geometry.coordinates] : feature.geometry.coordinates;
    return sum + polygons.flat().reduce((ringSum, ring) => ringSum + ring.length, 0);
  }, 0);
  console.log(`Wrote ${geojson.features.length} constituencies, ${vertices} vertices, to ${target}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
