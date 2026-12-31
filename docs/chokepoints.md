# Chokepoints

How many tankers pass the narrow sea lanes that matter for oil, and whether that is normal.

## What counts

A tanker counts when we heard it on one side of a line and then on the other side (`passage_tracker.py`). The line
runs over the water from coast to coast. Entering the area, anchoring there or turning back does not count. There is
no waiting time between two passages: a ship can only pass again after it went back.

- The lines and the names of the two sides are in `chokepoints` (migration `add_chokepoint_passages`).
- Hormuz, the Bosporus and Gibraltar are the only way into a sea. There a ship also counts when it was silent on
  the way and is heard again on the other side (`passage_lines.py`). After more than 72 hours of silence the
  passage is stored, but it is in no daily number, because the day is not known.
- Faster than 30 knots is refused.

Until December 2026 every ship that entered an area counted, and again after 12 hours. That was up to 5 times too
much. The past 180 days are counted again from the stored positions. Those reach back to 25 March 2026, with a hole from
the middle of May to the end of August, when nothing was stored. The old rows are still in `chokepoint_transits`, but no
page shows them.

## Checked against IMF PortWatch

Tankers per day, as stored on the live site on 27 December 2026:

| Place | Old way, 13-19 Dec | Now, 13-19 Dec | PortWatch | Now, 24-30 Nov | PortWatch |
|---|---|---|---|---|---|
| Malacca | 187 | 75.1 | 73.7 | 62.7 | 73.0 |
| Dover | – | 60.0 | 51.3 | 63.1 | 55.7 |
| Gibraltar | – | 43.7 | 38.3 | 43.7 | 40.3 |
| Great Belt | – | 16.9 | not counted there | 19.9 | not counted there |
| Cape of Good Hope | 21 | 14.7 | 14.1 | 15.6 | 15.4 |
| Panama Canal | 56 | 13.4 | 12.0 | 12.0 | 11.7 |
| Oresund | – | 11.7 | 10.6 | 9.4 | 7.3 |
| Bosporus | 28 | 9.7 | 15.7 | 1.1 | 11.4 |
| Hormuz | 8 | 3.0 | 0.6 | 1.6 | 0.4 |

### Why our count is higher

PortWatch waits 48 hours before it counts the same ship again. We count every real passage, also of a ship that comes
back sooner. Passages of 13-19 December, and how far they are from PortWatch:

| Place | PortWatch | Ours | Ours with the 48-hour rule |
|---|---|---|---|
| Dover | 359 | 419 (+17%) | 408 (+14%) |
| Gibraltar | 268 | 304 (+13%) | 280 (+4%) |
| Malacca | 516 | 505 (-2%) | 489 (-5%) |
| Oresund | 74 | 82 (+11%) | 78 (+5%) |
| Panama Canal | 84 | 93 (+11%) | 93 (+11%) |
| Cape of Good Hope | 99 | 102 (+3%) | 102 (+3%) |

So the rule explains most of Gibraltar. **For the rest at Dover and for Panama the cause is not proven.** Checked and
not the cause:

- One ship under two records: no IMO number appears twice at Dover, Gibraltar or Malacca.
- Ships lost in silence: 71 of the Dover passages have more than 3 hours of it, at a speed of 5 to 14 knots.
- A group of ships that PortWatch may leave out. Without gas carriers, chemical tankers or ships of unknown
  deadweight the three places do not fit together. Without ships under 100 m Oresund falls to -15%, and Panama had none.

