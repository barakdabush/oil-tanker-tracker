# The port graph: ships inside, waiting and coming

What the graph of a port on the map shows, how it is worked out, and why. Code: `port_presence.py`,
`port_inbound.py`, `port_code_links.py` and `port_overview.py` in `backend/app/services`.

## Who is counted

A ship is in one group at a time, so the three lines can be added and no ship counts twice.

| Line | A ship counts when |
|---|---|
| **Inside** | it lies in the berth area of the port |
| **Waiting** | it lies almost still in an anchorage. It waits for the port that it reports as its destination when that is within 100 km, and otherwise for the port of that anchorage |
| **Coming** | it reports this port as its destination, it was heard in the last 48 hours, it is in no port or anchorage, and it does not lie still near this port already |

More about Waiting:

- **The place decides whether a ship waits, its destination only for which port.** On 27 December 2026, 592 ships waited. 377 named the port
  of their anchorage, 17 another of our ports within 60 km (such as Singapore, from the anchorage of Pengerang), 18 one further away (one off Sohar
  named Singapore, 5,400 km away: its next voyage) and 180 none that we know.
- **A ship in a berth area is in that port**, whatever it reports.
- A replay of past days uses the areas only, as past destinations are not stored. That concerns about 20 to 25 ships at all ports together.

## Since when a ship lies there

One rule (`port_clock.py`) for the ships now and for the waits of past days: **the clock keeps running while the ship lies in the same
place.** It starts again when the ship

- comes back more than 1 km from where it lay, or sailed for 3 hours or longer,
- was silent for more than 48 hours, as it can have left and come back,
- goes to its berth: that time has its own clock.

A wrong speed for a moment, a short silence, or another destination does not restart it. The history of states itself is not changed.

Before, every change of state restarted the clock. Checked on 27 December 2026 on 61 ships that waited at Houston, Fujairah, Rotterdam and Shinas: the
time shown was over 3 hours from the time that they really lay within 1 km for 32 ships, and with this rule for 6. Most of those 6 moved
to another spot of the anchorage while they waited. The time of finished visits (`port_calls`, `port_berthings`) does not use this rule yet.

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

Worked out once per finished day and stored in `port_presence_daily`, with its source:

1. **`history`**: every change of state of the ships (`vessel_state_history`), so each stay counts for its exact part of the
   day. The history also gives the ships at midnight. That must agree with the number stored at the time
   (`port_daily_stats`): at most 2 ships or 15% apart, whichever is more.
2. **`replay`**: where it does not agree, and before 18 December 2026 when the port areas last changed, the stored
   positions are replayed with the areas of today, at eight moments of the day (1:30, 4:30 ... 22:30 UTC). A replay is used only
   when it is at most 15% from the history, at the ports where the history is sure.
   The big ports got their mapped areas in the evening of 3 December 2026; others followed on 9 and 18 December.
3. **`unknown`**: neither can be trusted. The graph shows "No data". A count at midnight is never mixed in.

**River barges are left out** of the averages, as in the live count (`inland-barges.md`). `port_daily_stats` includes them
(on 26 December 2026 Rotterdam had 66 ships at berth without them, and about 200 with them), so the history is checked at midnight with barges, and averaged without.

**A day on which we could not hear the port is unknown, not low.** On 19 December 2026 the ships at many ports went silent
and the count at midnight was 0. A ship that went silent in a port is therefore followed until it is heard again, for at most
48 hours. A port and day are unknown when such ships are over 20% of all, or outnumber the ships heard at midnight. At the ports we
hear well this share was 16% or less on 25 December, and 25% or more at nine others, such as Corpus Christi, Milford Haven and Mumbai.
Those can stay without a line. Limits: a day can still be up to 20% low, and a silence of more than 48 hours is no longer seen.

**The graph starts at 4 December 2026.** Days before it show "No data". Until the evening of 3 December everything within 25 km
of a big port counted as waiting, and eight ports that were added that evening (such as Istanbul, Balboa and Shinas) had 0
ships. A replay cannot repair those days, as there is no sure history to judge it by. 4 December is the first full day in the
new areas: they were live by 19:53 UTC the evening before, and a replay with the areas of today differs by 4%.

**One ship counts once.** After a change of MMSI a ship has two records. The live count leaves out the old one. For past
days that would lose the ship, as then only the old record saw it. So both records are joined into one ship.

**A port with 0 ships is only empty when we can hear it.** It is unknown when no ship at all was heard within 50 km in 48 hours
(`port_reception.py`). River barges count too, as this is about our reception. The map, the graph, the charts of past days and the alert on
waiting ships use this rule for the ships now. Finished days are checked against the stored positions. On 26 December 2026, 36 of 74
ports showed 0, and 27 of them would become unknown, such as Ras Tanura, Basra and Ningbo-Zhoushan. That count used only the
ships that the site shows, so with barges it can be a little lower. Limits: a port that really had no ship near it for two days shows
"No data" too, a port with a single ship passing by keeps its 0, and 50 km and 48 hours are our choice, not tuned.

