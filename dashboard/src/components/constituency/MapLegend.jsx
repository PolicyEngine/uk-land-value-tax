import {
  NO_DATA_FILL,
  WITHHELD_HATCH,
} from "../../lib/constituency/colorScale";
import { WITHHELD_MESSAGE } from "../../lib/constituency/measures";

function Swatch({ style }) {
  return <span aria-hidden="true" className="inline-block h-4 w-6 shrink-0 rounded-sm border border-slate-300" style={style} />;
}

const HATCH_STYLE = {
  backgroundColor: WITHHELD_HATCH.background,
  backgroundImage: `repeating-linear-gradient(45deg, ${WITHHELD_HATCH.stroke} 0 2px, transparent 2px 6px)`,
};

export default function MapLegend({ measure, scale, showWithheld, showMissing }) {
  const [low, high] = scale.domain;
  const gradient = `linear-gradient(to right, ${scale.colors.join(", ")})`;
  return (
    <div className="map-legend" aria-label={`Legend: ${measure.label}`} role="group">
      <p className="text-sm font-semibold text-slate-800">{measure.label}</p>
      <p className="mt-1 text-xs leading-5 text-slate-500">{measure.description}</p>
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
              {measure.formatTick(tick)}
            </span>
          );
        })}
      </div>
      <p className="sr-only">
        {`Colours run from ${measure.formatTick(low)} to ${measure.formatTick(high)}${
          scale.kind === "diverging" ? ", with grey for losses and teal for gains" : ""
        }.`}
      </p>
      <ul className="mt-3 space-y-2 text-xs text-slate-600">
        {showWithheld ? (
          <li className="flex items-center gap-2">
            <Swatch style={HATCH_STYLE} />
            {WITHHELD_MESSAGE}
          </li>
        ) : null}
        {showMissing ? (
          <li className="flex items-center gap-2">
            <Swatch style={{ backgroundColor: NO_DATA_FILL }} />
            No data
          </li>
        ) : null}
      </ul>
    </div>
  );
}
