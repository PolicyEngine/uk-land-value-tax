import { describe, expect, test } from "bun:test";
import { readFileSync, statSync } from "node:fs";
import path from "node:path";
import {
  esriRingsToGeometry,
  esriToQuantisedGeoJSON,
  quantiseRing,
  signedArea2,
} from "../scripts/build_constituency_geometry.js";
import {
  centreViewBoxOn,
  clampViewBox,
  geometryToPath,
  isZoomed,
  prepareMapFeatures,
  svgPointToPixels,
  viewBoxContains,
  viewBoxForFeature,
  zoomViewBox,
} from "../src/lib/constituency/geometry.js";
import { CODE_PATTERN } from "../src/lib/constituency/contract.js";

const ROOT = path.resolve(import.meta.dir, "..");
const GEOMETRY_PATH = path.join(ROOT, "public/data/geo/westminster_2024_buc.geo.json");
const syntheticEsri = JSON.parse(
  readFileSync(path.join(import.meta.dir, "fixtures/synthetic_esri_polygons.json"), "utf8"),
);

describe("Esri to quantised GeoJSON", () => {
  test("quantises to the grid, drops repeats and closes the ring", () => {
    const ring = quantiseRing([[0, 0], [40, 0], [0, 1000], [1000, 1000], [1000, 0]], 100);
    expect(ring).toEqual([[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]]);
  });

  test("drops a ring that collapses at the grid", () => {
    expect(quantiseRing([[0, 0], [0, 20], [20, 20], [20, 0], [0, 0]], 100)).toBeNull();
  });

  test("groups holes with their outer ring and writes RFC 7946 winding", () => {
    const [, squareWithHole] = syntheticEsri.features;
    const geometry = esriRingsToGeometry(squareWithHole.geometry.rings, 100);
    expect(geometry.type).toBe("Polygon");
    expect(geometry.coordinates).toHaveLength(2);
    const [outer, hole] = geometry.coordinates;
    expect(signedArea2(outer)).toBeGreaterThan(0);
    expect(signedArea2(hole)).toBeLessThan(0);
  });

  test("keeps every part of a multi-part constituency", () => {
    const [twoIslands] = syntheticEsri.features;
    const geometry = esriRingsToGeometry(twoIslands.geometry.rings, 100);
    expect(geometry.type).toBe("MultiPolygon");
    expect(geometry.coordinates).toHaveLength(2);
  });

  test("converts a collection, sorted by code, with code and name properties", () => {
    const geojson = esriToQuantisedGeoJSON(syntheticEsri);
    expect(geojson.type).toBe("FeatureCollection");
    expect(geojson.metadata.crs).toBe("EPSG:27700");
    expect(geojson.features.map((f) => f.properties)).toEqual([
      { code: "E14000001", name: "Synthetic Square With Hole" },
      { code: "S14000001", name: "Synthetic Two Islands" },
    ]);
  });

  test("refuses the wrong coordinate system, partial pages and duplicates", () => {
    expect(() =>
      esriToQuantisedGeoJSON({ ...syntheticEsri, spatialReference: { wkid: 4326 } }),
    ).toThrow(/27700/);
    expect(() =>
      esriToQuantisedGeoJSON({ ...syntheticEsri, exceededTransferLimit: true }),
    ).toThrow(/partial/);
    expect(() =>
      esriToQuantisedGeoJSON({
        ...syntheticEsri,
        features: [syntheticEsri.features[0], syntheticEsri.features[0]],
      }),
    ).toThrow(/Duplicate/);
  });
});

