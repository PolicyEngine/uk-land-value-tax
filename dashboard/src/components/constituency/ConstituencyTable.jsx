"use client";

import { useMemo, useState } from "react";
import Figure from "./Figure";
import { classOf } from "../../lib/constituency/colorScale";
import { LAND_MEASURE, NOT_MODELLED_MESSAGE } from "../../lib/constituency/measures";
import { NO_MATCH_MESSAGE } from "../../lib/constituency/search";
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

export default function ConstituencyTable({ rows, columns, selectedCode, onShowOnMap }) {
  const [sort, setSort] = useState({ key: "name", direction: "asc" });
  const sorted = useMemo(() => {
    const column = columns.find(({ id }) => id === sort.key);
    // The land preview has figures, not bands.
    const shown = column && column !== LAND_MEASURE ? (value) => classOf(value, column) : undefined;
    return sortRows(rows, sort.key, sort.direction, shown);
  }, [rows, columns, sort]);

  // Return to the first column when the selected measure changes. Explicit
  // roles preserve table semantics when narrow screens stack cells with grid.
  return (
    <div
      key={columns[0].id}
      className="constituency-table-wrap"
      tabIndex={0}
      role="region"
      aria-label="Constituency results table"
    >
      <table className="data-table constituency-table" role="table" style={{ "--measure-count": columns.length }}>
        <caption className="sr-only">
          {`Results for ${rows.length} constituencies. Select a column heading to sort. Rows without a figure always sort last.`}
        </caption>
        <thead role="rowgroup">
          <tr role="row">
            {[NAME_COLUMN, ...columns].map((column) => (
              <th
                key={column.id}
                scope="col"
                role="columnheader"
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
        <tbody role="rowgroup">
          {sorted.map((row) => (
            <tr
              key={row.code}
              data-code={row.code}
              role="row"
              aria-current={row.code === selectedCode ? "true" : undefined}
              className={row.code === selectedCode ? "selected" : ""}
            >
              <th scope="row" role="rowheader" className="font-medium">
                <button type="button" className="table-name-button" onClick={() => onShowOnMap(row.code)}>
                  {row.name}
                </button>
              </th>
              {columns.map((column) => (
                <td key={column.id} role="cell" className="text-right align-top tabular-nums">
                  {row.notModelled ? NOT_MODELLED_MESSAGE : <Figure figure={row[column.id]} measure={column} />}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 ? (
        <p className="p-6 text-center text-sm text-slate-500">{NO_MATCH_MESSAGE}</p>
      ) : null}
    </div>
  );
}
