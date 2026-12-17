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
  sentiment: -0.91,
  sentiment_label: 'negative',
  sense_method: 'rules',
  narrative: 'threat',
  language: 'en',
  domains: ['oil_geopolitics'],
  channel_key: 'oil_news_pipeline',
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
  sentiment: 0.84,
  sentiment_label: 'positive',
  sense_method: 'dictabert-sentiment',
  narrative: 'praise',
  mention_count: 1,
};
const narratives = [
  { key: 'threat', label: 'Threat' },
  { key: 'praise', label: 'Praise / support' },
  { key: 'statement', label: 'Statement' },
];

test.describe('Mocked Statements UI E2E', () => {
  test('shows who-said-what, the stance flip, and filters by speaker/target', async ({ page }) => {
    const listRequests: string[] = [];

    await page.route('**/api/statements/domains*', (route) =>
      route.fulfill({
        json: [
          { key: 'israel_politics', name: 'Israeli politics', description: '', actor_count: 47, topics: ['coalition', 'elections', 'general'], statement_count: 7, channel_count: 5 },
          { key: 'oil_geopolitics', name: 'Oil & geopolitics', description: '', actor_count: 71, topics: ['shipping', 'diplomacy', 'general'], narratives, statement_count: 2, channel_count: 1 },
        ],
      }),
    );
    await page.route('**/api/statements/channels*', (route) =>
      route.fulfill({
        json: [
          { key: 'oil_news_pipeline', name: 'Oil & maritime news', kind: 'news_pipeline', language: 'en', domains: ['oil_geopolitics'], enabled: true, in_config: true, last_fetched_at: '2026-12-17T10:00:00Z', last_status: 'ok', last_error: null, last_item_count: 2, items_total: 2, statement_count: 2 },
          { key: 'ynet_he', name: 'ynet (עברית)', kind: 'rss', language: 'he', domains: ['israel_politics'], enabled: true, in_config: true, last_fetched_at: '2026-12-17T10:00:00Z', last_status: 'error', last_error: 'HTTPStatusError: 404 Not Found', last_item_count: 0, items_total: 0, statement_count: 0 },
        ],
      }),
    );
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
          narratives: [
            { narrative: 'threat', label: 'Threat', count: 1, avg_sentiment: -0.91 },
            { narrative: 'praise', label: 'Praise / support', count: 1, avg_sentiment: 0.84 },
          ],
          sentiments: [{ label: 'negative', count: 1 }, { label: 'positive', count: 1 }],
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

    // Each statement shows what it does (narrative) and the tone of its sentence.
    const threatRow = page.getByTestId('statement-row').filter({ hasText: 'Trump threatens Iran' });
    await expect(threatRow.getByTestId('narrative-badge')).toHaveText('Threat');
    await expect(threatRow.getByTestId('sense-chip')).toContainText('Negative');
    const dealRow = page.getByTestId('statement-row').filter({ hasText: 'Iran deal is close' });
    await expect(dealRow.getByTestId('narrative-badge')).toHaveText('Praise / support');
    await expect(dealRow.getByTestId('sense-chip')).toHaveAttribute('title', /model dictabert-sentiment/);

    // Narrative chips and the sentiment filter narrow the list.
    const panel = page.getByTestId('narratives-panel');
    await expect(panel).toContainText('1 negative · 1 positive');
    await panel.getByRole('button', { name: /Threat/ }).click();
    await expect(page.getByLabel('Narrative')).toHaveValue('threat');
    await expect.poll(() => listRequests.some((u) => u.includes('narrative=threat'))).toBe(true);
    await page.getByLabel('Sentiment').selectOption('negative');
    await expect.poll(() => listRequests.some((u) => u.includes('narrative=threat') && u.includes('sentiment=negative'))).toBe(true);
    await page.getByLabel('Narrative').selectOption('');
    await page.getByLabel('Sentiment').selectOption('');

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

    // Channel health: a broken feed shows its error.
    await expect(page.getByTestId('statement-channel')).toHaveCount(2);
    await expect(page.getByTestId('statement-channel').filter({ hasText: 'ynet' })).toContainText('404 Not Found');

    // Switching domain scopes the queries and resets the who/about filters.
    await page.getByRole('tab', { name: /Israeli politics/ }).click();
    await expect(page.getByRole('tab', { name: /Israeli politics/ })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByLabel('Speaker', { exact: true })).toHaveValue('');
    await expect.poll(() => listRequests.some((u) => u.includes('domain=israel_politics'))).toBe(true);
    await expect(page.getByLabel('Topic')).toContainText('coalition');

    // Past years: a From/To range replaces the day buttons (for the GDELT history import).
    await page.getByLabel('From date').fill('2021-05-01');
    await page.getByLabel('To date').fill('2021-05-31');
    await expect
      .poll(() => listRequests.some((u) => u.includes('start=2021-05-01') && u.includes('end=2021-05-31') && !u.includes('days=')))
      .toBe(true);
    await expect(page.getByText('Statements (2021-05-01 – 2021-05-31)')).toBeVisible();
    await page.getByRole('button', { name: '5y' }).click();
    await expect.poll(() => listRequests[listRequests.length - 1]).toContain('days=1825');
  });

  test('people found by title wait for approval, then appear', async ({ page }) => {
    const candidate = {
      id: 38, domain: 'israel_politics', name: 'עמיחי שיקלי', surname: 'שיקלי',
      name_variants: { 'שיקלי': 5, 'עמיחי שיקלי': 4 }, titles: { 'ח"כ': 9 }, sightings: 9, status: 'pending',
      first_seen_at: '2021-05-05T10:00:00Z', last_seen_at: '2021-05-26T19:15:00Z', decided_at: null, actor: null,
      examples: [{ title: 'ח"כ שיקלי: אצביע נגד ממשלה עם לפיד והשמאל', url: 'https://example.com/c1', source_name: 'maariv.co.il', published_at: '2021-05-05T10:00:00Z' }],
    };
    let approved: any = null;
    let declinedId: number | null = null;
    const empty = (route: any, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    await page.route('**/api/statements/domains*', (r) => empty(r, []));
    await page.route('**/api/statements/channels*', (r) => empty(r, []));
    await page.route('**/api/statements/actors*', (r) => empty(r, []));
    await page.route('**/api/statements/summary*', (r) => empty(r, { domain: null, days: 30, total: 0, last_24h: 0, pending_articles: 0, anomalies: 0, top_speakers: [], top_targets: [], top_pairs: [], topics: [] }));
    await page.route('**/api/statements/anomalies*', (r) => empty(r, []));
    await page.route(/\/api\/statements(\?|$)/, (r) => empty(r, { total: 0, items: [] }));
    await page.route(/\/api\/statements\/candidates/, async (route) => {
      const url = route.request().url();
      if (url.includes('/approve')) {
        approved = route.request().postDataJSON();
        return empty(route, { candidate: { ...candidate, status: 'approved' }, articles_reread: 9, statements: 6 });
      }
      if (url.includes('/decline')) {
        declinedId = Number(url.split('/candidates/')[1].split('/')[0]);
        return empty(route, { ...candidate, id: 41, status: 'declined', examples: [] });
      }
      const junk = { ...candidate, id: 41, name: 'השר הגרוע', surname: 'הגרוע', sightings: 2, name_variants: { 'השר הגרוע': 2 } };
      return empty(route, [...(approved ? [] : [candidate]), ...(declinedId ? [] : [junk])]);
    });

    await page.goto('/statements');
    const panel = page.getByTestId('candidates-panel');
    await expect(panel).toBeVisible();
    await expect(page.getByTestId('statement-candidate')).toHaveCount(2);
    await expect(panel).toContainText('שיקלי (5)');

    // Decline the junk one: it leaves the list.
    await page.getByTestId('statement-candidate').filter({ has: page.getByLabel('Hebrew name for השר הגרוע') }).getByRole('button', { name: /Decline/ }).click();
    await expect.poll(() => declinedId).toBe(41);
    await expect(page.getByTestId('statement-candidate')).toHaveCount(1);

    // Approve with an English name: the request carries both names, the result is reported.
    await page.getByLabel('English name for עמיחי שיקלי (optional)').fill('Amichai Chikli');
    await page.getByRole('button', { name: /Approve/ }).click();
    await expect.poll(() => approved).toEqual({ name: 'עמיחי שיקלי', name_en: 'Amichai Chikli' });
    await expect(panel.getByRole('status')).toContainText('Added Amichai Chikli: 6 statements from 9 articles');
    await expect(page.getByTestId('statement-candidate')).toHaveCount(0);
  });
});
