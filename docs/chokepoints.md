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
the middle of May to the end of August, when nothing was stored. The old rows are still in `chokepoint_transits`, only for the price model, which learned from
them.

## Checked against IMF PortWatch

Tankers per day, 13 to 19 December 2026, from our stored positions:

| Place | Before | Now | PortWatch |
|---|---|---|---|
| Malacca | 187 | 68 | 74 |
| Dover | – | 49 | 51 |
| Gibraltar | – | 41 | 38 |
| Great Belt | – | 17 | not counted there |
| Cape of Good Hope | 21 | 15 | 14 |
| Panama Canal | 56 | 13 | 12 |
| Oresund | – | 11 | 11 |
| Bosporus | 28 | 11 | 16 |
| Hormuz | 8 | 2.3 | 0.6 |

A second week, 24 to 30 November, ours and PortWatch: Malacca 52 / 73, Dover 49 / 56, Gibraltar 41 / 40, Cape 16 / 15,
Panama 12 / 12, Oresund 9 / 7, Hormuz 0.9 / 0.4, Bosporus 0.9 / 11. We hardly heard the Bosporus then.

Our count is a minimum. We lose many ships in the Bosporus. In Malacca (190 to East Asia, 288 back) and Gibraltar
(172 in, 112 out) one direction is heard better, so the two directions there are not proven. In Hormuz ships switch
off for hours; all 16 passages of that week were followed one by one.

## Two sources, never added

- **Our own count**: now, with a direction. Only where receivers hear ships.
- **IMF PortWatch**: a satellite count, about 6 days late, without a direction.

We subscribe to the whole world already, so more AIS boxes do not help where no receiver stands: Suez, Bab el-Mandeb,
Korea, Taiwan, Bohai, Luzon, Yucatan, Sunda, Lombok, Makassar, Mindoro and Tsugaru. There the screen says
"We hear no ships here". A day counts as heard when at least 5 tankers, and at least a quarter of the usual number,
were near the line (`chokepoint_hearing_daily`).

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
