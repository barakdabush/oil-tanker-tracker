import { test, expect, type Page } from "@playwright/test";

/** Price forecasts that did not beat a simple guess are gone from every page, also while an old API still answers. */

const REMOVED_WORDS =
  /bottom.line|buy bias|sell bias|hold & hedge|hold \/ wait|big swing risk|spike radar|deep ensemble|deep model|likely range|target \$|price forecast,|oil price outlook|oil outlook|price predict|predicted|accuracy|% confidence|time.machine|supply risk$|expected move/im;

const NOW = new Date().toISOString();

const OLD_BOTTOM_LINE = {
  symbol: "BZ=F",
  symbol_label: "Brent Crude",
  as_of: NOW,
  current_price_usd: 90.72,
  price_date: "2026-12-29",
  daily_vol_pct: 2.3,
  composite_score: 42,
  primary_horizon: "5d",
  verdict: "Bullish",
  direction: "bullish",
  headline_summary: "5d outlook is bullish.",
  horizons: {
    "5d": {
      horizon: "5d", verdict: "Bullish", direction: "bullish", predicted_return_pct: 3.1, predicted_price_usd: 93.53,
      price_low_usd: 88, price_high_usd: 99, confidence_pct: 71, pillar_return_pct: 3.1, ml_return_pct: null, ml_weight: 0,
      backtest_hit_rate_pct: null, backtest_mae_pct: null, backtest_samples: 0,
    },
  },
  pillars: [],
  top_drivers: [],
  active_news_count_48h: 3,
  analog_memory_size: 500,
  latest_briefing_bias: null,
  latest_briefing_summary: null,
};

const CURVE = {
  symbol: "BZ=F",
  as_of_date: "2026-12-30",
  structure: "Steep Backwardation",
  m1_m12_spread_usd: -10.2,
  m1_m12_spread_pct: -11.2,
  points: [
    { contract: "BZH27.NYM", label: "Mar '27", months_out: 1, price_usd: 90.9 },
    { contract: "BZJ27.NYM", label: "Apr '27", months_out: 2, price_usd: 89.1 },
    { contract: "BZK27.NYM", label: "May '27", months_out: 3, price_usd: 87.6 },
    { contract: "BZQ27.NYM", label: "Aug '27", months_out: 6, price_usd: 84.4 },
    { contract: "BZX27.NYM", label: "Nov '27", months_out: 9, price_usd: 82.1 },
    { contract: "BZG28.NYM", label: "Feb '28", months_out: 12, price_usd: 80.7 },
  ],
};

const SUMMARY = {
  events_24h: 14,
  high_impact_events_24h: 5,
  total_events_30d: 180,
  net_pressure_24h: 2.1,
  net_pressure_score: 48,
  pressure_label: "Mostly bullish headlines",
  top_event_24h: null,
  strongest_learned_driver: null,
  llm_enabled: false,
  llm_provider: null,
  scoring_mode: "Local Rules",
};

const history = {
  horizon: "3d", is_over: false, actual_return_pct: null,
  history: { event_count: 7, event_day_count: 7, min_event_days: 6, median_pct: 1.2, lowest_pct: -2.1, highest_pct: 3.4 },
};

const EVENTS = ["Three tankers explode in the Strait of Hormuz", "Producers agree to raise their output"].map((headline, id) => ({
  id, headline, summary: null, event_type: "chokepoint_attack_blockade", event_type_label: "Chokepoint Attack / Blockade",
  chokepoints: [], entities: [], primary_region: "", first_seen_at: NOW, market_aligned_at: NOW, article_count: 2,
  distinct_sources: 2, max_source_tier: 1, novelty_score: 0.8, effective_direction: 0.8, effective_severity: 0.8,
  prior_rank_score: 76, learned_impact_score: null, llm_enriched: false, llm_confidence: null, llm_estimated_mbpd: null,
  llm_rationale: null, brent_impact: null, wti_impact: null, articles: [],
  similar_events: { symbol: "BZ=F", similarity_mode: "hybrid", anchored_at: NOW, price_t0: 90, horizons: { "3d": history }, analogs: [] },
}));

const SNAPSHOTS = Array.from({ length: 12 }, (_, day) => ({
  snapshot_date: `2026-12-${18 + day}`, brent_close_usd: 90.72 - (11 - day) * 0.3, wti_close_usd: 86.1 - (11 - day) * 0.2,
  total_active_vessels: 4000 + ((day * 37) % 50), vessels_in_transit: 2500 + day, vessels_at_port: 1500 - day,
}));

