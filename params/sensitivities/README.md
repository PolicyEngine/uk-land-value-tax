# Sensitivity parameters

These files feed `src/uk_land_value_tax/sensitivities.py`. Every value here is synthetic or illustrative: the files exist so the code and its tests run, and no result should be read from them. Each file says so with `"illustrative": true`, and the loaders refuse such a file unless the caller passes `allow_illustrative=True`, which only tests and examples do.

## `rental_yields.synthetic.json`

Annual land rental value as a fraction of land capital value, one number per region code (the codes in `analysis.REGION_ORDER`). The valuation-basis sensitivity multiplies each household's land value by its region's yield to get the rental base. The values here step evenly through the region list and are not estimates.

A real run would replace this file with regional yields built from official statistics, for example regional private rents (the ONS Price Index of Private Rents) set against regional house prices (the UK House Price Index), adjusted from whole-property values to land, or the Valuation Office Agency's rental evidence. That file should record each source's URL, retrieval date and the method used, and set `"illustrative": false`.

## `capitalisation.illustrative.json`

`discount_rate` (an annual fraction) and `theta_grid` (shares of the tax's present value that fall into land prices, each in [0, 1]). The discount rate is a placeholder.

A real run would take the discount rate from a stated source, such as long-run yields on government bonds or the official appraisal discount rate in HM Treasury's Green Book, and would report several values of theta, since the share that capitalises is an assumption rather than something observed.

## Format

Both files are JSON objects with a boolean `illustrative` field. Yields must lie in (0, 1]; the discount rate in (0, 1]; each theta in [0, 1]. The capitalisation solver also refuses settings where theta × static rate ÷ discount rate exceeds 0.9 (see `solve_capitalised_rate`).
