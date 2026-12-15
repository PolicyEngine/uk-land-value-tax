# Sensitivity parameters

These files contain synthetic inputs for tests and examples. Both set `"illustrative": true`. Only the Python boolean `True` in `allow_illustrative=True` opts in to reading them. Strings and numbers cannot opt in.

The wheel omits these examples. Outside a source checkout, pass explicit paths to `load_rental_yields(path)` and `load_capitalisation_params(path)`. In a checkout, omitting the path selects the corresponding example and still requires the explicit opt-in.

## `rental_yields.synthetic.json`

Annual land rental value as a fraction of land capital value, one number per region code (the codes in `analysis.REGION_ORDER`). The valuation-basis sensitivity multiplies each household's land value by its region's yield to get the rental base. The values here step evenly through the region list and are not estimates.

A real run would replace this file with regional yields built from official statistics, for example regional private rents (the ONS Price Index of Private Rents) set against regional house prices (the UK House Price Index), adjusted from whole-property values to land, or the Valuation Office Agency's rental evidence. That file should record each source's URL, retrieval date and the method used, and set `"illustrative": false`.

## `capitalisation.illustrative.json`

`discount_rate` (an annual fraction) and `theta_grid` (shares of the tax's present value that fall into land prices, each in [0, 1]). The discount rate is a placeholder.

A real run would take the discount rate from a stated source, such as long-run yields on government bonds or the official appraisal discount rate in HM Treasury's Green Book, and would report several values of theta, since the share that capitalises is an assumption rather than something observed.

## Format

Both files are JSON objects with a boolean `illustrative` field. Yields and the discount rate must lie in (0, 1]. Each theta must lie in [0, 1]. The capitalisation solver also refuses settings where the land-weighted mean theta × static rate ÷ discount rate exceeds 0.9 (see `solve_capitalised_rate`).

For this limit, rank ties and both edges of the unchanged band, the rounding margin is `1e-12 + 1e-12 * abs(threshold)`. An absolute difference within the margin counts as a tie. Each rank group uses its smallest value as its threshold. Ties at either band edge count as unchanged.

When a swap calculates the changes, subtracting two large amounts can leave a small difference with rounding error on the scale of the tax. For each calculated change in a comparison, add `abs(tax) * float64_epsilon * (4 + 2 * ceil(log2(n)))` to the margin. With `n` households, this estimates rounding in the two weighted sums (a product and the levels of pairwise addition in each), the rate division and the household payment. This allowance affects only ranks and signs. It leaves the reported amounts, the contraction limit and direct comparisons without payment information unchanged.
