# Westminster constituency regions

`westminster_2024_regions.json` links July 2024 constituency codes to the regional codes in the results file. The lookup uses the public [PolicyEngine area list](https://github.com/PolicyEngine/policyengine.py/blob/118cd93569721082168debad485af5c44092e9a4/src/policyengine/data/uk_geography/constituencies_2024.csv), read on 15 December 2026. The CSV’s SHA-256 is `fbef1cee57e01747eac3ea3df4d01563d3b3911055f17ab0f20bf5dfcbd069ab`.

To reproduce the lookup, pair each CSV `code` with the GSS code for its `region` in the [disclosure layer’s region table](https://github.com/PolicyEngine/policyengine.py/blob/118cd93569721082168debad485af5c44092e9a4/docs/disclosure.md#uk-region-codes). Map “Eastern” to “East of England” and use country codes for Wales, Scotland and Northern Ireland. Keep the CSV order and write the pairs as one JSON object.

[Source attribution](https://github.com/PolicyEngine/policyengine.py/blob/118cd93569721082168debad485af5c44092e9a4/src/policyengine/data/uk_geography/SOURCES.md#constituencies_2024csv)

> Codes and names: ONS (Open Government Licence v3.0).
