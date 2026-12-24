"use client";

import { useId, useMemo, useState } from "react";
import { NO_MATCH_MESSAGE, searchConstituencies } from "../../lib/constituency/search";

// A combobox: type part of a constituency name, then pick a match with the
// mouse or the arrow keys and Enter.
export default function ConstituencySearch({ items, query, onQueryChange, onSelect, showNoMatch, inputRef }) {
  const id = useId();
  const listboxId = `${id}-listbox`;
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(0);
  const matches = useMemo(() => searchConstituencies(items, query, 8), [items, query]);
  const noMatch = showNoMatch && query.trim() !== "" && matches.length === 0;
  const expanded = open && matches.length > 0;
  const active = expanded ? matches[Math.min(highlight, matches.length - 1)] : null;

  function choose(item) {
    onQueryChange(item.name);
    onSelect(item.code);
    setOpen(false);
  }

  function handleKeyDown(event) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setOpen(true);
      setHighlight((current) => (matches.length ? (current + 1) % matches.length : 0));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      setHighlight((current) => (matches.length ? (current - 1 + matches.length) % matches.length : 0));
    } else if (event.key === "Enter") {
      if (active) {
        event.preventDefault();
        choose(active);
      }
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  return (
    <div className="relative w-full sm:w-72">
      <label htmlFor={`${id}-input`} className="sr-only">
        Search constituencies by name
      </label>
      <input
        ref={inputRef}
        id={`${id}-input`}
        type="search"
        role="combobox"
        aria-expanded={expanded}
        aria-controls={listboxId}
        aria-autocomplete="list"
        aria-activedescendant={active ? `${id}-option-${active.code}` : undefined}
        autoComplete="off"
        placeholder="Search constituencies"
        className="constituency-search w-full"
        value={query}
        onChange={(event) => {
          onQueryChange(event.target.value);
          setHighlight(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={handleKeyDown}
      />
      <ul
        id={listboxId}
        role="listbox"
        aria-label="Matching constituencies"
        className={`constituency-search-list ${expanded ? "" : "hidden"}`}
      >
        {expanded
          ? matches.map((item) => (
              <li
                key={item.code}
                id={`${id}-option-${item.code}`}
                role="option"
                aria-selected={item === active}
                className={item === active ? "active" : ""}
                onMouseDown={(event) => {
                  event.preventDefault();
                  choose(item);
                }}
              >
                {item.name}
              </li>
            ))
          : null}
      </ul>
      <p role="status" className="text-sm text-slate-600">
        {noMatch ? <span className="mt-2 block">{NO_MATCH_MESSAGE}</span> : null}
      </p>
    </div>
  );
}
