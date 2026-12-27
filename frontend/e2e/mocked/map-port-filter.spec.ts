import { test, expect, type Page } from '@playwright/test';

const vessel = (mmsi: number, name: string, state: string, lat: number, lon: number) => ({
  mmsi, name, operational_state: state, last_lat: lat, last_lon: lon,
  last_speed: 0, last_seen: new Date().toISOString(),
});

test('Clicking a port shows only its vessels and its graph', async ({ page }) => {
  await page.route('**/api/vessels*', (route) =>
    route.fulfill({ json: { vessels: [vessel(1, 'ELSEWHERE', 'in_transit', 20, 40)] } }));
  await page.route('**/api/ports*', (route) => route.fulfill({
    json: { ports: [{ id: 42, name: 'Fujairah', country: 'UAE', region: 'Middle East', latitude: 25, longitude: 45 }] },
  }));
  await page.route('**/api/ports/42/overview', (route) => route.fulfill({
    json: {
      port_id: 42,
      name: 'Fujairah',
      inside: { value: 1, median: 4, pct_of_median: 25 },
      waiting: { value: 1, median: 2, pct_of_median: 50 },
      inbound: { value: 1, median: 2, pct_of_median: 50 },
      time_in_port_hours: { value: 30, median: 60, pct_of_median: 50, samples: 3 },
      wait_hours: { value: 25, median: 50, pct_of_median: 50, samples: 4 },
      daily: Array.from({ length: 30 }, (_, i) => ({
        date: new Date(Date.UTC(2026, 10, 1 + i)).toISOString().slice(0, 10),
        inside: 3.4 + (i % 3) * 10,
        waiting: 1 + (i % 4),
        inbound: i < 20 ? null : 2 + (i % 3),
        time_in_port_hours: 50 + (i % 5) * 6,
        wait_hours: i % 6 === 0 || i === 29 ? null : 35 + (i % 7) * 4,
        time_in_port_hours_7d: 66,
        wait_hours_7d: 45,
      })),
      vessels: [
        vessel(2, 'BERTHED', 'at_port', 25.1, 45.1),
        vessel(3, 'QUEUED', 'anchored_waiting', 25.2, 45.2),
        vessel(4, 'INBOUND', 'in_transit', 22, 50),
      ],
    },
  }));
  await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/alerts/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/satellite*', (route) => route.fulfill({ json: { detections: [] } }));
  await page.goto('/map');

  const legendButton = page.getByTestId('mobile-legend-btn');
  await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
  // Zoom so the viewport fetch runs (and keeps the port at the centre)
  await page.keyboard.press('+');
  await expect(legendButton).toContainText('1');

  // The port sits at the default map centre
  await page.locator('.leaflet-container').click();

  const graph = page.getByTestId('port-graph-panel');
  await expect(graph).toContainText('Fujairah');
  for (const metric of ['Inside', 'Waiting', 'Coming']) {
    await expect(graph).toContainText(metric);
  }
  // Everything is read against one "Normal" line, the ships now last
  await expect(graph.locator('svg text', { hasText: 'Now' })).toBeVisible();
  await expect(graph.locator('svg text', { hasText: 'Normal' })).toBeVisible();
  await expect(graph).toContainText('Normal: median of last 30 days');
  // Ships are an average over the day, and the last point is live
  await expect(graph).toContainText('Ships: average over the day (UTC), last point: now');
  await expect(graph).toContainText('Times only: average that day (none: last 7 days)');
  // The waiting line is thicker on a long-wait day than on a short one
  const widths = await graph.getByTestId('port-line-waiting').locator('polyline').evaluateAll(
    (lines) => lines.map((line) => Number(line.getAttribute('stroke-width'))),
  );
  expect(Math.max(...widths)).toBeGreaterThan(Math.min(...widths));
  // Hovering draws bars with each figure written on its own bar
  const plot = (await graph.locator('.recharts-wrapper').boundingBox())!;
  await page.mouse.move(plot.x + plot.width - 12, plot.y + plot.height / 2);
  const hoverBox = graph.locator('.port-graph-hover');
  await expect(hoverBox).toContainText('Now');
  await expect(hoverBox).toContainText('Wait time');
  // Today has no wait of its own, so the 7-day average stands in and says so
  await expect(hoverBox).toContainText('45.0h (7d avg)');
  // Clicking an earlier day gives that day's own wait (the second of 30, right of the 46px axis)
  await page.mouse.click(plot.x + 46 + (plot.width - 54) / 29, plot.y + plot.height / 2);
  await expect(hoverBox).toContainText('02 Nov');
  // Inside, time in port, waiting, wait time, coming
  await expect(hoverBox.locator('.port-graph-track em')).toHaveText(['13', '2.3d (56h)', '2', '39.0h', 'No data']);
  // No figures card on the map
  await expect(page.locator('.leaflet-popup')).toHaveCount(0);
  await expect(legendButton).toContainText('3');

  await graph.getByRole('button', { name: 'Close port' }).click();
  await expect(graph).toHaveCount(0);
  await expect(legendButton).toContainText('1');
});

