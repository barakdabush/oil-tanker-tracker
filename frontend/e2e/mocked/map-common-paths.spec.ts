import { test, expect } from '@playwright/test';

const CELL = 0.2;

/** A fake lane grid: a busy east-west corridor through the default map centre (25N 45E)
 *  and a quieter branch north of it. */
function laneCells() {
  const cells: { lat: number; lon: number; vessels: number }[] = [];
  for (let gy = 123; gy <= 126; gy++) {
    for (let gx = 200; gx <= 250; gx++) {
      cells.push({ lat: +(gy * CELL).toFixed(4), lon: +(gx * CELL).toFixed(4), vessels: 40 + (gx % 7) });
    }
  }
  for (let gy = 127; gy <= 150; gy++) {
    cells.push({ lat: +(gy * CELL).toFixed(4), lon: 46.0, vessels: 4 });
  }
  return cells;
}

async function mockMapApis(page: import('@playwright/test').Page, lanesRequests: string[]) {
  await page.route('**/api/vessels*', (route) => route.fulfill({ json: { vessels: [] } }));
  await page.route('**/api/vessels/lanes*', async (route) => {
    lanesRequests.push(route.request().url());
    await route.fulfill({
      json: {
        generated_at: new Date().toISOString(),
        days: 14,
        cell_deg: CELL,
        min_vessels: 3,
        max_vessels: 46,
        p90_vessels: 45,
        truncated: false,
        cells: laneCells(),
      },
    });
  });
  await page.route('**/api/ports*', (route) => route.fulfill({ json: { ports: [] } }));
  await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/alerts/sts-events*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/satellite*', (route) => route.fulfill({ json: { detections: [] } }));
}

test.describe('Map common vessel paths layer', () => {
  test('Paths button loads the lane grid, draws it, shows counts on hover and hides on toggle off', async ({ page }) => {
    const lanesRequests: string[] = [];
    await mockMapApis(page, lanesRequests);
    await page.goto('/map');

    const mapEl = page.locator('.leaflet-container');
    await expect(mapEl).toBeVisible({ timeout: 15000 });

    const btn = page.getByTestId('paths-toggle-btn');
    await expect(btn).toHaveAttribute('aria-pressed', 'false');
    // Not fetched until asked for
    expect(lanesRequests).toHaveLength(0);

    await btn.click();
    await expect(btn).toHaveAttribute('aria-pressed', 'true');
    await expect(btn).toContainText('Paths (14d)');
    expect(lanesRequests).toHaveLength(1);
    expect(lanesRequests[0]).toContain('days=14');

    const canvas = page.locator('.leaflet-traffic-lanes-pane-pane canvas');
    await expect(canvas).toHaveCount(1);
    await expect(page.getByTestId('paths-legend')).toContainText('busiest (46)');

    // The default view is centred on 25N 45E, inside the busy corridor
    const box = (await mapEl.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await expect(page.locator('.paths-tooltip')).toContainText('vessels');
    await expect(page.locator('.paths-tooltip')).toContainText('last 14 days');

    // Turning it off removes the drawing and the legend entry
    await btn.click();
    await expect(btn).toHaveAttribute('aria-pressed', 'false');
    await expect(canvas).toHaveCount(0);
    await expect(page.getByTestId('paths-legend')).toHaveCount(0);
  });
});
