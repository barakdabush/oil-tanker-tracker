import { test, expect } from '@playwright/test';

test.describe('Mocked Ports Intelligence UI E2E', () => {
  test('Loads /ports, renders congestion chart & KPIs, and drills down into a port', async ({ page }) => {
    await page.route('**/api/ports/congestion*', async (route) => {
      await route.fulfill({
        json: [
          {
            port_id: 42,
            name: 'Fujairah',
            country: 'UAE',
            region: 'Middle East',
            port_type: 'oil_terminal',
            latitude: 25.12,
            longitude: 56.33,
            berthed_count: 5,
            anchored_waiting_count: 14,
            total_count: 19,
            laden_waiting_count: 9,
            ballast_waiting_count: 5,
            avg_wait_hours: 22.4,
            max_wait_hours: 68.5,
            finished_berthings_7d: 12,
            finished_waited_7d: 8,
            finished_avg_wait_hours_7d: 31.5,
            finished_median_wait_hours_7d: 20.0,
            finished_p90_wait_hours_7d: 70.0,
            total_dwt_waiting: 2400000,
            total_dwt_berthed: 800000,
            utilization_pct: 84,
          },
          {
            port_id: 7,
            name: 'Rotterdam',
            country: 'Netherlands',
            region: 'Europe',
            port_type: 'port',
            latitude: 51.92,
            longitude: 4.48,
            berthed_count: 9,
            anchored_waiting_count: 4,
            total_count: 13,
            laden_waiting_count: 3,
            ballast_waiting_count: 1,
            avg_wait_hours: 11.2,
            max_wait_hours: 28.0,
            total_dwt_waiting: 520000,
            total_dwt_berthed: 1100000,
            utilization_pct: 62,
          },
        ],
      });
    });

    await page.route('**/api/ports/42/history*', async (route) => {
      await route.fulfill({
        json: {
          port_id: 42,
          name: 'Fujairah',
          country: 'UAE',
          region: 'Middle East',
          days: 30,
          series: [
            { date: '2026-11-30', berthed_count: 4, anchored_waiting_count: 10, avg_wait_hours: 18.0, utilization_pct: 72 },
            { date: '2026-12-01', berthed_count: 5, anchored_waiting_count: 14, avg_wait_hours: 22.4, utilization_pct: 84, berthings: 3, finished_avg_wait_hours: 26.0 },
          ],
        },
      });
    });

    await page.route('**/api/ports/42/vessels*', async (route) => {
      await route.fulfill({
        json: {
          port_id: 42,
          name: 'Fujairah',
          total: 1,
          vessels: [
            {
              mmsi: 538009999,
              name: 'VLCC PERSIA',
              flag: 'MH',
              dwt: 300000,
              draft: 20.5,
              cargo_status: 'laden',
              operational_state: 'anchored_waiting',
              state_since: '2026-11-30T10:00:00Z',
              wait_hours: 52.5,
              wait_known: false,
              last_speed: 0.1,
              last_seen: '2026-12-02T16:00:00Z',
              destination: 'AEFJR',
            },
          ],
        },
      });
    });

    await page.route('**/api/ports/42/activity*', async (route) => {
      await route.fulfill({ json: [] });
    });

    await page.route('**/api/ports/42/volumes*', async (route) => {
      await route.fulfill({
        json: {
          port_id: 42,
          port_name: 'Fujairah',
          country: 'UAE',
          days: 30,
          method: 'draft_change',
          summary: {
            loaded_bbl: 2_600_000,
            discharged_bbl: 400_000,
            loading_events: 3,
            discharge_events: 1,
            calls_seen: 6,
            role: 'export',
            blind_days: 1,
          },
          external: {
            source: 'IMF PortWatch',
            portid: 'port362',
            portname: 'Fujairah',
            latest_date: '2026-12-01',
            barrels_per_tonne: 7.31,
            comparison: {
              days: 1,
              from: '2026-11-30',
              to: '2026-11-30',
              ours_loaded_bbl: 1_900_000,
              ext_loaded_bbl: 2_000_000,
              loaded_ratio: 0.95,
              ours_discharged_bbl: 0,
              ext_discharged_bbl: 300_000,
              discharged_ratio: 0,
              ours_calls_seen: 2,
              ext_tanker_calls: 3,
            },
          },
          series: [
            { date: '2026-11-30', loaded_bbl: 1_900_000, discharged_bbl: 0, net_bbl: 1_900_000, loading_events: 1, discharge_events: 0, calls_seen: 2, coverage: 'ok', ext_loaded_bbl: 2_000_000, ext_discharged_bbl: 300_000, ext_tanker_calls: 3 },
            { date: '2026-12-01', loaded_bbl: 0, discharged_bbl: 0, net_bbl: 0, loading_events: 0, discharge_events: 0, calls_seen: 0, coverage: 'blind', ext_loaded_bbl: 500_000, ext_discharged_bbl: 0, ext_tanker_calls: 1 },
            { date: '2026-12-02', loaded_bbl: 700_000, discharged_bbl: 400_000, net_bbl: 300_000, loading_events: 2, discharge_events: 1, calls_seen: 4, coverage: 'ok', ext_loaded_bbl: null, ext_discharged_bbl: null, ext_tanker_calls: null },
          ],
        },
      });
    });

    await page.goto('/ports');

    await expect(page.locator('h2:has-text("Ports Intelligence")')).toBeVisible();
    await expect(page.getByRole('heading', { name: /Port Status Overview/ })).toBeVisible({ timeout: 10000 });

    // Finished waits (arrival to first berth, last 7 days) have their own column
    const fujairahRow = page.locator('table.data-table tbody tr', { hasText: 'Fujairah' });
    await expect(fujairahRow.getByTestId('finished-wait-7d')).toHaveText('31.5h');
    await expect(fujairahRow.getByTestId('finished-wait-7d')).toHaveAttribute('title', /12 berthed · 8 waited/);
    await expect(page.locator('table.data-table tbody tr', { hasText: 'Rotterdam' }).getByTestId('finished-wait-7d')).toHaveText('—');

    // Click Fujairah row in table to open drill-down
    await page.locator('table.data-table tbody tr', { hasText: 'Fujairah' }).click();
    const drilldown = page.getByTestId('port-drilldown-panel');
    await expect(drilldown).toBeVisible();
    await expect(drilldown.locator('.recharts-legend-item-text', { hasText: 'Finished Wait (avg, arrival → berth, h)' })).toBeVisible();
    await expect(drilldown.getByText('VLCC PERSIA')).toBeVisible();
    // It was lost before it came in: it can have waited longer
    await expect(drilldown.getByText('at least 2.2d')).toBeVisible();
    await expect(drilldown.getByRole('link', { name: /Locate/ })).toHaveAttribute('href', '/map?mmsi=538009999');

    // Daily barrels loaded / discharged
    const volumes = drilldown.getByTestId('port-volume-chart');
    await expect(volumes.getByTestId('port-volume-summary')).toContainText('2.6M bbl');
    await expect(volumes.getByTestId('port-volume-summary')).toContainText('Mostly loading (export)');
    await expect(volumes.locator('.recharts-bar-rectangle').first()).toBeVisible();
    await volumes.getByRole('button', { name: 'Show table' }).click();
    await expect(volumes.locator('tbody tr', { hasText: '2026-12-02' })).toContainText('700,000');
    await expect(volumes.locator('tbody tr', { hasText: '2026-12-01' })).toContainText('blind');
    await expect(volumes.locator('tbody tr', { hasText: '2026-11-30' })).toContainText('2,000,000');
    await expect(volumes.getByTestId('port-volume-comparison')).toContainText('ours = 95% of PortWatch');
    await expect(volumes.getByTestId('port-volume-comparison')).toContainText('runs to 2026-12-01');
    await expect(volumes.getByTestId('port-volume-comparison')).toContainText('2 vs 3');
    await expect(volumes.getByTestId('port-volume-summary')).toContainText('4 with a cargo change');
  });
});
