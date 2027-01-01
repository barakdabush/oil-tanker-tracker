import { test, expect, type Page } from '@playwright/test';

const SOLID_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');
const BLANK_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg==', 'base64');

const daysAgo = (days: number) => new Date(Date.now() - days * 86400_000).toISOString();
const PASSES = [
  { product_id: 'S1_OLD', mission: 'sentinel-1', satellite: 'S1C', acquired_at: daysAgo(20), cloud_cover: null },
  { product_id: 'S1_NEW', mission: 'sentinel-1', satellite: 'S1D', acquired_at: daysAgo(4), cloud_cover: null },
  { product_id: 'S2_NEW', mission: 'sentinel-2', satellite: 'S2A', acquired_at: daysAgo(2), cloud_cover: 43 },
];
const report = (lat: number, lon: number) => ({ time: daysAgo(4), lat, lon });
const SHIPS = [
  { mmsi: 1, name: 'AT ANCHOR', lat: 25, lon: 45, certainty: 'still', minutes_to_nearest_report: 3, before: report(25, 45), after: report(25, 45) },
  { mmsi: 2, name: 'SAILING', lat: 25.01, lon: 45.01, certainty: 'moving', minutes_to_nearest_report: 9, before: report(25, 45), after: report(25.03, 45.03) },
];

async function openMap(page: Page, answers: { passes?: object; ships?: object[]; image?: { status?: number; body?: Buffer } } = {}) {
  await page.route('**/api/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/vessels*', (route) => route.fulfill({
    json: { vessels: [{ mmsi: 9, name: 'NOW', last_lat: 20, last_lon: 40, last_speed: 0, last_seen: new Date().toISOString() }] },
  }));
  await page.route('**/api/ports*', (route) => route.fulfill({
    json: { ports: [{ id: 42, name: 'Fujairah', country: 'UAE', region: 'Middle East', latitude: 25, longitude: 45 }] },
  }));
  await page.route('**/api/ports/42/overview', (route) => route.fulfill({ status: 500, json: {} }));
  await page.route('**/api/satellite/area/passes*', (route) => route.fulfill({
    json: {
      lat: 25, lon: 45, bounds: [24.955, 44.95, 25.045, 45.05], searched_from: daysAgo(30), searched_until: daysAgo(0),
      passes: PASSES, imagery_available: true, imagery_unavailable_reason: null, catalog_error: null, ...answers.passes,
    },
  }));
  await page.route('**/api/satellite/area/ships*', (route) => route.fulfill({ json: { ships: answers.ships ?? SHIPS } }));
  await page.route('**/api/satellite/area/image*', (route) => route.fulfill({
    status: answers.image?.status ?? 200, contentType: 'image/png', body: answers.image?.body ?? SOLID_PNG,
  }));
  await page.goto('/map');
  await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
}

async function chooseSpot(page: Page) {
  await page.getByTestId('satellite-compare-btn').click();
  await expect(page.getByTestId('satellite-compare-bar')).toContainText('Tap a place on the map');
  await page.locator('.leaflet-container').click();
}

const picture = (page: Page) => page.locator('img.leaflet-image-layer[src^="blob:"]');

test('Choosing a spot shows its newest radar image with our ships of that moment', async ({ page }) => {
  await openMap(page);
  const asked: string[] = [];
  page.on('request', (request) => request.url().includes('/area/') && asked.push(request.url()));
  await chooseSpot(page);

  const bar = page.getByTestId('satellite-compare-bar');
  await expect(bar).toContainText('Radar image');
  await expect(picture(page)).toBeVisible();
  await expect(page.locator('.satellite-ship-ring')).toHaveCount(2);
  await expect(page.getByTestId('satellite-ships')).toContainText('1 lying still');
  await expect(page.getByTestId('satellite-ships')).toContainText('1 moving');
  // The ships of now would be read as ships in the image
  await expect(page.getByTestId('map-legend')).toHaveCount(0);

  // The port dot at the clicked place does not open its own panel
  await expect(page.getByTestId('port-graph-panel')).toHaveCount(0);

  await bar.getByRole('button', { name: 'Later image' }).click();
  await expect(bar).toContainText('43% cloud in the region');
  await expect(bar.getByRole('button', { name: 'Later image' })).toBeDisabled();
  await page.getByTestId('satellite-pass-dot').first().click();
  await expect(bar.getByRole('button', { name: 'Earlier image' })).toBeDisabled();
  const shipTimes = asked.filter((url) => url.includes('/ships')).map((url) => new URL(url).searchParams.get('acquired_at'));
  expect(new Set(shipTimes)).toEqual(new Set([1, 2, 0].map((i) => PASSES[i].acquired_at)));

  await bar.getByRole('button', { name: 'Close satellite images' }).click();
  await expect(bar).toHaveCount(0);
  await expect(picture(page)).toHaveCount(0);
  await expect(page.getByTestId('map-legend')).toHaveCount(1);
});

test('A port opens its satellite images directly', async ({ page }) => {
  await openMap(page);
  await page.locator('.leaflet-container').click();
  await page.getByRole('button', { name: 'Satellite images' }).click();
  await expect(picture(page)).toBeVisible();
  await expect(page.getByTestId('port-graph-panel')).toHaveCount(0);
});

test('Missing data is never shown as an empty sea', async ({ page }) => {
  await openMap(page, { ships: [], image: { body: BLANK_PNG } });
  await chooseSpot(page);
  await expect(page.getByTestId('satellite-picture-note')).toContainText('no image of this spot');
  await expect(page.getByTestId('satellite-ships')).toContainText('Ships may still have been here');
});

test('The daily limit and a failed search are explained', async ({ page }) => {
  await openMap(page, { image: { status: 429, body: Buffer.from('{"detail":"No more new satellite images this month."}') } });
  await chooseSpot(page);
  await expect(page.getByTestId('satellite-picture-note')).toContainText('images this month. This saves our Copernicus quota');
  await expect(page.locator('.satellite-ship-ring')).toHaveCount(2);

  await page.route('**/api/satellite/area/passes*', (route) => route.fulfill({ status: 500, json: {} }));
  await page.getByRole('button', { name: 'Other place' }).click();
  await page.locator('.leaflet-container').click({ position: { x: 500, y: 200 } });
  await expect(page.getByTestId('satellite-compare-bar')).toContainText('Could not search');
});

test('It fits on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 667 });
  await openMap(page);
  await chooseSpot(page);
  await expect(picture(page)).toBeVisible();
  const bar = (await page.getByTestId('satellite-compare-bar').boundingBox())!;
  expect(bar.x).toBeGreaterThanOrEqual(0);
  expect(bar.x + bar.width).toBeLessThanOrEqual(375);
  await page.getByRole('button', { name: 'Earlier image' }).click();
});