describe("SVG paths", () => {
  test("flips y so north is up and shifts the origin to the north-west corner", () => {
    const geometry = { type: "Polygon", coordinates: [[[0, 0], [10, 0], [10, 20], [0, 0]]] };
    expect(geometryToPath(geometry, [0, 20])).toBe("M0 20L10 20L10 0Z");
  });

  test("prepares features with a viewBox, paths and anchors inside their box", () => {
    const map = prepareMapFeatures(esriToQuantisedGeoJSON(syntheticEsri));
    expect(map.viewBox[0]).toBe(0);
    expect(map.viewBox[1]).toBe(0);
    expect(map.features).toHaveLength(2);
    for (const feature of map.features) {
      expect(feature.d.startsWith("M")).toBe(true);
      const [x0, y0, x1, y1] = feature.bbox;
      expect(feature.anchor[0]).toBeGreaterThanOrEqual(x0);
      expect(feature.anchor[0]).toBeLessThanOrEqual(x1);
      expect(feature.anchor[1]).toBeGreaterThanOrEqual(y0);
      expect(feature.anchor[1]).toBeLessThanOrEqual(y1);
    }
  });

  test("zooming keeps the centre and never shows more than the full map", () => {
    const full = [0, 0, 100, 200];
    expect(zoomViewBox(full, 0.5, full)).toEqual([25, 50, 50, 100]);
    expect(zoomViewBox([25, 50, 50, 100], 4, full)).toEqual([0, 0, 100, 200]);
    const framed = viewBoxForFeature({ bbox: [10, 10, 12, 12] }, full, 20);
    expect(framed[2] / framed[3]).toBeCloseTo(0.5);
    expect(framed[2]).toBeGreaterThanOrEqual(20);
  });

  test("panning keeps the view centred over the map", () => {
    const full = [0, 0, 100, 200];
    expect(clampViewBox([500, -500, 50, 100], full)).toEqual([75, -50, 50, 100]);
    expect(clampViewBox([10, 10, 50, 100], full)).toEqual([10, 10, 50, 100]);
    expect(isZoomed([10, 10, 50, 100], full)).toBe(true);
    expect(isZoomed(full, full)).toBe(false);
  });

  test("maps SVG points to pixels with letterboxing", () => {
    // A 100 x 200 viewBox in a 400 x 400 element scales by 2 and sits 100 px in.
    expect(svgPointToPixels([0, 0], [0, 0, 100, 200], 400, 400)).toEqual([100, 0]);
    expect(svgPointToPixels([100, 200], [0, 0, 100, 200], 400, 400)).toEqual([300, 400]);
    expect(svgPointToPixels([50, 50], [25, 50, 50, 100], 100, 200)).toEqual([50, 0]);
  });

  test("keyboard focus can bring an off-screen constituency into view", () => {
    const full = [0, 0, 100, 200];
    const zoomedIn = [0, 0, 50, 100];
    expect(viewBoxContains(zoomedIn, [80, 150])).toBe(false);
    const moved = centreViewBoxOn(zoomedIn, [80, 150], full);
    expect(moved).toEqual([55, 100, 50, 100]);
    expect(viewBoxContains(moved, [80, 150])).toBe(true);
  });
});

describe("committed July 2024 boundaries", () => {
  const geojson = JSON.parse(readFileSync(GEOMETRY_PATH, "utf8"));

  test("are under 1 MB", () => {
    expect(statSync(GEOMETRY_PATH).size).toBeLessThan(1_000_000);
  });

  test("cover all 650 constituencies once, with valid codes", () => {
    const codes = geojson.features.map((feature) => feature.properties.code);
    expect(codes).toHaveLength(650);
    expect(new Set(codes).size).toBe(650);
    expect(codes.every((code) => CODE_PATTERN.test(code))).toBe(true);
    const nations = { E14: 0, S14: 0, W07: 0, N05: 0 };
    for (const code of codes) nations[code.slice(0, 3)] += 1;
    expect(nations).toEqual({ E14: 543, S14: 57, W07: 32, N05: 18 });
  });

  test("draw as one non-empty path per constituency", () => {
    const map = prepareMapFeatures(geojson);
    expect(map.features).toHaveLength(650);
    expect(map.features.every((feature) => feature.d.length > 10)).toBe(true);
    expect(map.viewBox[3]).toBeGreaterThan(map.viewBox[2]);
  });
});
