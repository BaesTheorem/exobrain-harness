# cartco: used-car cost of ownership

`shopping/bin/car-tco` calculates the cost of a used car for each year and each mile that the owner keeps it. It divides the purchase price, with tax and title, by the expected remaining life of the car. Then it adds the running costs for each year. A Monte Carlo simulation calculates the expected life and the cost of large repairs. Market values come from a local price curve that the tool fits to Facebook Marketplace listings near home.

The tool was made in December 2026 to compare used sedans and hatchbacks (gas, hybrid, plug-in hybrid and EV) for a driver who goes approximately 5,000 miles a year in Kansas City.

## Commands

```
car-tco pull                 # Marketplace listings for every candidate model -> data/listings-<date>.jsonl
car-tco pull --radius 400 --tag wide --queries "chevrolet bolt,kia niro ev"
                             # a second pull on the same day; all files of the newest date are merged on load
car-tco fit                  # local price curve for each model, with held-out error
car-tco calibrate            # fit the age limit in the owner file to the passenger-car survival curve
car-tco rank                 # cost for each year and each mile for every configuration in candidates.json
car-tco rank --keys soul_ps,volt_gen2 --json > rank.json
car-tco score prius 2017 98000 14500   # the same calculation for one real listing
car-tco sensitivity --json > sensitivity.json   # the winners in 13 scenarios (miles, age limit, prices, money, charging)
car-tco validate             # NHTSA complaints against the reliability multipliers, local prices against CarEdge
car-tco report rank.json --sensitivity sensitivity.json --out DIR --date "December 2026"
                             # DIR/cost-chart.html (charts, data inlined) and DIR/tables.md (tables for a note)
```

`python3 -c "from cartco import nhtsa; nhtsa.pull()"` (run from `shopping/`) collects the NHTSA complaint counts and the GoodCarBadCar sales figures for the complaint rates.

Add `#ranking`, `#price`, `#parts` or `#table` to the URL of `cost-chart.html` to show one section only, for a screenshot.

## Files

| File | Contents | In git |
| --- | --- | --- |
| `candidates.json` | One record for each model generation: efficiency, lifetime miles, cold penalty, maintenance, large-repair risks, and the source for each value | yes |
| `owner.example.json` | The owner inputs with sourced defaults: miles, prices, Missouri taxes and fees, insurance, rentals, the fitted age limit | yes |
| `owner.local.json` | The same fields with the owner's own values; the tool uses it in place of the example when it exists | no |
| `chart.html` | The template for the report page (plain SVG charts, light and dark mode, a table view) | yes |
| `data/` | Listing pulls, price fits, NHTSA counts and the CarEdge cache | no |

The `data/` folder is gitignored because the listings are posts by other people. The pull drops seller names and ids, but the folder stays private. To make it again, run `car-tco pull`, then `car-tco fit`.

## How the model works

1. The price curve for each model is `log(price) = b0 + b1 * age + b2 * miles`. A robust loss decreases the effect of the down-payment posts and rebuilt-title cars on Marketplace. Cross-posted duplicates, listings outside the production years of the model, and placeholder prices do not go into the fit. The fit records its median error on listings that it did not see (5-fold).
2. Each simulated life goes one year at a time. The life stops at the first of these conditions: the odometer passes a lifetime mileage for the model, the age passes an age limit, a crash or a theft causes a total loss, or a large repair costs more than the market value of the car (minimum $2,500).
3. Each year adds energy, maintenance, large repairs, insurance, Missouri personal property tax, registration and EV or PHEV fees, and rentals for road trips that the car cannot do. The market value each year comes from the price curve, so the insurance and the decision to scrap the car follow the local market.
4. The output is the acquisition cost divided by the expected years (the capital for each year), the running cost for each year, the total for each year, and the total for each mile, with the 10th and 90th percentiles.
5. `calibrate` fits the age limit: a reference car bought new must survive like the NHTSA passenger-car curve, moved to a median of 17 years (Greene and Leard 2024) and corrected for low annual mileage (Nature Energy 2025).
6. In `sensitivity`, fewer miles shrink the road trips in proportion. More miles are local miles and the road trips stay the same, because extra road trips with fast chargers are a different question from a longer commute.

## Limits

- The age limit has the largest effect at low annual miles. Its default comes from `car-tco calibrate`. Run `car-tco sensitivity` to see where the winner changes.
- Marketplace asking prices are not sale prices. Dealer listings and private listings are in the same pool.
- The complaint rates divide by calendar-year sales of the full nameplate, so a hybrid variant shares its rate with the gas version.
- The reliability multipliers are a judgment: they agree in direction with the NHTSA complaint rates (`car-tco validate`) but have a much smaller spread. Test a doubtful value with a worst case before you trust a close result.
