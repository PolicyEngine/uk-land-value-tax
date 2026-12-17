import { NO_DATA_DOTS, NOT_MODELLED_STRIPES, WITHHELD_HATCH } from "../../lib/constituency/colorScale";
import { NOT_MODELLED_MESSAGE, WITHHELD_MESSAGE } from "../../lib/constituency/measures";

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

function ColourRamp({ measure, scale }) {
  const labels = scale.ticks.map(measure.formatTick);
  if (labels.length === 1) {
    return (
      <p className="mt-3 flex items-center gap-2 text-xs text-slate-600">
        <Swatch style={{ backgroundColor: scale.colorFor(scale.ticks[0]) }} />
        {labels[0]}
      </p>
    );
  }
  const [low, high] = scale.domain;
  const gradient = `linear-gradient(to right, ${scale.colors.join(", ")})`;
  return (
    <>
      <div className="mt-3 h-3 w-full rounded-full" style={{ background: gradient }} aria-hidden="true" />
      <div className="relative mt-1 h-4 text-[11px] text-slate-600" aria-hidden="true">
        {scale.ticks.map((tick, index) => {
          const share = high === low ? 0 : (tick - low) / (high - low);
          const align =
            index === 0 ? "translateX(0)" : index === scale.ticks.length - 1 ? "translateX(-100%)" : "translateX(-50%)";
          return (
            <span
              key={tick}
              className="absolute whitespace-nowrap"
              style={{ left: `${share * 100}%`, transform: align }}
            >
              {labels[index]}
            </span>
          );
        })}
      </div>
      <p className="sr-only">
        {`Colours run from ${labels[0]} to ${labels.at(-1)}${
          scale.kind === "diverging" ? ", with grey for losses and teal for gains" : ""
        }.`}
      </p>
    </>
  );
}

export default function MapLegend({ measure, scale, showWithheld, showMissing, showNotModelled }) {
  return (
    <div className="map-legend" aria-label={`Legend: ${measure.label}`} role="group">
      <p className="text-sm font-semibold text-slate-800">{measure.label}</p>
      <p className="mt-1 text-xs leading-5 text-slate-500">{measure.description}</p>
      {scale.hasValues ? (
        <ColourRamp measure={measure} scale={scale} />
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
