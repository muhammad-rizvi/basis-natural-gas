# Excel model: what is a year of storage worth?

[`models_excel/storage_valuation.xlsx`](../models_excel/storage_valuation.xlsx) values renting a gas storage site for one year: buy in summer, store, sell in winter. Download it and open it in Excel. It needs no Python and no key.

| Sheet | Contents |
|---|---|
| Inputs | Every number the model uses, in shaded named cells, with its source or the word "Assumption" |
| Schedule | Gas in and out each month within the site's limits, cash flows, NPV and checks |
| Results | NPV, where it comes from, the break-even price gap, and a table of NPV by price gap and site size |
| History | The same site at the real prices of every complete storage year since 2010 |
| Workings | The monthly schedule repeated for each site size, used by the table |

NPV (net present value) is all the cash of the year, valued on its first day. The formulas hold no typed-in numbers, and the table is made of ordinary formulas, so everything updates when an input changes.

## Results

For a 10 Bcf site with the starting inputs:

- **NPV is -$8.0 million.** Henry Hub averaged $3.35 per MMBtu in summer and $3.35 in winter over 16 storage years, so on average there was no price gap to earn. Most of the loss is $6.4 million of rent.
- **Winter must be $0.83 above summer to break even,** or $0.17 if the rent is already paid.
- **4 of the 16 years made money.** The best was 2024-25 at $6.1 million and the worst 2022-23 at -$45.4 million, when gas bought at $7.44 sold for $3.79.
- **In the table, NPV runs from -$11.3 million to $21.3 million.** Sites above 10.6 Bcf lose value because they cannot be emptied in one winter at the same speed.

## How it works

- **Schedule:** inject as fast as allowed from April, then withdraw as fast as allowed from November. It never buys gas that could not be sold by March.
- **Cash** is counted at the end of each month. The discount rate covers the cost of money tied up in gas, so interest is not charged twice.
- **Checks** on the Schedule sheet confirm each month that gas stays within capacity and both speed limits. NPV is also worked out a second way.
- **Tests** compare the workbook with a separate day-by-day calculation in Python, for eight sets of inputs.

## Limits of the model

- **Prices are averages of past spot prices, not futures.** A trader would lock in the winter price with futures before buying. The History sheet shows how spot prices turned out, not what a hedged trader earned.
- **The site is made up.** Its size, speeds, fee and discount rate are assumptions. The fee is the median in a [2004 FERC report](https://www.ferc.gov/sites/default/files/2020-05/20041020081349-final-gs-report.pdf), so it is old, and it is applied to every past year.
- **Only the seasonal price gap is valued.** Real storage also earns money by reacting to price moves during the year.
- **One summer price and one winter price.** Real sites also slow down as they empty, which the fixed speed limits ignore.

`python models_excel/build_storage_model.py` rebuilds the workbook from `data/silver/`, which also replaces any inputs you changed. Add `--check` to only compare its prices with your download.
