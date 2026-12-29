import { test, expect, type Page } from "@playwright/test";

/** Moves after similar past events are history: they may not read as a forecast with a probability. */

const WINDOW_HOURS = { "4h": 4, "24h": 24, "3d": 72, "7d": 168 } as const;
const FORECAST_WORDS = /\bconf\b|confidence|predict|projected|expected|\bnext\b|accuracy|missed/i;

type Figures = { median: number; lowest: number; highest: number } | null;

function newsEvent(id: number, headline: string, eventCount: number, figures: Figures, actualPct: number | null) {
  const at = new Date(Date.now() - 86_400_000).toISOString();
  const horizons = Object.fromEntries(
    Object.keys(WINDOW_HOURS).map((horizon) => [
      horizon,
      {
        horizon,
        expected_return_pct: 9.99,
        range_low_pct: 8.88,
        range_high_pct: 11.11,
        confidence_pct: 77,
        directional_agreement_pct: 80,
        analog_count: eventCount,
        target_at: at,
        is_matured: actualPct != null,
        actual_return_pct: actualPct,
        history: {
          event_count: eventCount,
          event_day_count: eventCount,
          min_event_days: 6,
          median_pct: figures?.median ?? null,
          lowest_pct: figures?.lowest ?? null,
          highest_pct: figures?.highest ?? null,
        },
      },
    ])
  );
  return {
    id,
    headline,
    summary: null,
    event_type: "chokepoint_attack_blockade",
    event_type_label: "Chokepoint Attack / Blockade",
    chokepoints: ["Strait of Hormuz"],
    entities: [],
    primary_region: "Persian Gulf",
    first_seen_at: at,
    market_aligned_at: at,
    article_count: 2,
    distinct_sources: 2,
    max_source_tier: 1,
    novelty_score: 0.8,
    effective_direction: 0.8,
    effective_severity: 0.8,
    prior_rank_score: 76,
    learned_impact_score: null,
    llm_enriched: false,
    llm_confidence: null,
    llm_estimated_mbpd: null,
    llm_rationale: null,
    brent_impact: null,
    wti_impact: null,
    prediction: {
      symbol: "BZ=F",
      peak_horizon: "7d",
      direction: "bullish",
      expected_return_pct: 9.99,
      range_low_pct: 8.88,
      range_high_pct: 11.11,
      confidence_pct: 77,
      analog_count: eventCount,
      avg_similarity: 0.48,
      similarity_mode: "hybrid",
      narrative: "Brent is projected +9.99% over the next 7d.",
      anchored_at: at,
      price_t0: 80,
      horizons,
      analogs: [],
    },
    articles: [],
  };
}

const EVENTS = [
  newsEvent(1, "Three tankers explode in the Strait of Hormuz", 7, { median: 1.2, lowest: -2.1, highest: 3.4 }, null),
  newsEvent(2, "Pipeline reopens after repairs in Iraq", 5, null, null),
  newsEvent(3, "Producers agree to raise their output", 12, { median: -0.8, lowest: -12.4, highest: 4.6 }, 0),
];

async function mockNews(page: Page) {
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/news/events*", (route) => route.fulfill({ json: EVENTS }));
}

for (const width of [375, 1280]) {
  for (const path of ["/", "/news"]) {
    test(`${path} at ${width} px shows what happened after similar events, not a forecast`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await mockNews(page);
      await page.goto(path);

      const histories = page.getByTestId("similar-events-history");
      await expect(histories).toHaveCount(EVENTS.length);
      await expect(histories.nth(0)).toContainText("After 7 similar events:");
      await expect(histories.nth(0)).toContainText("Brent median +1.2% in 3 days");
      await expect(histories.nth(0)).toContainText("From −2.1% to +3.4%");
      await expect(histories.nth(1)).toHaveText("Too few similar events");
      await expect(histories.nth(2)).toContainText("This time: 0.0%");

      for (const text of await histories.allInnerTexts()) expect(text).not.toMatch(FORECAST_WORDS);
      const body = page.locator("body");
      await expect(body).not.toContainText(/% conf\b/);
      await expect(body).not.toContainText("9.99%");
      await expect(body).not.toContainText(/Predicted Oil Impact|Past \d+d Accuracy|projected/);

      for (const box of await histories.all()) {
        const { overflow, right } = await box.evaluate((el) => ({
          overflow: el.scrollWidth - el.clientWidth,
          right: el.getBoundingClientRect().right,
        }));
        expect(overflow).toBeLessThanOrEqual(0);
        expect(right).toBeLessThanOrEqual(width);
      }
      await histories.nth(1).scrollIntoViewIfNeeded();
      await page.screenshot({ path: testInfo.outputPath("news.png"), fullPage: true });
    });
  }
}

test("News details compare each window with this event, without a grade", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 375, height: 900 });
  await mockNews(page);
  await page.goto("/news");

  await page.getByRole("button", { name: /View similar events/ }).nth(2).click();
  const table = page.getByTestId("similar-events-table");
  await expect(table.getByRole("row", { name: /3 days/ })).toContainText("−0.8%");
  await expect(table.getByRole("row", { name: /3 days/ })).toContainText("−12.4% to +4.6%");
  await expect(table.getByRole("row", { name: /3 days/ })).toContainText(/4\.6%\s*0\.0%/);
  await expect(table).not.toContainText(FORECAST_WORDS);
  const hiddenWidth = await table.locator("div", { has: page.locator("table") }).evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(hiddenWidth).toBeLessThanOrEqual(0);
  await table.screenshot({ path: testInfo.outputPath("table.png") });

  await page.getByRole("button", { name: /Brent after similar events/ }).nth(2).click();
  const popover = page.getByRole("dialog");
  await expect(popover).toContainText("This is history, not a forecast");
  await expect(popover).toContainText("Brent moved 0.0% in the 3 days after this event.");
  await page.screenshot({ path: testInfo.outputPath("popover.png") });
});