const OUTLOOK = {
  symbol: "BZ=F",
  headline_model: "stage1",
  latest: {
    as_of_date: "2026-12-29", target_date: "2026-12-30", threshold_pct: 3.1, headline_model: "stage1",
    probabilities_pct: { climatology: 20, stage1: 28 }, adjustments: [], logged_at: NOW, realized_move_pct: null, outcome: null,
    inputs: { last_move_pct: 2.9, avg_move_5d_pct: 2.4, avg_move_20d_pct: 1.9, ovx: 41.2 },
  },
  backtest: { n: 500, feature_usage: [], skill_pct: { stage1: 10.9, stage2: null }, calibration: {
    stage1: [{ bin: "10–20%", n: 220, mean_forecast_pct: 15, observed_pct: 16 }, { bin: "20–30%", n: 150, mean_forecast_pct: 24, observed_pct: 23 }],
    stage2: [],
  } },
  live: { n: 0, recent: [], pending: 1 },
  log_window_london: "00:05–00:55",
};

async function mockApi(page: Page) {
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/forecast/bottom-line*", (route) => route.fulfill({ json: OLD_BOTTOM_LINE }));
  await page.route("**/api/forecast/futures-curve*", (route) => route.fulfill({ json: CURVE }));
  await page.route("**/api/forecast/spike-outlook*", (route) => route.fulfill({ json: OUTLOOK }));
  await page.route("**/api/global-oil-features/snapshots*", (route) => route.fulfill({ json: SNAPSHOTS }));
  await page.route("**/api/news/summary*", (route) => route.fulfill({ json: SUMMARY }));
  await page.route("**/api/news/events*", (route) => route.fulfill({ json: EVENTS }));
  await page.route("**/api/agent-intel/briefings/latest*", (route) => route.fulfill({ json: null }));
}

const LAST_PART_OF_PAGE = {
  "/": (page: Page) => page.getByTestId("similar-events-history").nth(1),
  "/market": (page: Page) => page.getByText("Oil for Feb '28 costs $10.20 less than oil for Mar '27 (−11.2%)"),
  "/news": (page: Page) => page.getByTestId("briefing-pending"),
};

for (const width of [375, 1280]) {
  for (const [path, lastPart] of Object.entries(LAST_PART_OF_PAGE)) {
    test(`${path} at ${width} px shows no removed price forecast`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await mockApi(page);
      await page.goto(path);
      await expect(lastPart(page)).toBeVisible();
      await page.waitForLoadState("networkidle");

      await expect(page.locator("body")).not.toContainText(REMOVED_WORDS);
      expect(await page.locator("body").innerText()).not.toMatch(REMOVED_WORDS);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: testInfo.outputPath("page.png"), fullPage: true });
    });
  }
}

test("News says that a new briefing is coming, and that its gauge is about the headlines", async ({ page }) => {
  await mockApi(page);
  await page.goto("/news");
  await expect(page.getByTestId("briefing-pending")).toContainText("A new briefing is on its way");
  const pressure = page.getByTestId("news-pressure-card");
  await expect(pressure).toContainText("Mostly bullish headlines");
  await expect(pressure).toContainText("+48");
  await expect(pressure).toContainText("not where the price will go");
});

test("News without figures does not show them as 0", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/news/summary*", (route) => route.fulfill({ status: 500, json: {} }));
  await page.route("**/api/agent-intel/briefings/latest*", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/news");
  await expect(page.getByTestId("news-pressure-card")).toContainText("Could not load the news figures");
  await expect(page.getByTestId("news-pressure-card")).not.toContainText(/\d+ events/);
  await expect(page.getByTestId("briefing-pending")).toContainText("could not be loaded");
});

test("The way to the chance of a big move fits on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 900 });
  await mockApi(page);
  await page.goto("/market");
  const steps = await page.getByTestId("spike-steps").boundingBox();
  expect(steps!.x + steps!.width).toBeLessThanOrEqual(375);
  await expect(page.locator(".stat-card", { hasText: "Brent Crude" })).toContainText("$90.72");
});

test("The futures curve comes right after the chance of a big move, and says so when prices are missing", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/forecast/futures-curve?symbol=CL*", (route) =>
    route.fulfill({ json: { ...CURVE, symbol: "CL=F", structure: "Unavailable", m1_m12_spread_usd: null, m1_m12_spread_pct: null, points: [] } })
  );
  await page.goto("/market");
  const curve = page.getByTestId("futures-curve");
  await expect(curve.locator(".recharts-line-curve")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("spike-outlook").locator("xpath=following-sibling::*[1]")).toHaveAttribute("data-testid", "futures-curve");
  await curve.getByRole("button", { name: "WTI" }).click();
  await expect(curve).toContainText("The futures prices are not available right now.");
  await expect(curve.locator(".recharts-line-curve")).toHaveCount(0);
});
