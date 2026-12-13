"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
import {
  classifyRow,
  fillForRow,
  NO_DATA_DOTS,
  NO_DATA_PATTERN_ID,
  WITHHELD_HATCH,
  WITHHELD_PATTERN_ID,
} from "../../lib/constituency/colorScale";
import {
  centreViewBoxOn,
  clampViewBox,
  isZoomed,
  svgPointToPixels,
  unitsPerPixel,
  viewBoxContains,
  viewBoxForFeature,
  zoomViewBox,
} from "../../lib/constituency/geometry";
import { WITHHELD_MESSAGE } from "../../lib/constituency/measures";

const BORDER_COLOR = "#FFFFFF";
const HIGHLIGHT_COLOR = "#101828";
const DRAG_THRESHOLD_PX = 4;

export function describeRow(row, measure) {
  const status = classifyRow(row, measure.id);
  if (status === "withheld") return WITHHELD_MESSAGE;
  if (status === "missing") return "No data";
  return `${measure.label}: ${measure.format(row[measure.id])}`;
}

// The 650 constituency paths. Memoised so hovering, which only moves the
// tooltip and the outline overlay, does not re-render every path.
const PathLayer = memo(function PathLayer({ features, fills, statuses, labels, tabbableCode }) {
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
          tabIndex={feature.code === tabbableCode ? 0 : -1}
        />
      ))}
    </g>
  );
});

// Fill patterns sized in screen pixels: at the full view one pixel covers
// more than a kilometre, so patterns sized in map units would blur into a
// flat grey.
export function MapPatterns({ pixel }) {
  const hatch = WITHHELD_HATCH.tilePx * pixel;
  const dots = NO_DATA_DOTS.tilePx * pixel;
  return (
    <defs>
      <pattern
        id={WITHHELD_PATTERN_ID}
        width={hatch}
        height={hatch}
        patternUnits="userSpaceOnUse"
        patternTransform="rotate(45)"
      >
        <rect width={hatch} height={hatch} fill={WITHHELD_HATCH.background} />
        <rect width={WITHHELD_HATCH.strokePx * pixel} height={hatch} fill={WITHHELD_HATCH.stroke} />
      </pattern>
      <pattern id={NO_DATA_PATTERN_ID} width={dots} height={dots} patternUnits="userSpaceOnUse">
        <rect width={dots} height={dots} fill={NO_DATA_DOTS.background} />
        <circle cx={dots / 2} cy={dots / 2} r={NO_DATA_DOTS.radiusPx * pixel} fill={NO_DATA_DOTS.dot} />
      </pattern>
    </defs>
  );
}

function Outline({ feature, width, dashed = false }) {
  if (!feature) return null;
  return (
    <path
      d={feature.d}
      fill="none"
      fillRule="evenodd"
      stroke={HIGHLIGHT_COLOR}
      strokeWidth={width}
      strokeDasharray={dashed ? "4 3" : undefined}
      vectorEffect="non-scaling-stroke"
      pointerEvents="none"
    />
  );
}

