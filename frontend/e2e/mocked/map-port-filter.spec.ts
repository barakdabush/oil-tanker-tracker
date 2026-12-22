import { test, expect } from '@playwright/test';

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
        inside: 3 + (i % 3),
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
  // Everything is read against one "Normal" line, today last
  await expect(graph.locator('svg text', { hasText: 'Today' })).toBeVisible();
  await expect(graph.locator('svg text', { hasText: 'Normal' })).toBeVisible();
  await expect(graph).toContainText('Normal: median of last 30 days');
  await expect(graph).toContainText('Average that day (none: last 7 days)');
  // The waiting line is thicker on a long-wait day than on a short one
  const widths = await graph.getByTestId('port-line-waiting').locator('polyline').evaluateAll(
    (lines) => lines.map((line) => Number(line.getAttribute('stroke-width'))),
  );
  expect(Math.max(...widths)).toBeGreaterThan(Math.min(...widths));
  // Hovering draws bars, with no figures to read
  const plot = (await graph.locator('.recharts-wrapper').boundingBox())!;
  await page.mouse.move(plot.x + plot.width - 12, plot.y + plot.height / 2);
  const hoverBox = graph.locator('.port-graph-hover');
  await expect(hoverBox).toContainText('Today');
  await expect(hoverBox).toContainText('Wait time');
  await expect(hoverBox).not.toContainText(/[0-9%]/);
  // No figures card on the map
  await expect(page.locator('.leaflet-popup')).toHaveCount(0);
  await expect(legendButton).toContainText('3');

  await graph.getByRole('button', { name: 'Close port' }).click();
  await expect(graph).toHaveCount(0);
  await expect(legendButton).toContainText('1');
});
