import { test, expect } from "@playwright/test";

const FLEET = {
  total_vessels: 11065, in_transit: 2420, at_port: 1373, waiting: 912, stopped_at_sea: 640, state_unknown: 20,
  currently_dark: 240, silent_unclear: 1690, out_of_range: 2600, silent_not_judged: 1170, loaded: 4100, ballast: 3320,
};

test.describe("Web App Audit Fixes E2E", () => {
  test("System tab separates AIS feeds from scalar telemetry and scrolls cleanly on mobile", async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await context.newPage();

    await page.route("**/api/system/health*", (route) =>
      route.fulfill({
        json: {
          checked_at: "2026-12-04T10:00:00Z",
          services: [
            { name: "backend", label: "Backend API", status: "healthy", errors_1h: 0, warnings_1h: 0, last_log_at: "2026-12-04T09:59:00Z" },
            {
              name: "websocket",
              label: "WebSocket / AIS",
              status: "healthy",
              errors_1h: 0,
              warnings_1h: 0,
              last_log_at: "2026-12-04T09:59:30Z",
              ais_sources: {
                aisstream: { connected: true, messages_received: 54321, tanker_positions: 900, last_message_at: "2026-12-04T09:59:50Z" },
                openwaters: { connected: true, messages_received: 12000, tanker_positions: 300, last_message_at: "2026-12-04T09:59:40Z" },
                hormuz_now: { connected: true, messages_received: 84, tanker_positions: 20, last_message_at: "2026-12-04T09:55:00Z" },
              },
              telemetry: {
                known_tankers: 11065,
                known_short_vessels: 482,
                pending_positions: 12,
              },
            },
          ],
          pipelines: [
            {
              name: "AIS Vessel Positions",
              source: "aisstream.io + openwaters.io",
              latest_at: "2026-12-04T09:59:50Z",
              count: 145000,
              count_label: "last 24h",
              status: "healthy",
            },
          ],
        },
      })
    );
    await page.goto("/system");
    await expect(page.getByText("🟢 aisstream")).toBeVisible();
    await expect(page.getByText("11,065 tankers · 482 filtered (<60m) · 12 buffered")).toBeVisible();
    await expect(page.getByText("known_tankers")).toHaveCount(0);
    // Raw log viewer was removed from the UI
    await expect(page.getByText("Container & Worker Logs")).toHaveCount(0);

    // Freshness table is wrapped in horizontal scroll container and never overflows viewport width
    const docOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
    expect(docOverflow).toBe(true);
    await context.close();
  });

  test("Dashboard shows loading dashes instead of 0 bbl on mobile", async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await context.newPage();

    let resolveDash!: () => void;
    const dashGate = new Promise<void>((r) => {
      resolveDash = r;
    });

    await page.route("**/api/analytics/dashboard*", async (route) => {
      await dashGate;
      await route.fulfill({
        json: {
          fleet: FLEET,
          active_alerts: 253,
          ongoing_sts_events: 9,
          congested_chokepoints: 1,
          unusual_chokepoints: 3,
          rule_alerts: 1,
          recent_cargo_events: [],
          daily_volume_barrels: 12400000,
        },
      });
    });
    await page.route("**/api/news/events*", (route) => route.fulfill({ json: [] }));

    await page.goto("/");
    // While dashboard fetch is pending, fake "0 bbl" is NOT flashed
    await expect(page.getByText("Loading…", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("0 bbl")).toHaveCount(0);

    resolveDash();
    await expect(page.getByText("11,065")).toBeVisible();
    await expect(page.getByText("Possibly dark 240 · Unusual straits 3 · Possible ship-to-ship transfers 9 · My alerts 1")).toBeVisible();
    // Cargo-event table and duplicate Alert Summary panel were dropped
    await expect(page.getByText("Recent Cargo Events")).toHaveCount(0);
    await expect(page.getByText("Alert Summary")).toHaveCount(0);
    await context.close();
  });

  test("News page keeps the tone of the words apart from the past price moves", async ({ page }) => {
    await page.route("**/api/news/summary*", (route) =>
      route.fulfill({
        json: {
          events_24h: 14,
          high_impact_events_24h: 2,
          total_events_30d: 180,
          net_pressure_24h: 2.1,
          net_pressure_score: 48,
          pressure_label: "Mostly bullish headlines",
          top_event_24h: null,
          strongest_learned_driver: null,
          llm_enabled: false,
          llm_provider: null,
          scoring_mode: "Local Rules + Empirical Lag",
        },
      })
    );
    await page.route("**/api/news/impact-matrix*", (route) =>
      route.fulfill({ json: { symbol: "BZ=F", as_of_date: "2026-12-04", horizon_order: [], rows: [] } })
    );
    await page.route("**/api/agent-intel/briefings/latest*", (route) => route.fulfill({ status: 404, json: {} }));
    await page.route("**/api/news/events*", (route) =>
      route.fulfill({
        json: [
          {
            id: 501,
            headline: "Tanker rerouting boosts supply squeeze talk despite historical pullback",
            summary: "Test event summary",
            event_type: "chokepoint_attack_blockade",
            event_type_label: "Chokepoint Disruption",
            chokepoints: ["Strait of Hormuz"],
            entities: [],
            primary_region: "Persian Gulf",
            first_seen_at: "2026-12-04T09:00:00Z",
            market_aligned_at: "2026-12-04T09:00:00Z",
            article_count: 2,
            distinct_sources: 2,
            max_source_tier: 1,
            novelty_score: 0.8,
            effective_direction: 0.85,
            effective_severity: 0.8,
            prior_rank_score: 76.0,
            learned_impact_score: -0.35,
            llm_enriched: false,
            llm_confidence: null,
            llm_estimated_mbpd: null,
            llm_rationale: null,
            brent_impact: null,
            wti_impact: null,
            similar_events: {
              symbol: "BZ=F",
              similarity_mode: "hybrid_tfidf_structured",
              anchored_at: "2026-12-04T09:00:00Z",
              price_t0: 90.72,
              horizons: {},
              analogs: [],
            },
            articles: [],
          },
        ],
      })
    );

    await page.goto("/news");
    await expect(page.getByTestId("news-pressure-card")).toContainText("Mostly bullish headlines");
    await expect(page.getByText("Tone: ▲ Bullish")).toBeVisible();
    await expect(page.getByTestId("similar-events-history").first()).toHaveText("Too few similar events");
  });

  test("Analytics keeps only the flow charts and hides empty Top Routes", async ({ page }) => {
    await page.route("**/api/chokepoints/traffic", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/analytics/top-routes*", (route) => route.fulfill({ json: [] }));

    await page.goto("/analytics");
    await expect(page.getByRole("heading", { name: "Analytics" })).toBeVisible();

    // Top Tanker Routes hidden when empty
    await expect(page.getByText("Top Tanker Routes")).toHaveCount(0);

    // Table-heavy sections were dropped in favour of charts
    await expect(page.getByTestId("fleet-breakdown-panel")).toHaveCount(0);
    await expect(page.getByText("US Treasury OFAC SDN")).toHaveCount(0);
    await expect(page.getByText("Vessel Schedule Leaderboard")).toHaveCount(0);
    await expect(page.getByText("Where the oil is")).toHaveCount(0);
  });

  test("Ports drilldown suppresses duplicate Singapore · Singapore header", async ({ page }) => {
    await page.route("**/api/ports/congestion*", (route) =>
      route.fulfill({
        json: [
          {
            port_id: 99,
            name: "Singapore",
            country: "Singapore",
            region: "SE Asia",
            port_type: "oil_terminal",
            latitude: 1.26,
            longitude: 103.82,
            berthed_count: 15,
            anchored_waiting_count: 30,
            total_count: 45,
            laden_waiting_count: 12,
            ballast_waiting_count: 10,
            median_wait_hours: 18.0,
            avg_wait_hours: 24.5,
            max_wait_hours: 374.0,
            total_dwt_waiting: 4200000,
            total_dwt_berthed: 2100000,
            utilization_pct: 91,
          },
        ],
      })
    );
    await page.route("**/api/ports/99/history*", (route) =>
      route.fulfill({ json: { port_id: 99, name: "Singapore", country: "Singapore", region: "SE Asia", days: 30, series: [] } })
    );
    await page.route("**/api/ports/99/vessels*", (route) =>
      route.fulfill({ json: { port_id: 99, name: "Singapore", total: 0, vessels: [] } })
    );
    await page.route("**/api/ports/99/activity*", (route) => route.fulfill({ json: [] }));

    await page.goto("/ports");
    await page.locator("table.data-table tbody tr", { hasText: "Singapore" }).click();
    const drilldown = page.getByTestId("port-drilldown-panel");
    await expect(drilldown).toBeVisible();
    await expect(drilldown).toContainText("🔍 Singapore");
    await expect(drilldown).not.toContainText("Singapore · Singapore");
  });

  test("Alerts page uses true dark KPI, drops long vessel tables, and labels chokepoint zone count", async ({ page }) => {
    await page.route("**/api/analytics/fleet-status*", (route) =>
      route.fulfill({ json: FLEET })
    );
    // Dates relative to today so they always fall inside the 30-day trend window
    const dayIso = (daysAgo: number) => new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10);
    await page.route("**/api/global-oil-features/snapshots*", (route) =>
      route.fulfill({
        json: [3, 2, 1].map((d, i) => ({ snapshot_date: dayIso(d), dark_vessels_count: 12 + i })),
      })
    );
    await page.route("**/api/alerts/sts-events*", (route) =>
      route.fulfill({
        json: [
          {
            id: "s1",
            vessel_a_mmsi: 538001111,
            vessel_b_mmsi: 538002222,
            vessel_a_name: "NORDIC PRIDE",
            vessel_b_name: "NORDIC STAR",
            start_time: `${dayIso(2)}T06:00:00Z`,
            end_time: `${dayIso(2)}T11:00:00Z`,
            lat: 36.4,
            lon: 22.8,
            distance_from_port_km: 18.0,
            vessel_a_draft_change: 0.7,
            vessel_b_draft_change: -0.6,
            estimated_volume_barrels: 450000,
            status: "confirmed",
            confidence: 0.88,
          },
        ],
      })
    );
    await page.route("**/api/alerts/chokepoints*", (route) =>
      route.fulfill({
        json: [
          { id: 1, name: "Strait of Malacca", region: "SE Asia", avg_daily_oil_flow_mbd: 16.0, congestion_threshold: 25, current_vessel_count: 57, congestion_status: "congested" },
        ],
      })
    );

    await page.goto("/alerts");
    const dark = page.locator(".stat-card", { hasText: "Possibly Dark" });
    await expect(dark.locator(".stat-card-value")).toHaveText("240");
    await expect(dark).toContainText("1,690 others silent in port, at anchor or unclear");
    await expect(page.getByText("Dark Fleet Monitor")).toHaveCount(0);
    await expect(page.getByRole("heading", { name: /Ship-to-Ship Transfers/ })).toHaveCount(0);
    // 30-day trend charts replace the tables
    await expect(page.getByTestId("dark-trend-chart").locator(".recharts-line-curve")).toBeVisible({ timeout: 10000 });
    await expect(page.getByTestId("dark-trend-chart")).toContainText("Possibly dark tankers per day");
    await expect(page.getByTestId("dark-known-from")).toContainText("Before that we did not record why a ship went silent");
    await expect(page.getByTestId("sts-trend-chart").locator(".recharts-bar-rectangle path").first()).toBeVisible();
    await expect(page.getByText("passed", { exact: true }).first()).toBeVisible();
  });

  test("Market page formats prices cleanly, avoids -0.00 correlations, and hides admin buttons in Tools menu", async ({ page }) => {
    await page.route("**/api/forecast/futures-curve*", (route) => route.fulfill({ status: 404, json: {} }));
    await page.route("**/api/global-oil-features/snapshots*", (route) =>
      route.fulfill({
        json: [
          {
            snapshot_date: "2026-12-01",
            total_active_vessels: 4000,
            vessels_in_transit: 2500,
            vessels_at_port: 1500,
            avg_fleet_speed: 12.1,
            vessels_idle_gt_48h: 40,
            dark_vessels_count: 100,
            new_ais_gaps_24h: 10,
            resolved_gaps_24h: 5,
            avg_gap_duration_hours: 6.0,
            sts_events_24h: 2,
            sts_confirmed_24h: 1,
            chokepoint_transits_24h: 50,
            cargo_events_24h: 120,
            brent_close_usd: 103.6,
            wti_close_usd: 99.1,
          },
          {
            snapshot_date: "2026-12-02",
            total_active_vessels: 4001,
            vessels_in_transit: 2502,
            vessels_at_port: 1499,
            avg_fleet_speed: 12.2,
            vessels_idle_gt_48h: 41,
            dark_vessels_count: 101,
            new_ais_gaps_24h: 11,
            resolved_gaps_24h: 6,
            avg_gap_duration_hours: 6.1,
            sts_events_24h: 3,
            sts_confirmed_24h: 1,
            chokepoint_transits_24h: 52,
            cargo_events_24h: 121,
            brent_close_usd: 104.0,
            wti_close_usd: 99.5,
          },
          {
            snapshot_date: "2026-12-03",
            total_active_vessels: 4000,
            vessels_in_transit: 2500,
            vessels_at_port: 1500,
            avg_fleet_speed: 12.1,
            vessels_idle_gt_48h: 40,
            dark_vessels_count: 100,
            new_ais_gaps_24h: 10,
            resolved_gaps_24h: 5,
            avg_gap_duration_hours: 6.0,
            sts_events_24h: 2,
            sts_confirmed_24h: 1,
            chokepoint_transits_24h: 50,
            cargo_events_24h: 120,
            brent_close_usd: 103.6,
            wti_close_usd: 99.1,
          },
        ],
      })
    );

    await page.goto("/market");
    await expect(page.locator(".stat-card-value").filter({ hasText: "$103.60" })).toBeVisible();
    await expect(page.getByText("Daily Market & Tanker History")).toHaveCount(0);
    await expect(page.getByText("-0.00")).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Recalculate Market Features/i })).toHaveCount(0);
    await page.getByTestId("market-tools-btn").click();
    await expect(page.getByRole("button", { name: /Recalculate Market Features/i })).toBeVisible();
  });

  test("Map keeps Measure button inside mobile 375px viewport and keeps vessel/SAR panes below tooltips (650)", async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 375, height: 812 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await context.newPage();

    await page.route("**/api/vessels*", (route) => route.fulfill({ json: { vessels: [] } }));
    await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
    await page.route("**/api/chokepoints*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/alerts/sts-events*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/satellite/scenes*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/satellite/detections*", (route) =>
      route.fulfill({
        json: {
          detections: [
            {
              id: "sat-1",
              source: "copernicus_s1",
              scene_id: "SCENE1",
              detected_at: "2026-12-04T02:00:00Z",
              latitude: 26.2,
              longitude: 56.3,
              chokepoint_name: "Strait of Hormuz",
              estimated_length_m: 220,
              radar_strength_db: -4.0,
              confidence: 0.9,
              is_dark: true,
              matched_mmsi: null,
              matched_vessel_name: null,
              match_distance_km: null,
              detection_count: 1,
            },
          ],
          total: 199,
          dark_total: 199,
          matched_total: 0,
        },
      })
    );

    await page.goto("/map");
    await expect(page.locator(".leaflet-container")).toBeVisible({ timeout: 15000 });
    await expect(page.locator(".sar-marker-icon")).toHaveCount(1);

    const measureBtn = page.getByTestId("measure-toggle-btn");
    const mBox = await measureBtn.boundingBox();
    expect(mBox).not.toBeNull();
    expect(mBox!.x + mBox!.width).toBeLessThanOrEqual(375);

    const zIndices = await page.evaluate(() => {
      const vp = document.querySelector(".leaflet-vessel-pane") as HTMLElement | null;
      const sp = document.querySelector(".leaflet-satellite-sar-pane-pane") as HTMLElement | null;
      const tp = document.querySelector(".leaflet-tooltip-pane") as HTMLElement | null;
      return {
        vessel: vp ? Number(getComputedStyle(vp).zIndex) : null,
        sar: sp ? Number(getComputedStyle(sp).zIndex) : null,
        tooltip: tp ? Number(getComputedStyle(tp).zIndex) : null,
      };
    });
    expect(zIndices.vessel).not.toBeNull();
    expect(zIndices.vessel!).toBeLessThan(650);
    expect(zIndices.sar).not.toBeNull();
    expect(zIndices.sar!).toBeLessThan(650);
    await context.close();
  });
});
