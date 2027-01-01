# Port barrel volumes: how we estimate oil loaded and discharged

Context for the next developer. Covers PR #205 (Dec 2026).

## Goal

Show, per port and per day, how many barrels tankers **loaded** and **discharged**, and
check our numbers against an independent source. This is the first step towards a public,
scored "barrel nowcast" (for example, Gulf exports per day vs official figures).

## The method in one paragraph

We never see inside a tanker. A loaded hull sits deeper, and every ship reports its depth
(the **draft**) over AIS. When a tanker leaves a port, we compare its draft before
arrival with its draft after departure: deeper means it loaded, shallower means it
discharged. The extra depth × hull size gives the weight of seawater pushed aside, which
equals the cargo's weight. Oil is lighter than seawater, so that weight fills more barrels.

## What exists now

| Piece | Where | What it does |
|---|---|---|
| Cargo physics | `backend/app/utils/cargo.py` | `estimate_cargo_volume` (draft change → barrels, density-corrected), `estimate_cargo_on_board` (fill fraction between a hull's empty and full drafts, with a ± range and a basis label) |
| Port calls | `backend/app/utils/port_calls.py`, `backend/app/services/cargo_detector.py` | Builds completed port calls from `vessel_state_history`, reads drafts in and out from `vessel_positions`, writes `port_calls` and `cargo_events` |
| External benchmark | `backend/app/services/portwatch_port_fetcher.py` | IMF PortWatch daily tanker calls and import / export tonnes per port → `portwatch_port_daily` |
| API | `GET /api/ports/{id}/volumes` in `backend/app/api/ports.py`, logic in `backend/app/utils/port_volumes.py` | Daily series: our loaded / discharged barrels, port calls seen, coverage status, PortWatch values, and an ours-vs-PortWatch comparison |
| UI | `frontend/src/components/PortVolumeChart.tsx` (Ports page → click a port) | Bars above and below zero for ours, lines for PortWatch, blind days shaded, comparison panel, table view |

## Key decisions and why

- **Density correction.** The old formula treated displaced seawater as oil and undercounted
  by 19–28%. Crude is assumed for hulls of 230 m and longer (0.86 t/m³), products for
  shorter ones (0.80). Migration `recalculate_cargo_event_barrels` fixed old rows.
- **Port calls come from the state classifier, not from distance.** The old detector
  watched a 5 km circle around one port point, in memory. Large ports stretch tens of km,
  so it caught under 10% of calls at Rotterdam, Singapore and Antwerp. `VesselStateClassifier`
  already places ships in berth / anchorage polygons and logs intervals in
  `vessel_state_history`; a call is a run of in-port intervals at one port with at least one
  berthed interval (breaks under 3 h are merged).
- **Draft out is read up to 12 h after departure**, and a call is judged 6 h after it ends. Without a change by then it is
  looked at again for 5 days (`late_call_drafts.py`), as many crews report the new draft days later. Such a late change must
  be at least 1 m and a quarter of a full cargo, and come before the ship's next berth or ship-to-ship meeting.
- **Ballast water is not left out of the cargo.** An empty tanker carries sea water, and pumps it out while it loads. So from
  empty to laden, the cargo is what a laden ship at the new draft carries (`estimate_cargo_moved`), about twice what the
  change of the draft shows. For a part cargo and for gas carriers the change of the draft is still used.
  **Not done yet:** barrels of ship-to-ship transfers still use the change of the draft only, so they read low.
- **All stored calls and events were corrected** once (`data_repairs`: `late_call_drafts`), so the charts have no jump. The
  barrels of the last 5 days can still rise.
- **Many berths are not heard.** A ship that falls silent at its berth and is heard there again within 4 days is still in
  the same call, and in the same berthing, if it was not heard more than 2 km away in between. While such a silence lasts,
  the call is not judged. Before, the silence made two calls and the loading was lost. When only the last minutes of a stay
  are heard, the draft in is read before them, so that it is not the draft the ship leaves with. Stored calls were
  corrected once (`data_repairs`: `silent_stay_calls`), the rows before are in `data_repair_undo`.
  **Limits:** a draft read before a long silence can be from before an unheard change elsewhere, or one the crew corrects
  on arrival; the change then counts at this port. Cargo of the older detector without drafts is left as it is. Second
  berthings already stored stay; wait averages leave them out, as their arrival is unknown.
  A call is held from where the ship fell silent, not from where it entered the port.
- **Guards.** Data checks: calls of one ship that overlap (at any port), cargo without a port call, cargo without both
  drafts or with drafts the wrong way, cargo larger than the hull holds as the lightest oil, and stored days that differ
  from a fresh count (`docs/data-checks.md`).
- **Cargo is judged from drafts only.** A test of judging it without the draft (time at the berth, and what the berth
  usually does) on 159 foreign crude tankers at Houston, Corpus Christi and Port Arthur, 28 Nov to 26 Dec 2026: the clues
  called 7 stays a loading, and the drafts proved 2 of them had no change. 101 of 115 stays had drafts that prove the
  outcome, so the clues would add 1 loading. No estimate from clues is shown.
- **Every call is kept in `port_calls`** (`loading` / `unloading` / `no_change` / `no_draft`).
  Only real loads and discharges become `cargo_events`. Many readers (24 h counts, analytics,
  the classifier's cargo status) count every `cargo_events` row and treat `created_at` as the
  event time, so new events set `created_at` = departure time and no "unknown" rows are added.
- **PortWatch is read only when it has something new** (`backend/app/services/portwatch_client.py`). It publishes about once a week, and all
  its visitors share one limit per minute. So we first ask when its data last changed, then read all places in a few requests, and wait
  a minute when it refuses. Without a complete answer nothing is stored.
- **PortWatch is a second opinion, not ground truth.** The IMF also builds it from satellite
  AIS draft changes. It runs about a week late, is in metric tonnes (converted at 7.31 bbl/t),
  and is weak at the Gulf export terminals, just as we are. Port mapping
  (`ports.portwatch_portid`) was reviewed by hand. Forcados, LOOP and Shinas have no match.
- **Fair comparison.** The ours-vs-PortWatch comparison starts at our first call at that port
  (some ports were added late) and leaves out days our tracker was blind.

## What we learned from live data (before the detector rewrite)

- Where we did catch a call, our barrels per call matched PortWatch closely
  (Amsterdam: 37k vs 40k bbl).
- Share of PortWatch tanker calls we caught: Amsterdam 51%, Antwerp 7%, Singapore 2%,
  Rotterdam under 1%. Detection, not physics, was the bottleneck; that is what the rewrite targets.
- Gulf terminals (Ras Tanura, Kharg, Basra, Mina Al Ahmadi) show almost nothing in either
  source: AIS coverage there is poor.

## Known limits and next steps

1. **Check the rewrite on live data.** After deploy, open Rotterdam, Singapore and Antwerp and
   read "Port calls, ours vs PortWatch". The detector rebuilds 60 days of calls on its first run.
2. **AIS coverage.** Every port has berth/anchorage polygons (`OIL_TERMINAL_ZONE_BOXES` in
   `port_zones.py` for the 45 big terminals), and `TERMINAL_BBOXES` in
   `app/services/ais_ingestion.py` subscribes aisstream to a tight box around each one
   (`test_ais_terminal_coverage.py` keeps the two in step). What remains is receiver
   coverage: Ningbo-Zhoushan, Kharg, Mina Al Ahmadi, Muscat and LOOP sit inside subscribed
   boxes but aisstream gets almost nothing there. A worldwide subscription is behind
   `AIS_COVERAGE_MODE` (`app/services/ais_coverage.py`); `global_trial` runs it for an hour
   with a memory / lag guard and reports the load in `/api/system/health` telemetry.
   The Dec 20 trial (66 min over two runs) took about 5,600 msgs/min (peak 10k). Process RSS
   stayed flat at about 185 MB, loop lag was 2 ms or less, and host free memory never went
   below 480 MB. Stored positions per hour rose about 3×, almost all of the gain from aisstream.
   Production now runs `global` (set in `docker-compose.prod.yml`). The same guard still
   switches back to zones if memory or lag breaches its limits; set `AIS_COVERAGE_MODE=zones`
   to opt out.
3. **Stale drafts.** `no_change` calls at oil terminals with long berth stays are likely drafts
   the crew never updated. They could fall back to class-typical cargo with a wide range.
4. **Gulf blind spot.** Hormuz-area positions come from hormuz.now, which has no draft; use
   transit direction (`cargo_inference.py`) and satellite detections for those flows.
5. **Calibrate against official data** (US crude exports: done, see [us-crude-export-check.md](us-crude-export-check.md); JODI monthly exports, EIA weekly imports) and publish
   a scorecard: the "Beat the Number" feature.

## Global oil on water (own estimator)

A second, global number: barrels aboard the tracked tanker fleet right now. It uses only our
AIS, never PortWatch/JODI/EIA (those stay a scorecard).

- **Logic:** `app/utils/oil_on_water.py` (pure, tested in `tests/test_oil_on_water.py`).
  Ocean-going tankers only (≥120 m or ≥10k DWT). Each ship gets a mean and σ:
  ballast → 0; laden → draft estimate (or 95% of capacity without a draft); ambiguous draft →
  draft estimate with σ = 20% of capacity; no draft at all → laden share of live ships of the
  same hull class (prior) × 95% of capacity.
- **Who counts:** heard within 6 h = live; silent up to 30 days = carried forward with its last
  cargo (as out_of_range or dark, using the coverage verdicts from #223); silent longer =
  expired, left out of the total and shown separately as an extrapolation.
- **Range:** 2 × random σ (cancels across thousands of ships) plus systematic terms: 20% of
  carried-forward barrels and 10 points of laden share on no-draft ships. On live data
  (Dec 2026) this gave about 900M bbl, 705M–1,095M; the systematic part dominates.
- **Split by state:** `by_state` divides the same ships and barrels by what each ship does, with the
  states of `vessel_state_classifier.py` (floating storage = loaded, offshore, still for 7+ days). A
  silent ship may sail or lie still, so it is a part of its own. The parts add up to the total.
- **Oil flow chart:** its tiles "Floating Storage" and "Loaded and Sailing" are two of these parts
  (`services/oil_stock.py`). Until late December 2026 they were deadweight × 6.6 barrels for ships heard in 24 h, and
  floating storage also counted ships anchored at a port for 7+ days, so the tiles changed then. An estimate from before the
  split has no parts: the tiles say "Unknown". "Oil Through Straits" is another quantity: a ship counts at each strait it
  passes, so the sum of all straits is not the oil moved in the world.
- **Plumbing:** `OilOnWaterEstimator` in the worker snapshots every 30 min into
  `oil_on_water_snapshots`; `GET /api/analytics/oil-on-water?days=30` serves current detail and
  history; `OilOnWaterCard` sits on the Dashboard.
- **Next:** narrow the systematic band with draft-change history of silent ships, and a flow
  number (barrels moved per day) from loads/discharges.

## Barrels moved per day (own estimator)

`app/utils/oil_flow.py` (tests in `tests/test_oil_flow.py`), run every 6 h by `OilFlowEstimator`
into `oil_flow_estimates`, served at `GET /api/analytics/oil-flow`, shown in `BarrelsMovedCard`.

- **Observed loads and discharges.** For each ocean-going tanker, take the last draft it
  reported on each UTC day. A jump of at least 1 m and a quarter of capacity between two
  observed days is a load or a discharge. It is sized with the same draft-to-barrels function
  as the oil-on-water stock. A jump counts only if the ship was heard within 3 days before it.
  A crude-size hull that jumps and jumps back within 2 days is treated as a typo; small
  product and bunker tankers really cycle that fast, so theirs are kept. This number is a
  floor: it misses ships we did not hear before and after.
- **Global flow (Little's law).** Flow = barrels on water ÷ days a barrel spends aboard.
  Turnover = loads ÷ barrel-days aboard, measured over the last 30 days on ships heard
  (with a draft) on at least 40% of days. It is computed separately for crude-size hulls
  (Aframax and larger) and product-size hulls, then weighted by each band's share of the
  oil-on-water stock (`by_class` in the snapshot). Without the split, fast-cycling small
  tankers, which dominate the well-observed sample, would set the rate for a stock that is
  mostly VLCCs. A band with fewer than 30 such ships borrows the pooled rate (flagged in
  `bands`). Range = bootstrap over ships × the oil-on-water range.
- **Data sources and freshness:**
  - Drafts come from `vessel_positions.draft`, which ingestion stamps with the latest
    *static* draft it holds for the ship.
  - **Until 2026-12-03 ~08:00 UTC ingestion divided aisstream drafts by 10** (fixed in
    `4f585ee`). Stored drafts before then read 0.5–1.5 m and are not metres, so days before
    `DRAFTS_RELIABLE_SINCE` (2026-12-04) are ignored and the window is clamped to it. Hull
    validity bounds reject those values anyway; `vessels.draft` and the stock are not
    affected.
  - The stock is the latest oil-on-water snapshot. If it is older than 6 h, the flow is
    withheld rather than scaled by a stale number.
- **First look (600-ship live sample, Dec 20, 16 usable days):**
  - 108 well-observed ships; about 23–28 days aboard; about 33–40M bbl/day.
  - Crude-size ships carry about two thirds of the stock.
  - Before the review fixes, the 13 unusable days had produced about 27M bbl/day from
    only 39 qualifying ships.
- **Known biases:** crews who never update the draft hide loads but still count as barrels
  aboard. That pushes turnover down and the flow low. The figure covers the tankers we track,
  not the world. Compare with JODI/EIA in the scorecard before trusting the absolute level.

## Dark vs out of AIS range

`app/utils/ais_coverage_grid.py`, run by `DarkFleetDetector` every 15 min.

- **Coverage:** a 1° cell is covered if tanker positions from any feed arrived in at least
  50% of the last 168 hours (`ais_coverage_cells`, refreshed hourly).
- **Rule for a tanker silent 6 h or more:**
  - Last position uncovered → out of range (`last_position_uncovered`).
  - Within 25 km of a port, or of its resolved destination → dark, with no projection
    (`silent_near_port`). Ships near port have most likely arrived.
  - Moving at 3 kn or more → dead-reckon up to 48 h. Leaving covered cells → out of range
    (`sailed_out_of_coverage`); otherwise dark (`silent_inside_coverage`).
  - Stopped → dark (`silent_while_stationary`).
- **Motion:** comes from the ship's own last 3 h of positions (20 min minimum span), worked out
  once per gap. AIS-reported speed and course are the fallback; they are often stale near
  ports. Example: AL SAMHA reported 321° but its track was 218°, into Abu Dhabi.
- **Storage:** `ais_gaps.silence_reason` and `motion_source` / `motion_speed_kn` /
  `motion_course` record the verdict and the motion used. The classifier copies the reason
  into `vessels.state_reason`, so the map panel shows why.
- **Map panel:** the badge for dark and out-of-range ships counts from *last seen*, not from
  when the label was applied.

## Settings and migrations

- Migrations, in order: `recalculate_cargo_event_barrels`, `add_portwatch_port_daily`, `add_port_calls`,
  `add_oil_terminal_zone_polygons`, `add_ais_coverage`, `add_oil_on_water_snapshots`, `add_oil_flow_estimates`, `add_ais_gap_silence_reason`.
- `PORT_PROXIMITY_KM`, `STATIONARY_SPEED_KNOTS` and `DEPARTURE_SPEED_KNOTS` in `Settings` are
  no longer read. They are kept so a `.env` that still sets them does not fail validation.
