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
    const url = route.request().url();
    lanesRequests.push(url);
    // Echo the requested window; longer windows see more ships
    const days = Number(new URL(url).searchParams.get('days') ?? 14);
    const tileLat = new URL(url).searchParams.get('tile_lat');
    if (tileLat !== null) {
      // Fine-grid tile: a thin lane along lat 25.0125 across the tile
      const lat0 = Number(tileLat);
      const lon0 = Number(new URL(url).searchParams.get('tile_lon'));
      const cells =
        lat0 === 25 && new URL(url).searchParams.get('tile_size') === '5'
          ? Array.from({ length: 200 }, (_, i) => ({ lat: 25.0, lon: +(lon0 + i * 0.025).toFixed(4), vessels: 9 }))
          : [];
      await route.fulfill({
        json: {
          generated_at: new Date().toISOString(), days, cell_deg: 0.025, min_vessels: 3,
          max_vessels: cells.length ? 9 : 0, p90_vessels: cells.length ? 9 : 0, truncated: false,
          tile: { lat: lat0, lon: lon0, size: 5 }, cells,
        },
      });
      return;
    }
    await route.fulfill({
      json: {
        generated_at: new Date().toISOString(),
        days,
        cell_deg: CELL,
        min_vessels: 3,
        max_vessels: 46 + days,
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
    await expect(page.getByTestId('paths-legend')).toContainText('busiest (60)');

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

  test('window picker switches between 7, 14 and 30 days and reuses grids already loaded', async ({ page }) => {
    const lanesRequests: string[] = [];
    await mockMapApis(page, lanesRequests);
    await page.goto('/map');
    await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });

    const btn = page.getByTestId('paths-toggle-btn');
    const legend = page.getByTestId('paths-legend');
    await btn.click();
    await expect(legend).toContainText('busiest (60)');
    await expect(page.getByTestId('paths-days-14')).toHaveAttribute('aria-pressed', 'true');

    await page.getByTestId('paths-days-30').click();
    await expect(page.getByTestId('paths-days-30')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('paths-days-14')).toHaveAttribute('aria-pressed', 'false');
    await expect(btn).toContainText('Paths (30d)');
    await expect(legend).toContainText('busiest (76)');
    expect(lanesRequests.at(-1)).toContain('days=30');

    await page.getByTestId('paths-days-7').click();
    await expect(btn).toContainText('Paths (7d)');
    await expect(legend).toContainText('busiest (53)');
    expect(lanesRequests.at(-1)).toContain('days=7');
    expect(lanesRequests).toHaveLength(3);

    // Back to a window already loaded: shown at once from the client cache
    await page.getByTestId('paths-days-30').click();
    await expect(legend).toContainText('busiest (76)');
    await expect(page.locator('.leaflet-traffic-lanes-pane-pane canvas')).toHaveCount(1);

    // The hover tooltip names the chosen window
    const box = (await page.locator('.leaflet-container').boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await expect(page.locator('.paths-tooltip')).toContainText('last 30 days');
  });

  test('zoomed in, the fine grid of the area on screen replaces the world grid', async ({ page }) => {
    const lanesRequests: string[] = [];
    await mockMapApis(page, lanesRequests);
    await page.goto('/map');
    const mapEl = page.locator('.leaflet-container');
    await expect(mapEl).toBeVisible({ timeout: 15000 });

    await page.getByTestId('paths-toggle-btn').click();
    const legend = page.getByTestId('paths-legend');
    await expect(legend).toContainText('busiest (60)');
    // World view: no tile requests
    expect(lanesRequests.filter((u) => u.includes('tile_lat'))).toHaveLength(0);

    for (let i = 0; i < 5; i++) {
      await mapEl.press('+'); // zoom 3 -> 8
      await page.waitForTimeout(350);
    }
    await expect(page.getByTestId('paths-legend-max')).toHaveText('busiest here (9)');
    const tileReqs = lanesRequests.filter((u) => u.includes('tile_lat'));
    // One level per zoom band on the way in: 20° tiles at z5, 10° at z6, 5° from z7
    for (const size of [20, 10, 5]) {
      expect(tileReqs.some((u) => u.includes(`tile_size=${size}&`))).toBe(true);
    }
    const fine = tileReqs.filter((u) => u.includes('tile_size=5&'));
    expect(fine.length).toBeLessThanOrEqual(12);
    expect(fine.some((u) => u.includes('tile_lat=25') && u.includes('tile_lon=45'))).toBe(true);
    expect(tileReqs.every((u) => u.includes('days=14'))).toBe(true);

    // The fine lane is drawn: hovering it reports its count
    const box = (await mapEl.boundingBox())!;
    // The map is centred on 25N; the lane is the cell just above it (~4.5 px tall at z8)
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2 - 2);
    await expect(page.locator('.paths-tooltip')).toContainText('9 vessels');

    // Zooming back out returns to the world grid without re-fetching it
    const worldReqs = lanesRequests.filter((u) => !u.includes('tile_lat')).length;
    for (let i = 0; i < 5; i++) {
      await mapEl.press('-');
      await page.waitForTimeout(350);
    }
    await expect(page.getByTestId('paths-legend-max')).toHaveText('busiest (60)');
    expect(lanesRequests.filter((u) => !u.includes('tile_lat'))).toHaveLength(worldReqs);
  });

  test('legend says so when the lanes endpoint fails', async ({ page }) => {
    await mockMapApis(page, []);
    await page.route('**/api/vessels/lanes*', (route) => route.fulfill({ status: 500, body: 'boom' }));
    await page.goto('/map');
    await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
    await page.getByTestId('paths-toggle-btn').click();
    await expect(page.getByTestId('paths-toggle-btn')).toContainText('unavailable');
    await expect(page.getByTestId('paths-legend-status')).toHaveText('Paths unavailable right now');
  });
});