Blind days (`data_coverage_daily`) are not shown.

`port_daily_stats` keeps its meaning: the count at midnight, river barges included. Only the check above and the forecast use it.

## The charts of past days on the Ports page

They use the same stored averages as the port graph (`port_days.py`), so they also start at 4 December 2026, have a gap where a day is
unknown, and end with the ships now. The time that ships had waited by the end of a day comes from the same history.

**Worldwide chart.** Only ports that were known on 80% of the days count, and a day is a gap when the ports that are known hold less than 95%
of the usual ships. Before, the total fell from 726 to 209 ships on 19 December and rose to 784 a day later, because we did not hear many
ports. On the same basis every day it is nearly flat, at about 300 to 350 ships.

**Never compare a live count with it.** The live count leaves barges out, so a port on a river would look quiet. What is usual at a port
(`port_usual.py`: average, berths in use on a busy day, median of the last 7 days) comes from `port_presence_daily`. The map, the list on
the Ports page and the alert on waiting ships use it. With fewer than 7 known days the average and the berths are unknown.

**The graph needs no mark for the new method.** Inside and Waiting are worked out again for all days that are shown, so old and new numbers
never meet in one line. Coming starts again. Each stored day holds the rule for barges
that it was made with. When `SHOWN_SHIPS_RULE` is raised, the worker does the days of the older rule again.

## Coming

Counted every 10 minutes. `port_inbound_daily` keeps the sum and the number of runs. A day with fewer than 108 of its 144
runs is "No data".

**0 ships coming to a port that we do not hear is "No data" too**, by the same rule as for Inside and Waiting. On 27 December 2026, 12 ports
showed such a 0, among them Ras Tanura and Kharg Island. A number above 0 stays, as we did hear those ships, but it can be too low. A run in
which a port is unknown is left out, so a day that was partly unknown has too few runs, or an average of the other runs only.

**The line starts again on the first full day after this change.** Earlier days had one count, by a rule that left out ships
without an ETA and included river barges. Destinations of the past are not stored, so those days cannot be rebuilt, and mixing the two would look like
a jump in the market. The line appears after 7 days. Until then the graph shows the number of now.

## Time in port and wait time

From the port visits and berths that are stored per ship. River barges are left out when the data is read, so this holds for every
past day, on the port graph, the Ports page and in the alert on waiting times.

The alert on waiting times compares the typical wait of the last 7 days with the typical wait of the 30 days before them. The typical
wait is that of the middle ship, leaving out stays of a week or more when there are shorter ones (`typical_wait`). Both periods need
5 finished waits. Until December 2026 it compared plain averages of two weeks, so one ship that sat for weeks could raise an alert.

The two port figures that the price forecast uses (`port_wait_index_hours`, `port_congestion_pct`) still include barges, as the model was
trained on such values. They change together with the model.

## Destination codes

A ship reports a destination, which is matched to a code (UN/LOCODE). A code belongs to our nearest port within 15 km.
The links are made at every start of the worker. Until December 2026 they were made only once, so every port added
later (Amsterdam, Istanbul, Hong Kong and others) showed a false 0.

In a route with an arrow, such as `NLRTM>NGESC`, the last part is the destination. When we do not know it, the destination is
unknown. Before, the ship counted for the port that it came from (55 of 6,208 ships on 25 December 2026).

Exceptions, checked by name: Sohar (`OMSOH`), Cayo Arcas (`MXCAT`), and Zhoushan (`CNZOS`), which lies in the area that we
mapped for Ningbo-Zhoushan.

**"No data" for Coming:** Ajman, Bonny, Chiba, Escravos, Forcados, Luanda, Maracaibo, Murmansk, Sidi Kerir, Skikda.
Our list of codes has none for them, although ships do report some (`NGBON`, `JPCHB`, `RUMMK` ...). To add a code that was
checked against the official list, put it in `backend/app/data/unlocode_additions.json` (same fields as the main list), and take the
port out of `PORTS_WITHOUT_A_CODE`. The rest follows at the next start. The data check `ports_without_destination_code`
finds any other port without a code.

## Cost

Measured on made-up ships in the real port areas (6,000 ships, 166,000 positions a day), on a plain PostgreSQL: the history of a
day takes 0.15 s, a replayed day 1.8 s and about 10 MB of memory. Production keeps older positions compressed, so there it takes longer; a
query stops after 60 s. After a deploy up to 30 days are filled, one at a time with a pause of 5 s, and not while the server is
busy. Opening a port reads about 60 stored rows, and no positions.

In the same test the replay was 0.8% from the exact average, and agreed at all 74 ports.

## Checked on production

On 26 December 2026, the first run: for 4 to 18 December the replay was within 4% of the history at the sure ports. For 26 November to
25 December 638 port-days came from the history, 7 were replayed and 307 were unknown. 18 of 47 ports had no normal yet, most because
they were followed for less than 9 days. The log shows this again after each deploy: search "Ships per port" in `/api/system/logs`. There is
one line per day, with the differences and the share of silent ships per port, and one "summary" line.
