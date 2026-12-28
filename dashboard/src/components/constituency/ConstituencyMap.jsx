"use client";

import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  classifyRow,
  fillForRow,
  NO_DATA_DOTS,
  NO_DATA_PATTERN_ID,
  NOT_MODELLED_PATTERN_ID,
  NOT_MODELLED_STRIPES,
  WITHHELD_HATCH,
  WITHHELD_PATTERN_ID,
} from "../../lib/constituency/colorScale";
import {
  centreViewBoxOn,
  clampViewBox,
  isZoomed,
  svgPointToPixels,
  tooltipPosition,
  unitsPerPixel,
  viewBoxContains,
  viewBoxForFeature,
  viewBoxForFeatures,
  zoomViewBox,
} from "../../lib/constituency/geometry";
import { ESTIMATE_MESSAGE, figureParts, LAND_MEASURE, NOT_MODELLED_MESSAGE } from "../../lib/constituency/measures";
import { londonFeatures, zoomPlaces } from "../../lib/constituency/places";

const BORDER_COLOR = "#FFFFFF";
const HIGHLIGHT_COLOR = "#101828";
const DRAG_THRESHOLD_PX = 4;
const LABEL_PX = 13;

export function describeRow(row, measure) {
  if (row?.notModelled) return NOT_MODELLED_MESSAGE;
  const parts = figureParts(row?.[measure.id], measure);
  if (classifyRow(row, measure.id) !== "value") return parts[0];
  const known = row[measure.id].direction === "no_change";
  if (measure !== LAND_MEASURE && !known) parts.splice(1, 0, ESTIMATE_MESSAGE);
  return [measure.label, ...parts].map((part) => part.replace(/\.$/, "")).join(". ");
}

// Follow the size an SVG is drawn at, so patterns and text keep a fixed size
// on screen.
function useDrawnSize(svgRef) {
  const [size, setSize] = useState(null);
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setSize([width, height]);
    });
    observer.observe(svg);
    return () => observer.disconnect();
  }, [svgRef]);
  return size;
}

// Drawn inside the map, so a screenshot or a copy of the graphic keeps it.
function InventedDataLabel({ viewBox: [x, y], pixel }) {
  return (
    <text
      x={x + 6 * pixel}
      y={y + (LABEL_PX + 5) * pixel}
      fontSize={LABEL_PX * pixel}
      fontWeight={700}
      fill={HIGHLIGHT_COLOR}
      stroke={BORDER_COLOR}
      strokeWidth={4 * pixel}
      strokeLinejoin="round"
      paintOrder="stroke"
      pointerEvents="none"
    >
      <tspan>Invented data,</tspan>
      <tspan x={x + 6 * pixel} dy={(LABEL_PX + 2) * pixel}>not real results</tspan>
    </text>
  );
}

// The 650 constituency paths. Memoised so hovering, which only moves the
// tooltip and the outline overlay, does not re-render every path.
const PathLayer = memo(function PathLayer({ features, fills, statuses, labels, tabbableCode, selectedCode }) {
  return (
    <g>
      {features.map((feature) => (
        <path
          key={feature.code}
          data-code={feature.code}
          data-status={statuses.get(feature.code)}
          d={feature.d}
          fill={fills.get(feature.code)}
          fillRule="evenodd"
          stroke={BORDER_COLOR}
          strokeWidth={0.5}
          vectorEffect="non-scaling-stroke"
          className="constituency-path"
          role="button"
          aria-label={labels.get(feature.code)}
          aria-pressed={feature.code === selectedCode}
          tabIndex={feature.code === tabbableCode ? 0 : -1}
        />
      ))}
    </g>
  );
});

// Fill patterns sized in screen pixels: at the full view one pixel covers
// more than a kilometre, so patterns sized in map units would blur into a
// flat grey.
// The inset has its own copies, because the two maps differ in scale.
export function MapPatterns({ pixel, suffix = "" }) {
  const hatch = WITHHELD_HATCH.tilePx * pixel;
  const dots = NO_DATA_DOTS.tilePx * pixel;
  const stripes = NOT_MODELLED_STRIPES.tilePx * pixel;
  return (
    <defs>
      <pattern
        id={WITHHELD_PATTERN_ID + suffix}
        width={hatch}
        height={hatch}
        patternUnits="userSpaceOnUse"
        patternTransform="rotate(45)"
      >
        <rect width={hatch} height={hatch} fill={WITHHELD_HATCH.background} />
        <rect width={WITHHELD_HATCH.strokePx * pixel} height={hatch} fill={WITHHELD_HATCH.stroke} />
      </pattern>
      <pattern id={NO_DATA_PATTERN_ID + suffix} width={dots} height={dots} patternUnits="userSpaceOnUse">
        <rect width={dots} height={dots} fill={NO_DATA_DOTS.background} />
        <circle cx={dots / 2} cy={dots / 2} r={NO_DATA_DOTS.radiusPx * pixel} fill={NO_DATA_DOTS.dot} />
      </pattern>
      <pattern id={NOT_MODELLED_PATTERN_ID + suffix} width={stripes} height={stripes} patternUnits="userSpaceOnUse">
        <rect width={stripes} height={stripes} fill={NOT_MODELLED_STRIPES.background} />
        <rect width={stripes} height={NOT_MODELLED_STRIPES.strokePx * pixel} fill={NOT_MODELLED_STRIPES.stroke} />
      </pattern>
    </defs>
  );
}

