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

## First result

Week to 18 December 2026, from the public API of the live site: ours 222, official 3,961 thousand barrels a day, so
**about 6%** (6 loadings). Loadings of large tankers of unknown type added nothing. One week is little, but the gap is far
too large for chance or missing ports. Until it is closed, port barrels are not a level to quote for the US.