/** Opens the map and the graph of a port with five days of data. */
async function openAugusta(page: Page, { coming = 9, normal = null }: { coming?: number | null; normal?: number | null } = {}) {
  const none = { value: 2, median: null, pct_of_median: null };
  await page.route('**/api/vessels*', (route) => route.fulfill({ json: { vessels: [] } }));
  await page.route('**/api/ports*', (route) => route.fulfill({
    json: { ports: [{ id: 28, name: 'Augusta', country: 'Italy', region: 'Mediterranean', latitude: 25, longitude: 45 }] },
  }));
  await page.route('**/api/ports/28/overview', (route) => route.fulfill({
    json: {
      port_id: 28,
      name: 'Augusta',
      inside: { ...none, median: normal },
      waiting: { ...none, median: normal },
      inbound: { ...none, value: coming },
      time_in_port_hours: { ...none, samples: 4 },
      wait_hours: { ...none, samples: 4 },
      daily: Array.from({ length: 31 }, (_, i) => {
        const tracked = i >= 26;
        return {
          date: new Date(Date.UTC(2026, 10, 22 + i)).toISOString().slice(0, 10),
          inside: tracked ? 8 + (i % 3) : null,
          waiting: tracked ? i % 3 : null,
          inbound: i === 30 ? coming : null,
          time_in_port_hours: tracked ? 10 + (i % 4) * 8 : null,
          wait_hours: tracked ? 0.5 : null,
          time_in_port_hours_7d: tracked ? 17 : null,
          wait_hours_7d: tracked ? 0.5 : null,
        };
      }),
      vessels: [],
    },
  }));
  await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/alerts/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/satellite*', (route) => route.fulfill({ json: { detections: [] } }));
  await page.goto('/map');
  await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
  await page.waitForTimeout(1500);
  await page.locator('.leaflet-container').click();
}

test.describe('On a phone', () => {
  test.use({ viewport: { width: 375, height: 667 } });

  test('The notes under the port graph fit and leave room for the graph', async ({ page }) => {
    await openAugusta(page);
    const graph = page.getByTestId('port-graph-panel');
    const notes = graph.locator('.port-graph-note span');
    await expect(notes).toHaveCount(3);
    for (const note of await notes.all()) {
      const box = (await note.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(375);
      // One line each
      expect(box.height).toBeLessThan(20);
    }
    const plot = (await graph.locator('.recharts-wrapper').boundingBox())!;
    expect(plot.height).toBeGreaterThan(80);
  });

  test('Coming shows the ships now while it has no line yet', async ({ page }) => {
    await openAugusta(page, { normal: 8 });
    const legend = page.getByTestId('port-graph-panel').locator('.port-graph-legend');
    await expect(legend).toContainText('Coming: 9 now, line after 7 days');
    const box = (await legend.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(375);
    expect(await legend.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  });
});

test('A port in its first week shows plain ship numbers', async ({ page }) => {
  await openAugusta(page);

  const graph = page.getByTestId('port-graph-panel');
  await expect(graph).toContainText('Normal: after 7 days of data');
  await expect(graph.getByTestId('port-line-inside').locator('polyline')).toHaveCount(5);
  // Coming has a single day so far: drawn as a dot
  await expect(graph.getByTestId('port-line-inbound').locator('circle')).toHaveCount(1);
  await expect(graph.locator('svg text', { hasText: 'Normal' })).toHaveCount(0);
});

test('A port without a destination code says that the ships on their way are unknown', async ({ page }) => {
  await openAugusta(page, { coming: null });
  const graph = page.getByTestId('port-graph-panel');
  await expect(graph.locator('.port-graph-legend')).toContainText('Coming: no data');
  await expect(graph.getByTestId('port-line-inbound').locator('circle, polyline')).toHaveCount(0);
});

test('A port where we hear no ships shows "No data" and not 0', async ({ page }) => {
  const unknown = { value: null, median: null, pct_of_median: null };
  const berths = { type: 'MultiPolygon', coordinates: [[[[44.9, 24.9], [45.1, 24.9], [45.1, 25.05], [44.9, 25.05], [44.9, 24.9]]]] };
  const port = { country: 'Nowhere', region: 'Middle East', latitude: 25, berth_boundary_geojson: berths };
  await page.route('**/api/vessels*', (route) => route.fulfill({ json: { vessels: [] } }));
  await page.route('**/api/ports*', (route) => route.fulfill({
    json: { ports: [{ ...port, id: 1, name: 'Unheard', longitude: 45, live_berthed_count: null, live_waiting_count: null }] },
  }));
  await page.route('**/api/ports/1/overview', (route) => route.fulfill({
    json: {
      port_id: 1, name: 'Unheard', inside: unknown, waiting: unknown, inbound: unknown,
      time_in_port_hours: { ...unknown, samples: 0 }, wait_hours: { ...unknown, samples: 0 },
      daily: Array.from({ length: 31 }, (_, i) => ({
        date: new Date(Date.UTC(2026, 10, 27 + i)).toISOString().slice(0, 10),
        inside: null, waiting: null, inbound: null, time_in_port_hours: null, wait_hours: null,
        time_in_port_hours_7d: null, wait_hours_7d: null,
      })),
      vessels: [],
    },
  }));
  await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/alerts/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/satellite*', (route) => route.fulfill({ json: { detections: [] } }));
  await page.goto('/map');
  await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });
  await page.waitForTimeout(1500);
  await page.locator('.leaflet-container').click();
  const graph = page.getByTestId('port-graph-panel');
  await expect(graph).toContainText('We hear no ships near this port');
  await expect(graph.locator('.port-graph-legend')).toContainText('Inside: no data');
  await expect(graph.locator('.port-graph-legend')).toContainText('Waiting: no data');
  await expect(graph.locator('.port-graph-legend')).toContainText('Coming: no data');
  await expect(graph).not.toContainText('after 7 days');
  // Zoomed in, the map shows the number of ships at the port itself
  const badge = page.locator('.port-berth-counter-icon');
  await expect(async () => {
    await page.keyboard.press('+');
    await expect(badge).toHaveText('No data', { timeout: 700 });
  }).toPass({ timeout: 15000 });
});