function Outline({ feature, width, dashed = false }) {
  if (!feature) return null;
  const line = { d: feature.d, fill: "none", vectorEffect: "non-scaling-stroke", pointerEvents: "none" };
  // White on both sides keeps the outline clear of the darkest colours.
  return (
    <>
      <path {...line} stroke={BORDER_COLOR} strokeWidth={width + 2.5} />
      <path {...line} stroke={HIGHLIGHT_COLOR} strokeWidth={width} strokeDasharray={dashed ? "4 3" : undefined} />
    </>
  );
}

// London's 75 seats are too small to see or click on the whole map. This
// enlarged copy is for the pointer only: every seat is already in the main
// map for the keyboard and screen readers.
export function LondonInset({ features, fills, selectedCode, hoverCode, illustrative }) {
  const svgRef = useRef(null);
  const viewBox = useMemo(() => viewBoxForFeatures(features, 0.03), [features]);
  const pixel = unitsPerPixel(viewBox, useDrawnSize(svgRef));
  const find = (code) => features.find((feature) => feature.code === code);
  return (
    <div className="constituency-inset">
      <p className="text-xs font-semibold text-slate-700">London, enlarged</p>
      <svg ref={svgRef} viewBox={viewBox.join(" ")} className="w-full" aria-hidden="true">
        <MapPatterns pixel={pixel} suffix="-london" />
        {features.map((feature) => (
          <path
            key={feature.code}
            data-code={feature.code}
            d={feature.d}
            fill={fills.get(feature.code).replace(/^url\((.*)\)$/, "url($1-london)")}
            fillRule="evenodd"
            stroke={BORDER_COLOR}
            strokeWidth={0.75}
            vectorEffect="non-scaling-stroke"
            className="constituency-path"
          />
        ))}
        <Outline feature={find(selectedCode)} width={2.5} />
        <Outline feature={hoverCode === selectedCode ? null : find(hoverCode)} width={1.5} />
        {illustrative ? <InventedDataLabel viewBox={viewBox} pixel={pixel} /> : null}
      </svg>
    </div>
  );
}

function PlacePicker({ places, value, onPick }) {
  const id = useId();
  const options = (group) => group.map(({ id, name }) => <option key={id} value={id}>{name}</option>);
  return (
    <div className="flex min-w-0 items-center gap-2">
      <label htmlFor={id} className="shrink-0 text-sm font-semibold text-slate-700">Zoom to</label>
      <select id={id} className="map-place-select" value={value} onChange={(event) => onPick(event.target.value)}>
        <option value="">Whole map</option>
        {/* The current view isn't one of the places. */}
        <option value="other" hidden>Part of the map</option>
        <optgroup label="Regions and nations">{options(places.regions)}</optgroup>
        <optgroup label="Cities">{options(places.cities)}</optgroup>
      </select>
    </div>
  );
}

