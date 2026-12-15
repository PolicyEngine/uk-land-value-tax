"use client";

import { useMemo, useState } from "react";
import { TABLE_COLUMNS, WITHHELD_MESSAGE } from "../../lib/constituency/measures";
import { nextSortState, sortRows } from "../../lib/constituency/sortRows";

const NAME_COLUMN = { id: "name", label: "Constituency" };

function SortButton({ column, sort, onSort }) {
  const active = sort.key === column.id;
  const arrow = active ? (sort.direction === "asc" ? "▲" : "▼") : "";
  return (
    <button type="button" className="table-sort-button" onClick={() => onSort(column.id)}>
      {column.label}
      <span aria-hidden="true" className="ml-1 inline-block w-3">
        {arrow}
      </span>
    </button>
  );
}

function Blank({ label }) {
  return (
    <>
      <span aria-hidden="true">—</span>
      <span className="sr-only">{label}</span>
    </>
  );
}

function cellContent(row, column) {
  const value = row[column.id];
  if (row.withheld) return <Blank label="Withheld" />;
  if (typeof value !== "number" || !Number.isFinite(value)) return <Blank label="No data" />;
  return column.format(value);
}

export default function ConstituencyTable({ rows, columns = TABLE_COLUMNS, selectedCode, onShowOnMap }) {
  const [sort, setSort] = useState({ key: "name", direction: "asc" });
  const sorted = useMemo(() => sortRows(rows, sort.key, sort.direction), [rows, sort]);

  return (
    <div className="constituency-table-wrap" tabIndex={0} role="region" aria-label="Constituency results table">
      <table className="data-table constituency-table">
        <caption className="sr-only">
          {`Results for ${rows.length} constituencies. Select a column heading to sort; rows without a figure always sort last.`}
        </caption>
        <thead>
          <tr>
            {[NAME_COLUMN, ...columns].map((column) => (
              <th
                key={column.id}
                scope="col"
                aria-sort={
                  sort.key === column.id
                    ? sort.direction === "asc"
                      ? "ascending"
                      : "descending"
                    : "none"
                }
                className={column.id === "name" ? "" : "text-right"}
              >
                <SortButton column={column} sort={sort} onSort={(key) => setSort((current) => nextSortState(current, key))} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row) => (
            <tr
              key={row.code}
              data-code={row.code}
              data-withheld={row.withheld ? "true" : undefined}
              className={row.code === selectedCode ? "selected" : ""}
            >
              <th scope="row" className="font-medium">
                <button type="button" className="table-name-button" onClick={() => onShowOnMap(row.code)}>
                  {row.name}
                </button>
                {row.withheld ? (
                  <span className="withheld-badge" title={WITHHELD_MESSAGE}>
                    Withheld
                  </span>
                ) : null}
              </th>
              {columns.map((column) => (
                <td
                  key={column.id}
                  className={`text-right tabular-nums ${row.withheld ? "text-slate-400" : ""}`}
                  title={row.withheld ? WITHHELD_MESSAGE : undefined}
                >
                  {cellContent(row, column)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 ? (
        <p className="p-6 text-center text-sm text-slate-500">No constituency matches that search.</p>
      ) : null}
    </div>
  );
}
