# Check of our US crude exports against the EIA

The EIA, the energy office of the US government, reports every week how much crude the US exported (series `WCREXUS2`,
thousand barrels a day). It does not come from ship signals, so it shows how good our loading estimates are. PortWatch
cannot do that, as it uses AIS too.

- **Where:** the Data Quality tab, `GET /api/data-quality/us-crude-exports`, and `backend/scripts/check_us_crude_exports.py`.
- **Ours:** the barrels of loading events at US ports, the same as on the page of a port.
- **Exports only:** a foreign ship may not carry cargo between US ports (Jones Act). So foreign tankers count and US ships do not.
- **Crude only:** ships known or judged by size to be crude tankers. Large tankers of unknown type are the upper figure.
- **A week** runs from Saturday to Friday. If we were not listening on one of its days, the week is unknown and not compared.

## What it cannot show

- We follow Houston, Corpus Christi, Port Arthur, LOOP, Long Beach and Valdez. Crude from other ports is missing, such
  as Texas City, Freeport and the Mississippi, and so is crude that goes to Canada by pipeline. So below 100% is normal.
- A crude tanker can load fuel oil, and a product tanker can load crude.
- A call without a usable draft has no barrels. The table counts these calls.
- It tests loadings at US ports. It does not prove the estimate for the whole world.

## Results

Three weeks to 18 December 2026, official 3,928 thousand barrels a day on average:

| Method | Ours of the official figure |
|---|---|
| Before | 6.8% |
| Only the ballast water corrected | 14.0% |
| Only late drafts read | 10.7% |
| Both | **21.7%** |

Measured with the real detector on the real tracks of 170 foreign crude tankers that were at Houston, Port Arthur or Corpus
Christi, read from the public API. The port stays were made again from the positions, so it is close to production but not the
same: for the week to 18 December the old method gave 274 there and 222 on the live site.

Of 15 loadings found by a late draft, 14 go from an empty to a laden draft. We saw 34 loadings in three weeks. The official
figure needs about 130 of that size, so most of what is missing is ships that we do not see loading, not barrels per ship.
Do not quote port barrels as a level for the US.
