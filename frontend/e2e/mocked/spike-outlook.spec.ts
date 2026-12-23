import { test, expect, type Page } from '@playwright/test';

const backtest = {
  n: 500,
  start: '2025-01-02',
  end: '2026-12-18',
  big_move_rate_pct: 21.4,
  brier: { climatology: 0.168, stage1: 0.152, stage2: 0.149 },
  skill_pct: { stage1: 9.5, stage2: 11.3 },
  auc: { stage1: 0.64, stage2: 0.66 },
  skill_z: { stage1: 2.4, stage2: 2.9 },
  calibration: {
    stage1: [
      { bin: '0–10%', n: 40, mean_forecast_pct: 8.1, observed_pct: 9.0 },
      { bin: '10–20%', n: 220, mean_forecast_pct: 15.2, observed_pct: 16.4 },
      { bin: '20–30%', n: 150, mean_forecast_pct: 24.0, observed_pct: 23.1 },
      { bin: '30–40%', n: 60, mean_forecast_pct: 34.0, observed_pct: 38.3 },
      { bin: '50–100%', n: 30, mean_forecast_pct: 58.0, observed_pct: 53.3 },
    ],
    stage2: [
      { bin: '0–10%', n: 42, mean_forecast_pct: 8.0, observed_pct: 7.1 },
      { bin: '10–20%', n: 214, mean_forecast_pct: 15.0, observed_pct: 15.4 },
      { bin: '20–30%', n: 150, mean_forecast_pct: 24.2, observed_pct: 25.3 },
      { bin: '30–40%', n: 62, mean_forecast_pct: 34.1, observed_pct: 35.5 },
      { bin: '50–100%', n: 32, mean_forecast_pct: 60.0, observed_pct: 59.4 },
    ],
  },
  feature_usage: [{ feature: 'monday_gap', label: 'Monday (weekend news gap)', share_pct: 64 }],
};

const outlook = {
  symbol: 'BZ=F',
  headline_model: 'stage2',
  latest: {
    as_of_date: '2026-12-18',
    target_date: '2026-12-21',
    threshold_pct: 2.31,
    probabilities_pct: { climatology: 20.4, stage1: 27.6, stage2: 32.1 },
    headline_model: 'stage2',
    inputs: { last_move_pct: 2.9, avg_move_5d_pct: 2.4, avg_move_20d_pct: 1.9, ovx: 41.2 },
    adjustments: [{ feature: 'monday_gap', label: 'Monday (weekend news gap)', value: 1, delta_pp: 4.5 }],
    logged_at: '2026-12-21T02:05:00+00:00',
    realized_move_pct: null,
    outcome: null,
  },
  backtest,
  live: { n: 0, recent: [], pending: 1 },
  log_window_london: '00:05–00:55',
};

async function mockMarket(page: Page, body: unknown) {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  pageErrors.set(page, errors);
  await page.route('**/api/global-oil-features/snapshots*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/forecast/spike-outlook*', (route) => route.fulfill({ json: body }));
}

const pageErrors = new WeakMap<Page, string[]>();

test.afterEach(async ({ page }) => {
  // Let charts finish mounting, then fail on any client-side crash.
  await page.waitForTimeout(500);
  expect(pageErrors.get(page) ?? []).toEqual([]);
});

test.describe('Big-move outlook on the Market page', () => {
  test('shows the probability, how it was built, and both scorecard charts', async ({ page }) => {
    await mockMarket(page, outlook);
    await page.goto('/market');
    const card = page.getByTestId('spike-outlook');
    await expect(card.getByTestId('spike-probability')).toHaveText('32%');
    await expect(card).toContainText('Chance of a big move on Mon, Dec 21');
    await expect(card).toContainText('±2.3% or more');
    const steps = card.getByTestId('spike-steps');
    await expect(steps).toContainText('1. Usual rate');
    await expect(steps).toContainText('20%');
    await expect(steps).toContainText('2. After recent swings');
    await expect(steps).toContainText('28%');
    await expect(card.getByTestId('spike-adjustment')).toContainText('+4.5 pts');
    await expect(card.getByTestId('spike-skill-chart').locator('.recharts-surface')).toBeVisible();
    await expect(card.getByTestId('spike-calibration-chart').locator('.recharts-surface')).toBeVisible();
    await expect(card.getByTestId('spike-live-record')).toContainText('scored after Mon, Dec 21 closes');
    await expect(card.getByTestId('spike-signal-usage')).toContainText('Monday (weekend news gap) (64% of sessions)');
    await expect(card.getByTestId('spike-signal-usage')).toContainText('Jan 2, 2025 to Dec 18, 2026');
    await expect(card.getByTestId('spike-quality')).toContainText('above a calm one 66% of the time');
    await expect(card.getByTestId('spike-quality')).toContainText('unlikely to be luck');
    await expect(card).toContainText('logged before Brent opens');
    // A signal was used, so both bars show.
    await expect(card.getByTestId('spike-skill-chart').locator('.recharts-bar-rectangle')).toHaveCount(2);
  });

  test('says plainly when no signal earned a place, and shows a settled result', async ({ page }) => {
    const plain = {
      ...outlook,
      headline_model: 'stage1',
      latest: {
        ...outlook.latest,
        headline_model: 'stage1',
        probabilities_pct: { climatology: 20.4, stage1: 27.6, stage2: 27.6 },
        adjustments: [],
        realized_move_pct: 3.4,
        outcome: true,
      },
      backtest: { ...backtest, feature_usage: [], skill_z: { stage1: 1.1, stage2: 1.1 } },
      live: {
        n: 12, start: '2026-12-03', end: '2026-12-18', big_move_rate_pct: 25,
        brier: { climatology: 0.19, stage1: 0.18, stage2: 0.18 }, skill_pct: { stage1: 5.3, stage2: 5.3 },
        calibration: { stage1: [], stage2: [] }, recent: [], pending: 0,
      },
    };
    await mockMarket(page, plain);
    await page.goto('/market');
    const card = page.getByTestId('spike-outlook');
    await expect(card.getByTestId('spike-probability')).toHaveText('28%');
    await expect(card.getByTestId('spike-no-adjustment')).toContainText('has earned a place yet');
    await expect(card.getByTestId('spike-result')).toContainText('moved 3.4%: a big move.');
    await expect(card.getByTestId('spike-live-record')).toContainText('12 forecasts scored since Thu, Dec 3, +5.3% vs the usual rate');
    await expect(card.getByTestId('spike-signal-usage')).toContainText('No AIS, news or calendar signal earned a place');
    await expect(card.getByTestId('spike-quality')).toContainText('could still be luck');
    // No signal was ever used: stage 2 is stage 1, so only one bar.
    await expect(card.getByTestId('spike-skill-chart').locator('.recharts-bar-rectangle')).toHaveCount(1);
  });

  test('explains when the first forecast will appear', async ({ page }) => {
    await mockMarket(page, { ...outlook, latest: null, backtest: { n: 0, feature_usage: [] }, live: { n: 0, recent: [], pending: 0 } });
    await page.goto('/market');
    await expect(page.getByTestId('spike-warming')).toContainText('00:05–00:55 London time, before Brent opens at 01:00');
  });
});
