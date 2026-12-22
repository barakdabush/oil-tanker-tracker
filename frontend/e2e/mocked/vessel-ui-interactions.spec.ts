import { test, expect } from '@playwright/test';

test.describe('Mocked UI E2E (PR Guard)', () => {
  test('App loads and toggles "All" history cleanly', async ({ page }) => {
    // 1. Setup Network Mocks
    const searchUrls: string[] = [];
    await page.route('**/api/vessels*', async (route) => {
      const url = route.request().url();
      if (url.includes('search=')) {
        searchUrls.push(url);
      }
      await route.fulfill({ json: {
        vessels: [
           { mmsi: 555555, name: 'MOCKED_MMSI', last_seen: new Date().toISOString(), last_lat: 10.0, last_lon: 20.0, last_speed: 10.0 }
        ]
      }});
    });
    
    await page.route('**/api/ports*', route => route.fulfill({ json: { ports: [] } }));
    await page.route('**/api/chokepoints*', route => route.fulfill({ json: [] }));
    await page.route('**/api/satellite*', route => route.fulfill({ json: { detections: [] } }));
    const trailUrls: string[] = [];
    await page.route('**/api/vessels/*/trail*', route => {
      trailUrls.push(route.request().url());
      return route.fulfill({
        json: { positions: [{latitude: 10.0, longitude: 20.0}, {latitude: 11.0, longitude: 21.0}] }
      });
    });

    // 2. Execute UI flow
    await page.goto('/map');
    await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
    
    // Search deterministic mocked data (must pass seen_within_hours=0 so dark vessels are included)
    await page.getByPlaceholder('Search Ship by Name or MMSI...').fill('MOCKED');
    await page.locator('text=MOCKED_MMSI').click();
    expect(searchUrls.length).toBeGreaterThan(0);
    expect(searchUrls[0]).toContain('seen_within_hours=0');

    // Verify side panel & that "All" history is active by default with no max_points cap
    await expect(page.locator('h3:has-text("🚢 MOCKED_MMSI")')).toBeVisible();
    const allButton = page.getByRole('button', { name: 'All', exact: true });
    await expect(allButton).toHaveCSS('color', 'rgb(0, 255, 255)');
    await expect(page.locator('path.animated-dash-line-555555')).toBeAttached();
    expect(trailUrls.length).toBeGreaterThan(0);
    expect(trailUrls[0]).toContain('hours=0');
    expect(trailUrls[0]).not.toContain('max_points');
  });

  test('Clicking the trail shows recorded and estimated timestamps', async ({ page }) => {
    const times = ['2026-12-01T00:00:00Z', '2026-12-01T10:00:00Z'];
    await page.route('**/api/vessels*', route => route.fulfill({ json: {
      vessels: [{ mmsi: 555555, name: 'MOCKED_MMSI', last_seen: times[1], last_lat: 14.0, last_lon: 24.0, last_speed: 10.0 }]
    }}));
    await page.route('**/api/ports*', route => route.fulfill({ json: { ports: [] } }));
    await page.route('**/api/chokepoints*', route => route.fulfill({ json: [] }));
    await page.route('**/api/satellite*', route => route.fulfill({ json: { detections: [] } }));
    await page.route('**/api/vessels/*/trail*', route => route.fulfill({ json: { positions: [
      { latitude: 10.0, longitude: 20.0, time: times[0] },
      { latitude: 14.0, longitude: 24.0, time: times[1] },
    ] } }));

    await page.goto('/map');
    await page.getByPlaceholder('Search Ship by Name or MMSI...').fill('MOCKED');
    await page.locator('text=MOCKED_MMSI').click();
    const line = page.locator('path.animated-dash-line-555555');
    await expect(line).toBeAttached();

    // Real mouse clicks (not dispatched events), so anything covering the trail is caught.
    // `fraction` is measured on screen from the older fix (0) to the newer one (1). The whole
    // trail is framed first, and the click is retried while the map is still moving.
    const clickAlong = async (fraction: number) => {
      const pt = await page.evaluate((f) => {
        const map = (window as any).__vesselMarkersMap.get(555555).layer._map;
        map.fitBounds([[10, 20], [14, 24]], { padding: [80, 80], animate: false });
        const a = map.latLngToContainerPoint([10, 20]);
        const b = map.latLngToContainerPoint([14, 24]);
        const box = map.getContainer().getBoundingClientRect();
        return { x: box.left + a.x + f * (b.x - a.x), y: box.top + a.y + f * (b.y - a.y) };
      }, fraction);
      await page.mouse.click(pt.x, pt.y);
    };
    const popup = page.getByTestId('trail-timestamp-popup');

    await expect(async () => {
      await clickAlong(0.5);
      await expect(popup).toContainText('ESTIMATED', { timeout: 1000 });
      await expect(popup).toContainText('Interpolated between 00:00 – 10:00 UTC', { timeout: 1000 });
    }).toPass({ timeout: 20000 });

    await expect(async () => {
      await clickAlong(0);
      await expect(popup).toContainText('RECORDED AIS FIX', { timeout: 1000 });
      await expect(popup).toContainText('Dec 01, 2026 · 00:00 UTC', { timeout: 1000 });
    }).toPass({ timeout: 20000 });
  });
});
