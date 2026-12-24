export const CODE_PATTERN = /^(E14|W07|S14|N05)[0-9]{6}$/;

// Turn the quantised constituency GeoJSON (British National Grid in 100 m
// units, y pointing north) into SVG paths (y pointing down). No projection
// library is needed because the grid is already a flat map projection.

function polygonsOf(geometry) {
  if (!geometry) return [];
  if (geometry.type === "Polygon") return [geometry.coordinates];
  if (geometry.type === "MultiPolygon") return geometry.coordinates;
  throw new Error(`Unsupported geometry type ${geometry.type}`);
}

function ringArea(ring) {
  let total = 0;
  for (let i = 0; i < ring.length - 1; i += 1) {
    total += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1];
  }
  return Math.abs(total) / 2;
}

function boundsOf(rings) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const ring of rings) {
    for (const [x, y] of ring) {
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
    }
  }
  return [minX, minY, maxX, maxY];
}

export function collectionBounds(features) {
  return boundsOf(features.flatMap((feature) => polygonsOf(feature.geometry).flat()));
}

// SVG path for one feature, shifted so the collection's west edge is x = 0
// and its north edge is y = 0.
export function geometryToPath(geometry, origin) {
  const [minX, maxY] = origin;
  return polygonsOf(geometry)
    .flat()
    .map((ring) => {
      const points = ring.slice(0, -1).map(([x, y]) => `${x - minX} ${maxY - y}`);
      return `M${points.join("L")}Z`;
    })
    .join("");
}

// Everything the map needs: a viewBox and, per constituency, its path, its
// bounding box and an anchor point (the centre of its largest polygon) for
// tooltips, all in SVG coordinates.
export function prepareMapFeatures(geojson) {
  const features = geojson?.features ?? [];
  if (features.length === 0) {
    return { viewBox: [0, 0, 1, 1], features: [] };
  }
  const [minX, minY, maxX, maxY] = collectionBounds(features);
  const toSvg = ([x0, y0, x1, y1]) => [x0 - minX, maxY - y1, x1 - minX, maxY - y0];

  const prepared = features.map((feature) => {
    const polygons = polygonsOf(feature.geometry);
    const largest = polygons.reduce((best, polygon) =>
      ringArea(polygon[0]) > ringArea(best[0]) ? polygon : best,
    );
    const [ax0, ay0, ax1, ay1] = toSvg(boundsOf([largest[0]]));
    return {
      code: feature.properties.code,
      name: feature.properties.name,
      d: geometryToPath(feature.geometry, [minX, maxY]),
      bbox: toSvg(boundsOf(polygons.flat())),
      anchor: [(ax0 + ax1) / 2, (ay0 + ay1) / 2],
    };
  });

  return { viewBox: [0, 0, maxX - minX, maxY - minY], features: prepared };
}

// A viewBox that frames one constituency with some margin, never zoomed in
// further than `minSize` units across, and kept to the map's aspect ratio.
export function viewBoxForFeature(feature, fullViewBox, minSize = 400, margin = 0.6) {
  const [x0, y0, x1, y1] = feature.bbox;
  const [, , fullWidth, fullHeight] = fullViewBox;
  const aspect = fullWidth / fullHeight;
  let width = Math.max((x1 - x0) * (1 + margin), minSize);
  let height = Math.max((y1 - y0) * (1 + margin), minSize / aspect);
  if (width / height > aspect) {
    height = width / aspect;
  } else {
    width = height * aspect;
  }
  width = Math.min(width, fullWidth);
  height = Math.min(height, fullHeight);
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  return [cx - width / 2, cy - height / 2, width, height];
}

// A viewBox that fits several constituencies with a small margin.
export function viewBoxForFeatures(features, margin = 0.06) {
  const [x0, y0, x1, y1] = [Math.min, Math.min, Math.max, Math.max].map((pick, i) =>
    pick(...features.map((feature) => feature.bbox[i])));
  const pad = Math.max(x1 - x0, y1 - y0) * margin;
  return [x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad];
}

