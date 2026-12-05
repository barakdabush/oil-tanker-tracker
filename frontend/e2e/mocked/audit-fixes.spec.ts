import { test, expect } from "@playwright/test";

const MOCK_FORECAST_AUDIT = {
  symbol: "BZ=F",
  symbol_label: "Brent Crude",
  as_of: "2026-12-04T10:00:00Z",
  current_price_usd: 90.72,
  price_date: "2026-12-04",
  daily_vol_pct: 2.3,
  composite_score: -4.2,
  primary_horizon: "5d",
  verdict: "Neutral",
  direction: "neutral",
  headline_summary:
    "5d outlook is range-bound (~$90.63 vs $90.72 now) — driven primarily by news analog memory. High price swings remain likely.",
  horizons: {
    "3d": {
      horizon: "3d",
      verdict: "Neutral",
      direction: "neutral",
      predicted_return_pct: -0.05,
      predicted_price_usd: 90.67,
      price_low_usd: 87.9,
      price_high_usd: 93.4,
      confidence_pct: 52.0,
      pillar_return_pct: -0.05,
      ml_return_pct: null,
      ml_weight: 0.0,
      backtest_hit_rate_pct: 81.2,
      backtest_mae_pct: null,
      backtest_samples: 80,
      wave_state: "Range-Bound",
      up_wave_prob_pct: 28,
      range_prob_pct: 46,
      down_wave_prob_pct: 26,
      volatility_alert: {
        threshold_pct: 2.6,
        live_prob_pct: 74.0,
        alert_state: "High Volatility Alert",
        tier1_accuracy_pct: 81.2,
        tier1_samples: 64,
        tier1_p_value: 0.001,
        roc_auc: 0.67,
      },
      spike_radar: {
        threshold_pct: 4.1,
        live_spike_prob_pct: 42.0,
        alert_state: "Normal",
        base_rate_pct: 24.0,
        alert_precision_pct: 22.5,
        alert_samples: 30,
        lift_x: 0.94,
        indep_p_value: 0.42,
      },
    },
    "5d": {
      horizon: "5d",
      verdict: "Neutral",
      direction: "neutral",
      predicted_return_pct: -0.1,
      predicted_price_usd: 90.63,
      price_low_usd: 85.4,
      price_high_usd: 95.8,
      confidence_pct: 55.0,
      pillar_return_pct: -0.1,
      ml_return_pct: null,
      ml_weight: 0.0,
      backtest_hit_rate_pct: 84.4,
      backtest_mae_pct: null,
      backtest_samples: 77,
      wave_state: "Range-Bound",
      up_wave_prob_pct: 31,
      range_prob_pct: 40,
      down_wave_prob_pct: 29,
      volatility_alert: {
        threshold_pct: 3.2,
        live_prob_pct: 78.5,
        alert_state: "High Volatility Alert",
        tier1_accuracy_pct: 84.4,
        tier1_samples: 77,
        tier1_p_value: 0.0,
        roc_auc: 0.69,
      },
      spike_radar: {
        threshold_pct: 5.0,
        live_spike_prob_pct: 61.0,
        alert_state: "Spike Risk Elevated",
        base_rate_pct: 26.0,
        alert_precision_pct: 49.0,
        alert_samples: 25,
        lift_x: 1.92,
        indep_p_value: 0.004,
      },
    },
  },
  pillars: [
    {
      key: "news_analogs",
      label: "News Analog Memory",
      score: 12.0,
      weight: 0.35,
      direction: "neutral",
      summary: "Active news points slightly higher.",
      metrics: ["382 events in last 48h"],
    },
    {
      key: "chokepoint_flow",
      label: "Chokepoints & Tanker Flows",
      score: 8.0,
      weight: 0.3,
      direction: "neutral",
      summary: "Hormuz transits elevated.",
      metrics: ["Hormuz active transits stable"],
    },
    {
      key: "dark_fleet_supply",
      label: "Dark Fleet & Supply Chain",
      score: -6.0,
      weight: 0.2,
      direction: "neutral",
      summary: "Floating storage near seasonal average.",
      metrics: ["1,240 dark tankers"],
    },
    {
      key: "market_momentum",
      label: "Price Momentum & Regime",
      score: -10.0,
      weight: 0.15,
      direction: "neutral",
      summary: "Volatility remains elevated.",
      metrics: ["OVX implied vol elevated"],
    },
  ],
  top_drivers: [
    {
      source_type: "news",
      title: "Sample driver headline",
      impact_direction: "bullish",
      expected_move_pct: 1.1,
      horizon: "3d",
      confidence_pct: 65,
      detail: "Historical analogs rose slightly.",
    },
  ],
  active_news_count_48h: 18,
  analog_memory_size: 4894,
  latest_briefing_bias: "neutral",
  latest_briefing_summary: "Mixed signals across crude markets.",
  deep_model: {
    symbol: "BZ=F",
    current_price_usd: 90.72,
    n_models: 5,
    horizons: {
      "5d": {
        horizon: "5d",
        predicted_price_usd: 90.9,
        predicted_return_pct: 0.2,
        expected_vol_pct: 3.1,
        band70_low_usd: 87.9,
        band70_high_usd: 93.9,
        band90_low_usd: 85.0,
        band90_high_usd: 96.8,
        prob_up_pct: 32,
        prob_range_pct: 40,
        prob_down_pct: 28,
        direction: "neutral",
        conviction: "Low",
      },
    },
  },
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
    await page.route("**/api/system/logs*", (route) =>
      route.fulfill({ json: { total_returned: 0, logs: [] } })
    );

    await page.goto("/system");
    await expect(page.getByText("🟢 aisstream")).toBeVisible();
    await expect(page.getByText("11,065 tankers · 482 filtered (<60m) · 12 buffered")).toBeVisible();
    await expect(page.getByText("known_tankers")).toHaveCount(0);

    // Freshness table is wrapped in horizontal scroll container and never overflows viewport width
    const docOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
    expect(docOverflow).toBe(true);
    await context.close();
  });

  test("Dashboard shows loading dashes instead of 0 bbl, deduplicates DeepModelCard, and renders single-line risk pill on mobile", async ({ browser }) => {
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
          fleet: { total_vessels: 11065, in_transit: 7420, at_port: 3373, currently_dark: 1240, loaded: 4100, ballast: 3320 },
          active_alerts: 1251,
          ongoing_sts_events: 9,
          congested_chokepoints: 2,
          recent_cargo_events: [],
          daily_volume_barrels: 12400000,
        },
      });
    });
    await page.route("**/api/forecast/bottom-line*", (route) => route.fulfill({ json: MOCK_FORECAST_AUDIT }));
    await page.route("**/api/news/events*", (route) => route.fulfill({ json: [] }));

    await page.goto("/");
    // While dashboard fetch is pending, fake "0 bbl" is NOT flashed
    await expect(page.getByText("Loading recent cargo events…")).toBeVisible();
    await expect(page.getByText("0 bbl")).toHaveCount(0);

    resolveDash();
    await expect(page.getByText("11,065")).toBeVisible();
    await expect(page.getByText("9 STS · 2 congested · 1,240 dark")).toBeVisible();

    // Dashboard compact card does NOT embed DeepModelCard or Wave GBT jargon
    await expect(page.getByTestId("deep-model-card")).toHaveCount(0);
    await expect(page.getByText(/Wave GBT/i)).toHaveCount(0);

    // Mobile Volatility pill stays single-line (< 36px height), and low-edge Upside Spike card is removed
    const volPill = page.getByTestId("volatility-alert-pill");
    await expect(volPill).toBeVisible();
    const pillBox = await volPill.boundingBox();
    expect(pillBox).not.toBeNull();
    expect(pillBox!.height).toBeLessThan(36);
    await expect(page.getByTestId("spike-alert-pill")).toHaveCount(0);
    await expect(page.getByText("Neutral · +12/100")).toBeVisible();
    await context.close();
  });

  test("News page omits DeepModelCard and Upside Spike Risk, and clarifies Tone vs Past analogs", async ({ page }) => {
    await page.route("**/api/news/summary*", (route) =>
      route.fulfill({
        json: {
          events_24h: 14,
          high_impact_events_24h: 2,
          total_events_30d: 180,
          net_pressure_24h: 2.1,
          net_pressure_score: 48,
          pressure_label: "Neutral / Balanced",
          top_event_24h: null,
          strongest_learned_driver: null,
          llm_enabled: false,
          llm_provider: null,
          scoring_mode: "Local Rules + Empirical Lag",
        },
      })
    );
    await page.route("**/api/forecast/bottom-line*", (route) => route.fulfill({ json: MOCK_FORECAST_AUDIT }));
    await page.route("**/api/forecast/replay*", (route) =>
      route.fulfill({
        json: {
          symbol: "BZ=F",
          symbol_label: "Brent Crude",
          anchor_date: "2026-12-04",
          anchor_price_usd: 90.72,
          latest_actual_date: "2026-12-04",
          is_live: true,
          daily_vol_pct: 2.3,
          actual_prices: [{ date: "2026-12-04", price_usd: 90.72 }],
          selectable_dates: ["2026-12-04"],
          features: [],
          winner_key: null,
          winner_label: null,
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
            prediction: {
              symbol: "BZ=F",
              peak_horizon: "7d",
              direction: "bearish",
              expected_return_pct: -0.35,
              range_low_pct: -1.5,
              range_high_pct: 0.8,
              confidence_pct: 58,
              analog_count: 8,
              avg_similarity: 0.48,
              similarity_mode: "hybrid",
              narrative: "Analogs slipped -0.35% over 7d.",
              horizons: {},
              analogs: [],
            },
            articles: [],
          },
        ],
      })
    );

    await page.goto("/news");
    await expect(page.getByTestId("deep-model-card")).toHaveCount(0);
    await expect(page.getByText(/Upside Spike Risk/i)).toHaveCount(0);
    await expect(page.getByText("Tone: ▲ Bullish")).toBeVisible();
    const banner = page.getByTestId("event-prediction-banner").first();
    await expect(banner).toContainText("Past analogs:");
    await expect(banner).toContainText("Brent -0.35% (7d)");
  });

  test("Analytics renders colored Fleet Breakdown donut, grouped OpenWaters, clean OFAC pills, and hides empty Top Routes", async ({ page }) => {
    await page.route("**/api/schedules/summary*", (route) =>
      route.fulfill({
        json: {
          total_active_vessels: 100, evaluated_vessels: 80, on_time_count: 60, slight_delay_count: 10,
          delayed_count: 6, overdue_count: 4, arrived_count: 10, for_orders_count: 5, stale_eta_count: 3, unmapped_count: 2,
          on_time_pct: 75, delayed_pct: 25, avg_delay_hours: 14, delayed_dwt_total: 1200000, by_region: [],
        },
      })
    );
    await page.route("**/api/schedules/ports*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/schedules/vessels*", (route) => route.fulfill({ json: { vessels: [], total: 0 } }));
    await page.route("**/api/chokepoints/portwatch*", (route) =>
      route.fulfill({
        json: {
          portname: "Strait of Hormuz",
          portid: null,
          latest_date: null,
          latest_total: 0,
          latest_tanker: 0,
          seven_day_avg_total: 0,
          seven_day_avg_tanker: 0,
          baseline_avg_total: 0,
          throughput_pct: null,
          series: [],
        },
      })
    );
    await page.route("**/api/analytics/ingestion*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/analytics/position-sources*", (route) =>
      route.fulfill({
        json: [
          { source: "aisstream", count: 80000, percentage: 80.0 },
          { source: "openwaters:station:ed25519:abcdef123456", count: 12000, percentage: 12.0 },
          { source: "openwaters:station:ed25519:999999abcdef", count: 8000, percentage: 8.0 },
        ],
      })
    );
    await page.route("**/api/analytics/sanctions*", (route) =>
      route.fulfill({
        json: {
          total_ofac_vessels: 115,
          matched_tracked_count: 1,
          vessels: [
            {
              mmsi: 273444555,
              imo: 9333444,
              name: "SHADOW STAR",
              flag: "Russia",
              last_speed: 10.5,
              last_seen: "2026-12-04T09:00:00Z",
              program: "UKRAINE-EO13662 · RUSSIA-EO14024",
            },
          ],
        },
      })
    );
    await page.route("**/api/analytics/volume*", (route) =>
      route.fulfill({ json: [{ date: "2026-12-03", volume_barrels: 4200000, vessel_count: 12 }] })
    );
    await page.route("**/api/analytics/top-routes*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/analytics/fleet-status*", (route) =>
      route.fulfill({
        json: { total_vessels: 5000, in_transit: 3000, at_port: 1500, currently_dark: 400, loaded: 1800, ballast: 1200 },
      })
    );

    await page.goto("/analytics");

    // Top Tanker Routes hidden when empty
    await expect(page.getByText("Top Tanker Routes")).toHaveCount(0);

    // Fleet Breakdown donut has colored SVG sectors + Cargo Laden/Ballast counts
    const fleetPanel = page.getByTestId("fleet-breakdown-panel");
    await expect(fleetPanel).toBeVisible();
    await expect(fleetPanel).toContainText("1,800");
    await expect(fleetPanel).toContainText("1,200");
    await expect(fleetPanel.locator(".recharts-sector").first()).toBeVisible({ timeout: 10000 });
    const sectorFills = await fleetPanel.locator(".recharts-sector").evaluateAll((els) =>
      els.map((el) => el.getAttribute("fill") || (el as SVGElement).style.fill)
    );
    expect(sectorFills).toContain("#06b6d4");
    expect(sectorFills).toContain("#10b981");

    // OpenWaters stations grouped into 1 readable label
    await expect(page.getByText("OpenWaters (2 stations)")).toBeVisible();
    await expect(page.getByRole("button", { name: "Show 2 stations" })).toBeVisible();

    // OFAC program pills + Map link
    await expect(page.getByText("UKRAINE-EO13662")).toBeVisible();
    await expect(page.getByText("RUSSIA-EO14024")).toBeVisible();
    await expect(page.getByRole("link", { name: "Locate →" })).toHaveAttribute("href", "/map?mmsi=273444555");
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

  test("Alerts page uses true dark KPI, defaults to Dark Only filter, links vessel names, and labels chokepoint zone count", async ({ page }) => {
    await page.route("**/api/analytics/fleet-status*", (route) =>
      route.fulfill({ json: { total_vessels: 11065, in_transit: 7420, at_port: 3373, currently_dark: 1240, loaded: 0, ballast: 0 } })
    );
    await page.route("**/api/alerts/dark-fleet*", (route) =>
      route.fulfill({
        json: [
          {
            id: "g1",
            mmsi: 636019822,
            vessel_name: "PACIFIC EAGLE",
            gap_start: "2026-12-03T10:00:00Z",
            gap_end: null,
            last_known_lat: 26.2,
            last_known_lon: 56.3,
            reappear_lat: null,
            reappear_lon: null,
            distance_jumped_km: null,
            status: "extended_dark",
            spoofing_suspected: false,
            near_port_on_reappear: null,
          },
        ],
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
            start_time: "2026-12-03T06:00:00Z",
            end_time: "2026-12-03T11:00:00Z",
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
    await expect(page.getByText("1,240")).toBeVisible();
    await expect(page.getByRole("button", { name: "Dark Only" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Resolved & Spoofing" })).toBeVisible();
    await expect(page.getByRole("link", { name: "PACIFIC EAGLE" })).toHaveAttribute("href", "/map?mmsi=636019822");
    await expect(page.getByRole("link", { name: "NORDIC PRIDE" })).toHaveAttribute("href", "/map?mmsi=538001111");
    await expect(page.getByText("in zone now").first()).toBeVisible();
  });

  test("Market page formats prices cleanly, avoids -0.00 correlations, and hides admin buttons in Tools menu", async ({ page }) => {
    await page.route("**/api/forecast/bottom-line*", (route) => route.fulfill({ json: MOCK_FORECAST_AUDIT }));
    await page.route("**/api/forecast/futures-curve*", (route) => route.fulfill({ status: 404, json: {} }));
    await page.route("**/api/forecast/deep-scorecard*", (route) => route.fulfill({ status: 404, json: {} }));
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
    await expect(page.locator("table.data-table")).toContainText("$103.60");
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
