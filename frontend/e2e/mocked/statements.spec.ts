import { test, expect } from '@playwright/test';

const trump = { slug: 'donald-trump', name: 'Donald Trump', actor_type: 'person' };
const iran = { slug: 'iran', name: 'Iran', actor_type: 'state' };

const threat = {
  id: 1,
  speaker: trump,
  target: iran,
  said_at: '2026-12-14T11:00:00Z',
  quote: 'Trump threatens Iran with strikes over Hormuz',
  context: 'Oil jumps as Trump threatens Iran with strikes over Hormuz - Reuters',
  is_direct_quote: false,
  verb: 'threatens',
  topic: 'shipping',
  stance: -0.88,
  confidence: 0.65,
  extraction_method: 'rule',
  source_name: 'Reuters',
  source_url: 'https://example.com/1',
  mention_count: 3,
};
const deal = {
  ...threat,
  id: 2,
  said_at: '2026-12-16T13:00:00Z',
  quote: 'Trump says Iran deal is close, praises constructive talks',
  verb: 'says',
  topic: 'diplomacy',
  stance: 1.0,
  mention_count: 1,
};

test.describe('Mocked Statements UI E2E', () => {
  test('shows who-said-what, the stance flip, and filters by speaker/target', async ({ page }) => {
    const listRequests: string[] = [];

    await page.route('**/api/statements/actors*', (route) =>
      route.fulfill({
        json: [
          { ...trump, country: 'United States', role: 'President', statements_made: 2, statements_about: 0, last_statement_at: deal.said_at },
          { ...iran, country: 'Iran', role: null, statements_made: 0, statements_about: 2, last_statement_at: null },
        ],
      }),
    );
    await page.route('**/api/statements/summary*', (route) =>
      route.fulfill({
        json: {
          days: 30,
          total: 2,
          last_24h: 1,
          pending_articles: 0,
          anomalies: 1,
          top_speakers: [{ actor: trump, count: 2, avg_stance: 0.06 }],
          top_targets: [{ actor: iran, count: 2, avg_stance: 0.06 }],
          top_pairs: [{ speaker: trump, target: iran, count: 2, avg_stance: 0.06 }],
          topics: [{ topic: 'shipping', count: 1 }, { topic: 'diplomacy', count: 1 }],
        },
      }),
    );
    await page.route('**/api/statements/anomalies*', (route) =>
      route.fulfill({
        json: [
          {
            kind: 'stance_flip',
            speaker: trump,
            target: iran,
            detected_at: deal.said_at,
            severity: 0.85,
            description: 'Turned from hostile (-0.88) to conciliatory (+1.00) within 2d',
            topic: 'diplomacy',
            stance_delta: 1.88,
            before: threat,
            after: deal,
            statement_count: 2,
          },
        ],
      }),
    );
    await page.route(/\/api\/statements(\?|$)/, (route) => {
      listRequests.push(route.request().url());
      return route.fulfill({ json: { total: 2, items: [deal, threat] } });
    });

    await page.goto('/statements');

    await expect(page.getByRole('heading', { name: /Statements/ }).first()).toBeVisible();
    await expect(page.getByTestId('kpi-statements')).toHaveText('2');
    await expect(page.getByTestId('statement-row')).toHaveCount(2);
    await expect(page.getByTestId('statements-total')).toContainText('2 total');

    const anomaly = page.getByTestId('statement-anomaly');
    await expect(anomaly).toHaveCount(1);
    await expect(anomaly).toContainText('Stance flip');
    await expect(anomaly).toContainText('Trump threatens Iran with strikes over Hormuz');
    await expect(anomaly).toContainText('Trump says Iran deal is close');

    // "Show full history" focuses the speaker → target pair.
    await anomaly.getByRole('button', { name: 'Show full history' }).click();
    await expect(page.getByLabel('Speaker', { exact: true })).toHaveValue('donald-trump');
    await expect(page.getByLabel('Target', { exact: true })).toHaveValue('iran');
    await expect
      .poll(() => listRequests.some((u) => u.includes('speaker=donald-trump') && u.includes('target=iran')))
      .toBe(true);

    // Swap asks the reverse question: what did Iran say about Trump?
    await page.getByRole('button', { name: 'Swap speaker and target' }).click();
    await expect(page.getByLabel('Speaker', { exact: true })).toHaveValue('iran');
    await expect(page.getByLabel('Target', { exact: true })).toHaveValue('donald-trump');
  });
});
