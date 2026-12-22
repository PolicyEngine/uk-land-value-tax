import { APPROXIMATE_MESSAGE, figureParts } from "../../lib/constituency/measures";

export default function Figure({ figure, measure }) {
  const [value, interval, ...notes] = figureParts(figure, measure);
  return (
    <span className="block text-sm tabular-nums text-slate-800">
      {value}
      {interval ? (
        <span className="figure-interval mt-1 block text-xs leading-5 text-slate-600">{interval}</span>
      ) : null}
      {notes.map((note) => (
        <span
          key={note}
          className={note === APPROXIMATE_MESSAGE
            ? "mt-1 inline-block rounded bg-amber-50 px-1 text-xs font-semibold text-slate-800"
            : "mt-1 block text-xs leading-5 text-slate-600"}
        >
          {note}
        </span>
      ))}
    </span>
  );
}
