# Schemas

`constituency_results.v1.json` is the contract for published constituency results: the file the map and the downloadable tables read. Rows the disclosure pass withholds carry `withheld: true` and null values. Files with `illustrative: true` hold synthetic or placeholder data, and every view that reads them says so.
