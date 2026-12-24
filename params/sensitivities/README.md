# Sensitivity parameters

These files contain synthetic inputs for tests and examples. Both set `"illustrative": true`. Only the Python boolean `True` in `allow_illustrative=True` opts in to reading them. Strings and numbers cannot opt in.

The wheel omits these examples. Outside a source checkout, pass explicit paths to `load_rental_yields(path)` and `load_capitalisation_params(path)`. In a checkout, omitting the path selects the corresponding example and still requires the explicit opt-in.

## `rental_yields.synthetic.json`

Annual land rental value as a fraction of land capital value, one number per region, keyed by name (as in `analysis.REGION_ORDER`) or ONS code. The valuation-basis sensitivity multiplies the land a household owns directly by its region's yield. Land held through companies uses `company_yield`, one national number, because where a shareholder lives says nothing about where the company's land is. The regional values here step evenly through the region list, the company yield is a round number, and they are not estimates.

A real run would replace this file with regional yields built from official statistics, for example regional private rents (the ONS Price Index of Private Rents) set against regional house prices (the UK House Price Index), adjusted from whole-property values to land, or the Valuation Office Agency's rental evidence. That file should record each source's URL, retrieval date and the method used, and set `"illustrative": false`.

## `capitalisation.illustrative.json`

- `discount_rate_grid`: annual fractions, real and net of the growth expected in land values.
- `theta_grid`: shares, each in [0, 1], of the present value of the new tax's future payments that comes off land prices.
- `relief_share_grid`: shares, each in [0, 1], of the present value of the abolished taxes that raises land prices. 0 leaves this effect out, and results then show the land value tax alone. This is the same kind of share as theta. When the two are equal for all their land, an owner-occupier whose annual tax doesn't change keeps their land value, provided council tax is the only tax they stop paying. If they also stop paying stamp duty, their land falls by that share of its present value, because its relief is reported separately and not given to them.

Every value is a placeholder.

Relief on social housing, on other homes that aren't owner-occupied and from stamp duty belongs to owners the data can't identify, so no household's figures include it. Report `land_change.total`, which counts it, rather than the average change per household, which mostly shows what was left out. Relief on social housing needs a choice, `social_housing_in_base`, about whether the rise in its land value is taxed. The other rises are always taxed. Owner-occupiers with no recorded land still gain some from the relief and are taxed on it; `owners_without_land` counts them.

The mean annual change is zero by construction, or equals the tax on land outside the household figures. The share of households gaining more than a set amount (`share_gaining_b`, with `zero_band` as the amount) says more.

The discount rate is net of growth because a tax on land value grows with the value. Price changes depend heavily on it, so report a range. For example, a tax that raises 1% of today's land value cuts prices under full capitalisation, with no relief, by 20% at a rate of 5%, 29% at 3.5% and 67% at 1.5%.

It should also fit the yields. If rents are expected to grow at a steady rate, land is worth its annual rent divided by the real discount rate net of that growth, so the rental yield and the net discount rate should be about the same size. A real run that uses both files should explain any gap between them.

A real run would start from a stated real rate, such as index-linked government bond yields plus a risk premium, and subtract a stated estimate of real growth in land values. A gross rate, such as a nominal bond yield or the Green Book rate, can't be used unadjusted. It would report several values of theta and the relief share, since both are assumptions rather than something observed.

## Format

Both files are JSON objects with a boolean `illustrative` field. Yields and discount rates must lie in (0, 1]. Each theta and relief share must lie in [0, 1]. Results carry the `illustrative` flag when the caller passes it on. The capitalisation solver also refuses settings where the land-weighted mean theta × starting rate ÷ discount rate exceeds 0.9. At that limit the solved rate can be ten times the starting rate. The starting rate is the revenue replaced divided by the tax base after any relief and before the new tax lowers it (see `solve_capitalised_rate`).

For this limit, rank ties and both edges of the unchanged band, the rounding margin is `1e-12 + 1e-12 * abs(threshold)`. An absolute difference within the margin counts as a tie. Each rank group uses its smallest value as its threshold. Ties at either band edge count as unchanged.

When a swap calculates the changes, subtracting two large amounts can leave a small difference with rounding error on the scale of the tax. For each calculated change in a comparison, add `1e-12 * abs(tax)` to the margin (`PAYMENT_ROUNDOFF`). Rounding in the weighted totals grows as the capitalisation solver nears its limit, and this leaves room for it. This allowance affects only ranks and signs. It leaves the reported amounts, the contraction limit and direct comparisons without payment information unchanged.
