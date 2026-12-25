# The port graph: ships inside, waiting and coming

What the graph of a port on the map shows, how it is worked out, and why. Code: `port_presence.py`,
`port_inbound.py`, `port_code_links.py` and `port_overview.py` in `backend/app/services`.

## Who is counted

A ship is in one group at a time, so the three lines can be added and no ship counts twice.

| Line | A ship counts when |
|---|---|
| **Inside** | it lies in the berth area of the port |
| **Waiting** | it lies in the anchorage of the port |
| **Coming** | it reports this port as its destination, it was heard in the last 48 hours, it is in no port or anchorage, and it does not lie still near this port already |

More about Coming:

- **No ETA is needed.** A known destination is enough.
- **An old ETA counts only while the ship moves** (over 3 knots). A ship that lies still with an old ETA
  probably kept the destination of its last voyage.
- **A ship still in another port is not coming yet.** It counts from its departure.
- **A ship that went silent within 30 km of the port, while lying still, is not coming.** It is there already.

Ships that lie still near a port but outside the areas we mapped are in **no** group. On 25 December 2026 these were
105 ships at Rotterdam, 67 at Singapore and 45 at Antwerp (within 30 km, any destination). Better areas are the fix.

## The number of a day

**The average number of ships over the UTC day.** A ship that was there for 6 hours counts as a quarter. The last
point is not a day but the ships **now**, the same ones as on the map: a part of a day cannot be compared with a full day.

"Normal" is the median of these averages over the last 30 full days, from 7 known days on.

| Rejected | Why |
|---|---|
| The count at midnight (until December 2026) | One moment misses ships that came and left, and jumps by chance in a small port |
| The number of different ships in the day | A ship can be coming, waiting and inside on one day, so it would count three times. Every gap in reception changes the result |
| The average of 7 days | It hides the day on which something changes, which is what the graph is for |

The average uses the whole day and does not depend on the hour. It also fits with the time in port: ships present =
arrivals per day × days that they stay.

## Inside and Waiting

Worked out once per finished day from `vessel_state_history`, and stored in `port_presence_daily`.

- **One ship counts once.** After a change of MMSI a ship has two records. The live count leaves out the old one. For past
  days that would lose the ship, as then only the old record saw it. So both records are joined into one ship.
- **Check against the count at midnight.** The history also gives the number of ships at midnight. When that differs from
  the number stored at the time (`port_daily_stats`) by more than 3 ships and more than 25%, the day is "No data". This
  happens where the areas of a port were changed later (3, 9 and 23 December 2026). The worker logs the differences.
- **Blind days** (`data_coverage_daily`) are not shown.

`port_daily_stats` keeps its meaning, the count at midnight. Alerts, forecasts and the Ports page use it, and the Ports page says so.

## Coming

Counted every 10 minutes. `port_inbound_daily` keeps the sum and the number of runs. A day with fewer than 108 of its 144
runs is "No data".

**The line starts again on the first full day after this change.** Earlier days had one count, by a rule that left out ships
without an ETA. Destinations of the past are not stored, so those days cannot be rebuilt, and mixing the two would look like
a jump in the market. The line appears after 7 days. Until then the graph shows the number of now.

## Destination codes

A ship reports a destination, which is matched to a code (UN/LOCODE). A code belongs to our nearest port within 15 km.
The links are made at every start of the worker. Until December 2026 they were made only once, so every port added
later (Amsterdam, Istanbul, Hong Kong and others) showed a false 0.

Exceptions, checked by name: Sohar (`OMSOH`), Cayo Arcas (`MXCAT`), and Zhoushan (`CNZOS`), which lies in the area that we
mapped for Ningbo-Zhoushan.

**"No data" for Coming:** Ajman, Bonny, Chiba, Escravos, Forcados, Luanda, Maracaibo, Murmansk, Sidi Kerir, Skikda.
Our list of codes has none for them. Ships do report such codes (`NGBON`, `JPCHB`, `RUMMK` ...), so adding them to the list,
checked against the official one, is the fix. The data check `ports_without_destination_code` finds any other port without a code.

## Cost

One finished day took 0.05 s on 400,000 made-up history rows (80 ports, 8,000 ships). After a deploy up to 30 days are filled,
one at a time with a pause of 5 s, and not while the server is busy. Opening a port reads about 60 stored rows, and no positions.

## Not proven

The averages were not compared with production: there was no access to its database. Look at the log lines
"Ships per port on ..." after the deploy.
