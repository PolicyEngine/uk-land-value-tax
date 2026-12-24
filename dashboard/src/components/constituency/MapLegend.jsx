import { classesFor, NO_DATA_DOTS, NOT_MODELLED_STRIPES, WITHHELD_HATCH } from "../../lib/constituency/colorScale";
import { LAND_MEASURE, NOT_MODELLED_MESSAGE, WITHHELD_MESSAGE } from "../../lib/constituency/measures";

function Swatch({ style }) {
  return <span aria-hidden="true" className="inline-block h-4 w-6 shrink-0 rounded-sm border border-slate-300" style={style} />;
}

function stripeStyle({ background, stroke, strokePx, tilePx }, direction) {
  return {
    backgroundColor: background,
    backgroundImage: `repeating-linear-gradient(${direction}, ${stroke} 0 ${strokePx}px, transparent ${strokePx}px ${tilePx}px)`,
  };
}

const HATCH_STYLE = stripeStyle(WITHHELD_HATCH, "45deg");
const STRIPES_STYLE = stripeStyle(NOT_MODELLED_STRIPES, "to bottom");

const DOTS_STYLE = {
  backgroundColor: NO_DATA_DOTS.background,
  backgroundImage: `radial-gradient(circle, ${NO_DATA_DOTS.dot} ${NO_DATA_DOTS.radiusPx}px, transparent ${NO_DATA_DOTS.radiusPx + 0.4}px)`,
  backgroundSize: `${NO_DATA_DOTS.tilePx}px ${NO_DATA_DOTS.tilePx}px`,
};

function Classes({ measure }) {
  const classes = classesFor(measure);
  const change = measure.palette === "change";
  return (
    <>
      <ul className="mt-3 space-y-1 text-xs text-slate-700">
        {[...classes].reverse().map(({ label, color }) => (
          <li key={label} className="flex items-center gap-2">
            <Swatch style={{ backgroundColor: color }} />
            {label}
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs leading-5 text-slate-600">
        {change
          ? "The two darkest colours cover everything beyond the scale, however large. "
          : null}
        {`An amount on an edge, such as ${measure.formatCut(measure.cuts[1])}, counts in the larger band. `}
        {measure === LAND_MEASURE ? null : "A colour means the same in both swaps."}
      </p>
    </>
  );
}

export default function MapLegend({ measure, threshold, hasValues, showWithheld, showMissing, showNotModelled }) {
  return (
    <div className="map-legend" aria-label={`Legend: ${measure.label}`} role="group">
      <p className="text-sm font-semibold text-slate-800">{measure.label}</p>
      <p className="mt-1 text-xs leading-5 text-slate-500">{measure.description(threshold)}</p>
      {hasValues ? (
        <Classes measure={measure} />
      ) : (
        <p className="mt-3 text-xs text-slate-600">This file has no figures for this measure.</p>
      )}
      <ul className="mt-3 space-y-2 text-xs text-slate-600">
        {showWithheld ? (
          <li className="flex items-center gap-2">
            <Swatch style={HATCH_STYLE} />
            {WITHHELD_MESSAGE}
          </li>
        ) : null}
        {showMissing ? (
          <li className="flex items-center gap-2">
            <Swatch style={DOTS_STYLE} />
            No data
          </li>
        ) : null}
        {showNotModelled ? (
          <li className="flex items-center gap-2">
            <Swatch style={STRIPES_STYLE} />
            {NOT_MODELLED_MESSAGE}
          </li>
        ) : null}
      </ul>
    </div>
  );
}
