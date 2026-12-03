import { test, expect } from '@playwright/test';

async function mockMobileMapApis(page: import('@playwright/test').Page) {
  await page.route('**/api/vessels*', async (route) => {
    const url = route.request().url();
    if (url.includes('/trail')) {
      await route.fulfill({
        json: {
          positions: [
            { time: new Date(Date.now() - 3600000).toISOString(), latitude: 25.0, longitude: 55.0, speed: 12.1 },
            { time: new Date().toISOString(), latitude: 25.4, longitude: 55.5, speed: 12.4 },
          ],
        },
      });
      return;
    }
    if (url.includes('/schedule')) {
      await route.fulfill({
        json: {
          mmsi: 555555,
          schedule_status: 'on_time',
          delay_hours: 0,
          resolved_destination_name: 'Fujairah',
          resolved_locode: 'AEFJR',
          reported_eta: new Date(Date.now() + 86400000).toISOString(),
          calculated_eta: new Date(Date.now() + 86400000).toISOString(),
          remaining_distance_nm: 140,
          assumed_speed_knots: 12.2,
        },
      });
      return;
    }
    await route.fulfill({
      json: {
        vessels: [
          {
            mmsi: 555555,
            name: 'MOBILE_TANKER_1',
            imo: 9876543,
            flag: 'PA',
            dwt: 300000,
            length: 330,
            beam: 60,
            draft: 18.5,
            operational_state: 'in_transit_laden',
            last_seen: new Date().toISOString(),
            last_lat: 25.4,
            last_lon: 55.5,
            last_speed: 12.4,
            last_course: 112,
          },
        ],
      },
    });
  });
  await page.route('**/api/ports*', (route) => route.fulfill({ json: { ports: [] } }));
  await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/alerts/sts-events*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/satellite*', (route) => route.fulfill({ json: { detections: [] } }));
}

test.describe('Live Map Mobile Layout', () => {
  test('uses full width with slide-over nav drawer, top chrome strip, legend popover, and resizable bottom detail dock', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 375, height: 812 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await context.newPage();
    await mockMobileMapApis(page);
    await page.goto('/map');

    const mapEl = page.locator('.leaflet-container');
    await expect(mapEl).toBeVisible({ timeout: 15000 });

    // 1. Map uses full 375px viewport width (left sidebar is off-canvas)
    const mapBox = await mapEl.boundingBox();
    expect(mapBox).not.toBeNull();
    expect(mapBox!.x).toBe(0);
    expect(mapBox!.width).toBe(375);

    const sidebar = page.getByTestId('app-sidebar');
    const closedSidebarBox = await sidebar.boundingBox();
    expect(closedSidebarBox).not.toBeNull();
    expect(closedSidebarBox!.x + closedSidebarBox!.width).toBeLessThanOrEqual(0);

    // 2. Slide-over nav drawer opens and closes cleanly
    await page.getByTestId('mobile-nav-toggle').tap();
    await expect(page.getByTestId('mobile-nav-backdrop')).toBeVisible();
    await expect(page.locator('#nav-dashboard')).toBeVisible();
    await page.getByTestId('mobile-nav-close').tap();
    await expect(page.getByTestId('mobile-nav-backdrop')).toBeHidden();

    // 3. Layer controls sit above the map and measure button is tappable inside viewport
    const measureBtn = page.getByTestId('measure-toggle-btn');
    await expect(measureBtn).toBeVisible();
    const measureBox = await measureBtn.boundingBox();
    expect(measureBox).not.toBeNull();
    expect(measureBox!.y + measureBox!.height).toBeLessThanOrEqual(mapBox!.y + 2);

    // 4. Legend popover toggles on mobile and stays inside viewport
    const legend = page.getByTestId('map-legend');
    await expect(legend).toBeHidden();
    await page.getByTestId('mobile-legend-btn').tap();
    await expect(legend).toBeVisible();
    const legendBox = await legend.boundingBox();
    expect(legendBox).not.toBeNull();
    expect(legendBox!.x).toBeGreaterThanOrEqual(0);
    expect(legendBox!.x + legendBox!.width).toBeLessThanOrEqual(375);
    await page.getByTestId('mobile-legend-btn').tap();
    await expect(legend).toBeHidden();

    // 5. Selecting a vessel splits the screen cleanly and dock resize cycles compact -> expanded -> peek
    await page.getByPlaceholder('Search Ship by Name or MMSI...').fill('MOBILE');
    await page.getByTestId('search-result-555555').tap();

    const dock = page.getByTestId('bottom-detail-dock');
    await expect(dock).toBeVisible();
    await expect(page.locator('h3:has-text("🚢 MOBILE_TANKER_1")')).toBeVisible();

    const compactDockBox = await dock.boundingBox();
    const mapWithDockBox = await mapEl.boundingBox();
    expect(compactDockBox).not.toBeNull();
    expect(mapWithDockBox).not.toBeNull();
    // Map sits above dock without overlap
    expect(mapWithDockBox!.y + mapWithDockBox!.height).toBeLessThanOrEqual(compactDockBox!.y + 2);
    expect(compactDockBox!.height).toBeGreaterThan(200);

    // Expand dock
    const resizeBtn = page.getByTestId('dock-resize-btn');
    await resizeBtn.tap();
    await page.waitForTimeout(250);
    const expandedDockBox = await dock.boundingBox();
    expect(expandedDockBox!.height).toBeGreaterThan(compactDockBox!.height);

    // Minimize to peek bar
    await resizeBtn.tap();
    await page.waitForTimeout(250);
    const peekDockBox = await dock.boundingBox();
    expect(peekDockBox!.height).toBeLessThan(80);

    // Restore to compact
    await resizeBtn.tap();
    await page.waitForTimeout(250);
    const restoredDockBox = await dock.boundingBox();
    expect(restoredDockBox!.height).toBeGreaterThan(200);

    await context.close();
  });
});