export default function ConstituencyMap({
  features,
  fullViewBox,
  rowsByCode,
  measure,
  scale,
  selectedCode,
  zoomTarget,
  onSelect,
}) {
  const containerRef = useRef(null);
  const svgRef = useRef(null);
  const dragRef = useRef(null);
  const suppressClickRef = useRef(false);
  const [viewBox, setViewBox] = useState(fullViewBox);
  const [hover, setHover] = useState(null);
  const [focusCode, setFocusCode] = useState(null);
  const [hasFocus, setHasFocus] = useState(false);
  const [pixelSize, setPixelSize] = useState(null);

  // Track the drawn size so fill patterns keep a fixed size on screen.
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setPixelSize([width, height]);
    });
    observer.observe(svg);
    return () => observer.disconnect();
  }, []);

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
      fillMap.set(feature.code, fillForRow(row, measure.id, scale));
      statusMap.set(feature.code, classifyRow(row, measure.id));
      labelMap.set(feature.code, `${feature.name}. ${describeRow(row, measure)}`);
    }
    return { fills: fillMap, statuses: statusMap, labels: labelMap };
  }, [features, rowsByCode, measure, scale]);

  // Frame a constituency picked from search or the table. Adjusting state
  // while rendering, rather than in an effect, avoids drawing the old view
  // first.
  const [framedTarget, setFramedTarget] = useState(null);
  if (zoomTarget !== framedTarget) {
    setFramedTarget(zoomTarget);
    const feature = zoomTarget ? featuresByCode.get(zoomTarget.code) : null;
    if (feature) {
      setViewBox(viewBoxForFeature(feature, fullViewBox));
    }
  }

  const tabbableCode = focusCode ?? selectedCode ?? order[0];
  const zoomed = isZoomed(viewBox, fullViewBox);

  function placeTooltip(code, x, y, fromFocus = false) {
    const width = containerRef.current?.clientWidth ?? 0;
    setHover({ code, x, y, fromFocus, flip: width > 0 && x > width - 220 });
  }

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
    if (event.pointerType === "touch") return;
    const code = codeFromEvent(event);
    if (!code) {
      setHover(null);
      return;
    }
    const rect = containerRef.current.getBoundingClientRect();
    placeTooltip(code, event.clientX - rect.left, event.clientY - rect.top);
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
    if (code) onSelect(code);
  }

  // Keyboard focus: pan a zoomed map so the focused constituency is in view,
  // then anchor the tooltip to it.
  function showFocusTooltip(code) {
    const feature = featuresByCode.get(code);
    const svg = svgRef.current;
    const container = containerRef.current;
    if (!feature || !svg || !container) {
      setHover(null);
      return;
    }
    let nextViewBox = viewBox;
    if (!viewBoxContains(viewBox, feature.anchor)) {
      nextViewBox = centreViewBoxOn(viewBox, feature.anchor, fullViewBox);
      setViewBox(nextViewBox);
    }
    const svgRect = svg.getBoundingClientRect();
    const containerRect = container.getBoundingClientRect();
    const [x, y] = svgPointToPixels(feature.anchor, nextViewBox, svgRect.width, svgRect.height);
    placeTooltip(code, x + svgRect.left - containerRect.left, y + svgRect.top - containerRect.top, true);
  }

  function handleFocus(event) {
    const code = codeFromEvent(event);
    if (!code) return;
    setFocusCode(code);
    setHasFocus(true);
    showFocusTooltip(code);
  }

  function handleBlur(event) {
    if (!svgRef.current?.contains(event.relatedTarget)) {
      setHasFocus(false);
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
  const selectedFeature = selectedCode ? featuresByCode.get(selectedCode) : null;
  // The paths hide the browser's focus outline, so the focused constituency
  // gets a dashed outline for as long as it has focus (Escape only closes the
  // tooltip). The selected one already has a solid outline.
  const focusFeature =
    hasFocus && focusCode && focusCode !== selectedCode ? featuresByCode.get(focusCode) : null;
  const pointerFeature =
    hoverFeature && !hover.fromFocus && hoverFeature.code !== selectedCode && hoverFeature !== focusFeature
      ? hoverFeature
      : null;

  return (
    <div ref={containerRef} className="constituency-map relative">
      <div className="absolute right-2 top-2 z-[2] flex flex-col gap-1">
        <button
          type="button"
          className="map-zoom-button"
          aria-label="Zoom in"
          onClick={() => setViewBox((current) => zoomViewBox(current, 0.5, fullViewBox))}
        >
          +
        </button>
        <button
          type="button"
          className="map-zoom-button"
          aria-label="Zoom out"
          disabled={!zoomed}
          onClick={() =>
            setViewBox((current) => clampViewBox(zoomViewBox(current, 2, fullViewBox), fullViewBox))
          }
        >
          −
        </button>
        <button
          type="button"
          className="map-zoom-button text-xs"
          aria-label="Show the whole map"
          disabled={!zoomed}
          onClick={() => setViewBox(fullViewBox)}
        >
          ⟲
        </button>
      </div>

      <svg
        ref={svgRef}
        viewBox={viewBox.join(" ")}
        preserveAspectRatio="xMidYMid meet"
        className="h-full w-full"
        style={{ touchAction: zoomed ? "none" : "auto", cursor: zoomed ? "grab" : "default" }}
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
        <MapPatterns pixel={unitsPerPixel(viewBox, pixelSize)} />
        <PathLayer
          features={features}
          fills={fills}
          statuses={statuses}
          labels={labels}
          tabbableCode={tabbableCode}
        />
        <Outline feature={selectedFeature} width={2.5} />
        <Outline feature={focusFeature} width={2} dashed />
        <Outline feature={pointerFeature} width={1.5} />
      </svg>

      {hover && hoverFeature ? (
        <div
          className="map-tooltip pointer-events-none absolute z-[3]"
          style={{
            left: hover.x,
            top: hover.y,
            transform: `translate(${hover.flip ? "calc(-100% - 12px)" : "12px"}, -50%)`,
          }}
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