// Zoom a viewBox about its centre; factor < 1 zooms in. The result never
// shows more than the full map.
export function zoomViewBox(viewBox, factor, fullViewBox) {
  const [x, y, width, height] = viewBox;
  const [, , fullWidth, fullHeight] = fullViewBox;
  const nextWidth = Math.min(width * factor, fullWidth);
  const nextHeight = Math.min(height * factor, fullHeight);
  if (nextWidth >= fullWidth && nextHeight >= fullHeight) {
    return [...fullViewBox];
  }
  const cx = x + width / 2;
  const cy = y + height / 2;
  return [cx - nextWidth / 2, cy - nextHeight / 2, nextWidth, nextHeight];
}

// Keep a zoomed viewBox's centre over the map so panning cannot lose it.
export function clampViewBox(viewBox, fullViewBox) {
  const [x, y, width, height] = viewBox;
  const [fx, fy, fullWidth, fullHeight] = fullViewBox;
  const cx = Math.min(Math.max(x + width / 2, fx), fx + fullWidth);
  const cy = Math.min(Math.max(y + height / 2, fy), fy + fullHeight);
  return [cx - width / 2, cy - height / 2, width, height];
}

export function isZoomed(viewBox, fullViewBox) {
  return viewBox[2] < fullViewBox[2] - 1e-6 || viewBox[3] < fullViewBox[3] - 1e-6;
}

// Where an SVG point lands, in pixels from the SVG element's top-left corner,
// for an element of the given size drawn with preserveAspectRatio
// "xMidYMid meet".
export function svgPointToPixels([x, y], viewBox, width, height) {
  const [vx, vy, vw, vh] = viewBox;
  const scale = Math.min(width / vw, height / vh);
  const offsetX = (width - vw * scale) / 2;
  const offsetY = (height - vh * scale) / 2;
  return [offsetX + (x - vx) * scale, offsetY + (y - vy) * scale];
}

// Prefer a side that leaves the anchor visible. In a narrow frame, put
// the tooltip above or below it and keep the wrapped box inside the map.
export function tooltipPosition([x, y], frame, tooltip) {
  const gap = 12;
  const maxLeft = frame.width - tooltip.width;
  const maxTop = frame.height - tooltip.height;
  let left = x + gap;
  let top = y - tooltip.height / 2;
  if (left > maxLeft) {
    left = x - gap - tooltip.width;
    if (left < 0) {
      left = x - tooltip.width / 2;
      top = y >= tooltip.height + gap ? y - tooltip.height - gap : y + gap;
    }
  }
  return {
    left: Math.max(0, Math.min(left, maxLeft)),
    top: Math.max(0, Math.min(top, maxTop)),
  };
}

// Height in pixels assumed for the map before the browser has measured it
// (server rendering and the first paint).
export const FALLBACK_MAP_HEIGHT_PX = 700;

// SVG units per screen pixel for a viewBox drawn "xMidYMid meet" into an
// element of the given size, so fill patterns can be sized in pixels.
export function unitsPerPixel(viewBox, size) {
  const [, , vw, vh] = viewBox;
  const [width, height] = size ?? [];
  if (!(width > 0) || !(height > 0)) {
    return vh / FALLBACK_MAP_HEIGHT_PX;
  }
  return Math.max(vw / width, vh / height);
}

export function viewBoxContains(viewBox, [x, y]) {
  const [vx, vy, vw, vh] = viewBox;
  return x >= vx && x <= vx + vw && y >= vy && y <= vy + vh;
}

// Move (not zoom) a viewBox so a point sits at its centre.
export function centreViewBoxOn(viewBox, [x, y], fullViewBox) {
  const [, , width, height] = viewBox;
  return clampViewBox([x - width / 2, y - height / 2, width, height], fullViewBox);
}
