# Westminster constituency boundaries (July 2024)

`westminster_2024_buc.geo.json` holds the 650 Westminster parliamentary constituencies in force from the July 2024 general election (543 in England, 57 in Scotland, 32 in Wales, 18 in Northern Ireland). The constituency map draws them.

## Source

| Field | Value |
|---|---|
| Publisher | Office for National Statistics, Open Geography Portal |
| Dataset | Westminster Parliamentary Constituencies (July 2024) Boundaries UK BUC (ArcGIS item `ef63f363ac824b79ae9670744fcc4307`) |
| Generalisation | BUC: ultra generalised (500 m), clipped to the coastline |
| Query URL | `https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/Westminster_Parliamentary_Constituencies_July_2024_Boundaries_UK_BUC/FeatureServer/0/query?where=1%3D1&outFields=PCON24CD%2CPCON24NM&returnGeometry=true&outSR=27700&geometryPrecision=0&orderByFields=PCON24CD&f=json` |
| Retrieved | 2026-12-13T13:43:15Z |
| Licence | Open Government Licence v3.0 (the item's licence link: https://www.ons.gov.uk/methodology/geography/licences) |
| Downloaded file | Esri JSON, 659,689 bytes, sha256 `96f20f217262616e6b6070c24223e647a5fd38ccbd9714c833c71d6ebe2e6837` |
| Committed file | quantised GeoJSON-shaped file in EPSG:27700 (not WGS84), 516,398 bytes, sha256 `a823a5e9a92b9f8a6724720ef36963b9e3f0c90f3af3aa626e3ded4b7d0137fc` |

Required attribution, which the map footer shows:

> Source: Office for National Statistics licensed under the Open Government Licence v.3.0
>
> Contains OS data © Crown copyright and database right 2024

## How the committed file was made

```bash
curl -sS "<query URL above>" -o pcon24_buc_esri.json
cd dashboard
bun scripts/build_constituency_geometry.js pcon24_buc_esri.json
```

`scripts/build_constituency_geometry.js` keeps the British National Grid coordinates (EPSG:27700) the query asks for, divides them by 100 and rounds them, so each unit is 100 m and the map can draw them as SVG coordinates without a projection library. It drops consecutive duplicate points and the rings that collapse at that grid (50 islets of about a hectare or less, 36 of them in Na h-Eileanan an Iar), groups each hole with the outer ring that contains it, and winds outer rings anticlockwise and holes clockwise. The result is GeoJSON in shape but not RFC 7946 GeoJSON: its coordinates are EPSG:27700 on a 100 m grid, not WGS84 longitude and latitude, so generic GeoJSON tools will misplace it unless told the coordinate system. The ONS 500 m generalisation is the only line simplification. Feature properties are `code` (the ONS `PCON24CD`) and `name` (`PCON24NM`).
