// Links to the two files exactly as published. The browser saves the bytes
// that passed the checksum, not a second copy from the server.
export default function Downloads({ files, illustrative }) {
  const name = `uk-land-value-tax-results${illustrative ? "-INVENTED-DATA" : ""}`;
  return (
    <section className="mt-5 text-sm leading-6 text-slate-600">
      <h3 className="font-semibold text-slate-800">Download the results</h3>
      <ul className="mt-1 flex flex-wrap gap-x-5 gap-y-1">
        <li><a href={files.csv} download={`${name}.csv`}>Results table (CSV)</a></li>
        <li><a href={files.meta} download={`${name}.meta.json`}>About the results (JSON)</a></li>
      </ul>
      <p className="mt-1 text-xs leading-5">
        {illustrative ? "Both files hold invented data. " : ""}
        The table covers both swaps, every area and every measure. It gives each estimate and its 90% interval, not the bands on this page. The pattern across constituencies is likely to be more reliable than any one constituency’s figure, so read each figure with its interval.
      </p>
    </section>
  );
}
