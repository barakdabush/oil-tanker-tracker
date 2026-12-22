import { test, expect } from '@playwright/test';

test('The Open Waters layer fills the areas we ask for', async ({ page }) => {
  await page.route('**/api/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/vessels*', (route) => route.fulfill({ json: { vessels: [] } }));
  await page.route('**/api/system/openwaters-boxes', (route) =>
    route.fulfill({ json: [[20, 40, 30, 50], [0, 100, 5, 105]] }));
  await page.goto('/map');
  await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
  const areas = page.locator('.leaflet-overlay-pane path[stroke="#22d3ee"]');
  await expect(areas).toHaveCount(0);

  await page.getByTestId('openwaters-toggle-btn').click();
  await expect(areas).toHaveCount(2);
  await page.getByTestId('openwaters-toggle-btn').click();
  await expect(areas).toHaveCount(0);
});