export default function ConstituencyMap({
  features,
  fullViewBox,
  rowsByCode,
  measure,
  illustrative,
  selection,
  onSelect,
}) {
  const containerRef = useRef(null);
  const svgRef = useRef(null);
  const tooltipRef = useRef(null);
  const dragRef = useRef(null);
  const suppressClickRef = useRef(false);
  const [manualView, setManualView] = useState(null);
  const [hover, setHover] = useState(null);
  const [focusCode, setFocusCode] = useState(null);
  const pixelSize = useDrawnSize(svgRef);
  const places = useMemo(() => zoomPlaces(features), [features]);
  const london = useMemo(() => londonFeatures(features), [features]);

  const featuresByCode = useMemo(
    () => new Map(features.map((feature) => [feature.code, feature])),
    [features],
  );
  const order = useMemo(
    () =>
      [...features]
        .sort((a, b) => a.name.localeCompare(b.name, "en-GB"))
        .map((feature) => feature.code),
    [features],
  );

  const { fills, statuses, labels } = useMemo(() => {
    const fillMap = new Map();
    const statusMap = new Map();
    const labelMap = new Map();
    for (const feature of features) {
      const row = rowsByCode.get(feature.code);
      fillMap.set(feature.code, fillForRow(row, measure));
      statusMap.set(feature.code, classifyRow(row, measure.id));
      labelMap.set(feature.code, `${feature.name}. ${describeRow(row, measure)}`);
    }
    return { fills: fillMap, statuses: statusMap, labels: labelMap };
  }, [features, rowsByCode, measure]);

  // A manual pan or zoom applies only until the next selection.
  const selectedCode = selection.code;
  const selectedFeature = featuresByCode.get(selectedCode);
  const viewBox = manualView?.selection === selection
    ? manualView.viewBox
    : selectedFeature ? viewBoxForFeature(selectedFeature, fullViewBox) : fullViewBox;

  function setViewBox(next, place) {
    setManualView({ selection, viewBox: next, place });
  }

  function zoomTo(id) {
    const place = [...places.regions, ...places.cities].find((item) => item.id === id);
    setHover(null);
    setViewBox(place?.viewBox ?? fullViewBox, id);
  }

  const tabbableCode = focusCode ?? selectedFeature?.code ?? order[0];
  const zoomed = isZoomed(viewBox, fullViewBox);
  const pixel = unitsPerPixel(viewBox, pixelSize);
  const place = zoomed ? (manualView?.selection === selection && manualView.place) || "other" : "";

  // Measure after wrapping the text and before paint, including after the
  // SVG resize observer updates its size or the map changes its viewBox.
  useLayoutEffect(() => {
    const tooltip = tooltipRef.current;
    if (!tooltip || !hover) return;
    const frame = containerRef.current.getBoundingClientRect();
    let point = [hover.x, hover.y];
    if (hover.fromFocus) {
      const drawn = svgRef.current?.getBoundingClientRect?.() ?? frame;
      const [x, y] = svgPointToPixels(featuresByCode.get(hover.code).anchor, viewBox, drawn.width, drawn.height);
      point = [x + drawn.left - frame.left, y + drawn.top - frame.top];
    }
    const { left, top } = tooltipPosition(point, frame, tooltip.getBoundingClientRect());
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${top}px`;
  });

  function codeFromEvent(event) {
    return event.target?.getAttribute?.("data-code") ?? null;
  }

  function handlePointerDown(event) {
    suppressClickRef.current = false;
    if (!zoomed || event.button !== 0) return;
    dragRef.current = { x: event.clientX, y: event.clientY, viewBox, moved: false };
  }

  function handlePointerMove(event) {
    const drag = dragRef.current;
    if (drag) {
      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return;
      // A finger moving up or down scrolls the page, so leave the map still.
      if (!drag.moved && event.pointerType === "touch" && Math.abs(dy) >= Math.abs(dx)) return;
      if (!drag.moved) {
        drag.moved = true;
        svgRef.current?.setPointerCapture?.(event.pointerId);
      }
      const rect = svgRef.current.getBoundingClientRect();
      const unitsPerPixel = Math.max(drag.viewBox[2] / rect.width, drag.viewBox[3] / rect.height);
      const [x, y, width, height] = drag.viewBox;
      setViewBox(
        clampViewBox([x - dx * unitsPerPixel, y - dy * unitsPerPixel, width, height], fullViewBox),
      );
      setHover(null);
      return;
    }
    trackHover(event);
  }

  function trackHover(event) {
    if (event.pointerType === "touch") return;
    const code = codeFromEvent(event);
    if (!code) {
      setHover(null);
      return;
    }
    const rect = containerRef.current.getBoundingClientRect();
    setHover({ code, x: event.clientX - rect.left, y: event.clientY - rect.top });
  }

  function handlePointerUp() {
    if (dragRef.current?.moved) {
      suppressClickRef.current = true;
    }
    dragRef.current = null;
  }

  function handleClick(event) {
    if (suppressClickRef.current) {
      suppressClickRef.current = false;
      return;
    }
    const code = codeFromEvent(event);
    if (code) {
      setHover(null);
      onSelect(code);
    }
  }

  function handleFocus(event) {
    const code = codeFromEvent(event);
    const feature = featuresByCode.get(code);
    if (!feature) return;
    if (!viewBoxContains(viewBox, feature.anchor)) {
      setViewBox(centreViewBoxOn(viewBox, feature.anchor, fullViewBox));
    }
    setFocusCode(code);
    setHover({ code, fromFocus: true });
  }

  function handleBlur(event) {
    if (!svgRef.current?.contains(event.relatedTarget)) {
      setFocusCode(null);
      setHover((current) => (current?.fromFocus ? null : current));
    }
  }

  function focusConstituency(code) {
    const element = svgRef.current?.querySelector(`[data-code="${code}"]`);
    element?.focus();
  }

  function handleKeyDown(event) {
    const code = codeFromEvent(event);
    if (!code) return;
    const index = order.indexOf(code);
    let next = null;
    switch (event.key) {
      case "ArrowRight":
      case "ArrowDown":
        next = order[(index + 1) % order.length];
        break;
      case "ArrowLeft":
      case "ArrowUp":
        next = order[(index - 1 + order.length) % order.length];
        break;
      case "Home":
        next = order[0];
        break;
      case "End":
        next = order[order.length - 1];
        break;
      case "Enter":
      case " ":
        event.preventDefault();
        onSelect(code);
        return;
      case "Escape":
        setHover(null);
        return;
      default:
        return;
    }
    event.preventDefault();
    focusConstituency(next);
  }

  const hoverFeature = hover ? featuresByCode.get(hover.code) : null;
  const hoverRow = hover ? rowsByCode.get(hover.code) : null;
  // The paths hide the browser's focus outline, so the focused constituency
  // gets a dashed outline for as long as it has focus (Escape only closes the
  // tooltip). The selected one already has a solid outline.
  const focusFeature =
    focusCode && focusCode !== selectedCode ? featuresByCode.get(focusCode) : null;
  const pointerFeature =
    hoverFeature && !hover.fromFocus && hoverFeature.code !== selectedCode && hoverFeature !== focusFeature
      ? hoverFeature
      : null;

  return (
    <div ref={containerRef} className="constituency-map relative">
      <div className="constituency-map-bar">
        <PlacePicker places={places} value={place} onPick={zoomTo} />
        <div className="flex gap-1">
          <button
            type="button"
            className="map-zoom-button"
            aria-label="Zoom in"
            onClick={() => setViewBox(zoomViewBox(viewBox, 0.5, fullViewBox))}
          >
            +
          </button>
          <button
            type="button"
            className="map-zoom-button"
            aria-label="Zoom out"
            disabled={!zoomed}
            onClick={() => setViewBox(clampViewBox(zoomViewBox(viewBox, 2, fullViewBox), fullViewBox))}
          >
            −
          </button>
        </div>
      </div>

      <div className="constituency-map-panels">
        <svg
          ref={svgRef}
          viewBox={viewBox.join(" ")}
          preserveAspectRatio="xMidYMid meet"
          className="constituency-map-main"
          // One finger moving up or down scrolls the page, even over a zoomed map.
          // Moving sideways first drags the map.
          style={{ touchAction: zoomed ? "pan-y" : "auto", cursor: zoomed ? "grab" : "default" }}
          role="group"
          aria-label={`Map of ${features.length} Westminster constituencies coloured by ${measure.label.toLowerCase()}. Tab into the map, then use the arrow keys to move between constituencies in alphabetical order and Enter to select one.`}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          onPointerLeave={() => setHover((current) => (current?.fromFocus ? current : null))}
          onClick={handleClick}
          onFocus={handleFocus}
          onBlur={handleBlur}
          onKeyDown={handleKeyDown}
        >
          <MapPatterns pixel={pixel} />
          <PathLayer
            features={features}
            fills={fills}
            statuses={statuses}
            labels={labels}
            tabbableCode={tabbableCode}
            selectedCode={selectedCode}
          />
          <Outline feature={selectedFeature} width={2.5} />
          <Outline feature={focusFeature} width={2} dashed />
          <Outline feature={pointerFeature} width={1.5} />
          {illustrative ? <InventedDataLabel viewBox={viewBox} pixel={pixel} /> : null}
        </svg>
        {london.length ? (
          <div
            onPointerMove={trackHover}
            onPointerLeave={() => setHover(null)}
            onClick={handleClick}
          >
            <LondonInset
              features={london}
              fills={fills}
              selectedCode={selectedCode}
              hoverCode={hover?.code}
              illustrative={illustrative}
            />
          </div>
        ) : null}
      </div>

      {hover && hoverFeature ? (
        <div
          ref={tooltipRef}
          className="map-tooltip pointer-events-none absolute z-[3]"
          role="presentation"
        >
          <p className="font-semibold text-slate-900">{hoverFeature.name}</p>
          <p className="mt-1 text-slate-700">{describeRow(hoverRow, measure)}</p>
        </div>
      ) : null}

      <p className="sr-only" aria-live="polite">
        {hover?.fromFocus && hoverFeature ? labels.get(hoverFeature.code) : ""}
      </p>
    </div>
  );
}