We keep our rule: a return within 48 hours is a real passage. These counts come from the public replay, so they can
differ by a few ships from the stored ones. The 48-hour rule is in the description of the PortWatch service
[Daily_Chokepoints_Data](https://services9.arcgis.com/weJ1QsnbMYJlCHdG/ArcGIS/rest/services/Daily_Chokepoints_Data/FeatureServer/info/metadata).
Its FAQ and method paper were not read, so a minimum size there is still possible.

Before the release the count was tested on positions from a small box around each line only. That gave less (Dover 49,
Malacca 68, Gibraltar 41), because a ship that went silent at the line and was heard again outside the box was lost.
A test on a part of the positions must say so.

Our count is a minimum. We lose many ships in the Bosporus. In the test, one direction was heard better in Malacca
(190 to East Asia, 288 back) and Gibraltar (172 in, 112 out), so the two directions there are not proven. In Hormuz
ships switch off for hours; the 16 passages that the test found were followed one by one.

## Replay a count

On the analytics page a place with our own count has "Replay on the map". It shows one day, or the last 24 hours,
with only the counting line and the counted ships. A counter goes up at the time of each stored passage, so it ends
on the same numbers as the chart (`chokepoint_replay.py`). After a silence at the line that time is an estimate, and
the screen says so.

A ship that was silent at the line would not be on the map just then, and at Hormuz that is nearly every ship. It is
drawn fainter on the likely sea route, and reaches the line at the time it was counted. That route is dashed only for
the ship that passes then. Without a route it
waits where it was last heard. These places are only drawn, never stored.

The satellite count of PortWatch has no ships or times, so it cannot be replayed.

## On a ship's journey

"Analyze journey" shows the counted passages of the ship. For each silence between two places at least 50 km apart
it also takes the likely sea route, the same one the map draws, and lists the lines that route goes through, marked
as estimates (`journey_passages.py`). These are in no count. A route that the ship could not have sailed in time, or
that starts or ends at a line, gives nothing.

"Another way also fits" means that a route that misses the strait could be sailed in the silent time at 16 knots, such
as around Africa, which misses Suez and also Gibraltar. Other routes are only searched around Suez, Bab el-Mandeb,
Panama, Malacca, Sunda and the Cape. Under the doubtful passages an "or" line names the straits that the other way
goes through instead, such as the Cape. Straits on both ways are not repeated.

### Checked against port visits

Global Fishing Watch port visits of 132 tankers, April to December 2026: 2,472 voyages from one port to the next,
each treated as one silence. Canal calls were hidden from the estimate and then compared with it.

| | Voyages with the canal call | Shown | Shown without a canal call |
|---|---|---|---|
| Suez | 91 | 82 (90%) | 4 "Probably", 19 "Possibly" |
| Panama | 20 | 18 (90%) | 0 "Probably", 4 "Possibly" |

The 4 "Probably" at Suez had no other way that fits, so the call was probably missed there. Hormuz was shown on all
32 voyages from one side to the other, and never otherwise. **Not proven:** Dover, Gibraltar, Malacca and the other
open straits, and silences in the middle of a voyage.

## Two sources, never added

- **Our own count**: now, with a direction. Only where receivers hear ships.
- **IMF PortWatch**: a satellite count, about 6 days late, without a direction.

We subscribe to the whole world already, so more AIS boxes do not help where no receiver stands: Suez, Bab el-Mandeb,
Korea, Taiwan, Bohai, Luzon, Yucatan, Sunda, Lombok, Makassar, Mindoro and Tsugaru. There the screen says
"We hear no ships here". A day counts as heard when at least 5 tankers, and at least a quarter of the usual number,
were near the line (`chokepoint_hearing_daily`).

`judge_own_count()` decides if our count is shown at all:

- Fewer than 5 of the last 7 days heard, but ships did pass: "at least". That is Hormuz, where so few tankers sail
  that a day looks like one we could not hear. The number is the ships of 7 days divided by 7.
- Less than a quarter of PortWatch: no own count, as it would say more about our receivers than about the ships.
  That is Taiwan (3 a day against 43), and a single day with ships near Suez.

## The recount of the past

`passage_history.py` counts the last 180 days once, in steps of 10 days, the newest first. Each step is stored in one
transaction together with its mark in `data_repairs`, so after a restart it goes on with the next step. A day that the
recount has not reached, or on which we heard no ships, has no number: charts leave it empty, averages skip it, and
the strait alerts measure nothing until the days they compare are counted.

Measured on PostgreSQL 16 with 4.56 million positions (28 days at the 163,000 a day of production): 19 to 26 seconds
per step, about 35 MB more memory in the worker, 69 MB in the largest database process. Not measured: TimescaleDB,
where days older than 3 days are compressed.

## Normal

`compare_with_normal()` in `chokepoint_traffic.py`: the average of the last 7 days against the median of the days
before (365 for PortWatch, 28 for our own count, from 22 December 2026 on, when we listened worldwide).
Half of normal is "far fewer", 70 % is "fewer", 150 % is "more", if the difference is larger than chance.
Far fewer than in the same week of last year always wins: Hormuz has been closed so long that 2 a day is its median.

On PortWatch data from 2020 to 2026, "far fewer" starts on 27 March 2021 at Suez (Ever Given), 15 January 2024 at Bab
el-Mandeb and 4 March 2026 at Hormuz, and never at Malacca, Gibraltar, Dover, Taiwan or Korea.

## Left out

- Few tankers at PortWatch: Ombai, Balabac, Mona, Windward, Torres, Magellan, Kerch, Bering.
- No source: Dardanelles (the same ships as the Bosporus, mostly), Little Belt (no tanker heard passing), Mozambique
  Channel, Cape Horn.
