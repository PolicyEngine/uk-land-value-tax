export default function IllustrativeBanner({ label }) {
  return (
    <div role="note" aria-label="Illustrative data" className="note-card mb-6 rounded-2xl p-5">
      <p className="eyebrow note-eyebrow">Illustrative data</p>
      <p className="note-body mt-2 text-sm leading-6">
        The figures on this tab are synthetic or placeholder values, not model results, so they
        say nothing about any constituency. They show how the map and table will look once
        results are published.
        {label ? ` Data set: ${label}.` : null}
      </p>
    </div>
  );
}
