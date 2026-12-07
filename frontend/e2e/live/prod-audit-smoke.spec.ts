import { test, expect, type Page } from '@playwright/test';

function attachRuntimeErrorCollectors(page: Page) {
  const pageErrors: string[] = [];
  const serverErrors: string[] = [];

  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  page.on('response', (res) => {
    if (res.status() >= 500) {
      const url = res.url();
      // Ignore third-party map tiles or favicons if any external host returns 5xx; fail on our app/API.
      if (url.includes('/api/') || url.startsWith(new URL(page.url() || 'http://localhost').origin)) {
        serverErrors.push(`${res.status()} ${url}`);
      }
    }
  });

  return {
    assertClean: () => {
      expect(pageErrors, `Uncaught page errors: ${pageErrors.join(' | ')}`).toEqual([]);
      expect(serverErrors, `HTTP >= 500 responses: ${serverErrors.join(' | ')}`).toEqual([]);
    },
  };
}

test.describe('Live Production Audit Smoke (All 8 Tabs)', () => {
  test.setTimeout(60_000);

  test('/ Dashboard loads live fleet KPIs without DeepModelCard or wrapped mobile risk pills', async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await context.newPage();
    const guard = attachRuntimeErrorCollectors(page);

    try {
      await page.goto('/');
      await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20_000 });
      await expect(page.getByText('Loading recent cargo events…')).toHaveCount(0, { timeout: 25_000 });

      const firstKpi = page.locator('.stat-card .stat-card-value').first();
      await expect(firstKpi).toBeVisible();
      await expect(firstKpi).not.toHaveText('—', { timeout: 20_000 });

      await expect(page.getByTestId('deep-model-card')).toHaveCount(0);
      await expect(page.getByText(/Wave GBT/i)).toHaveCount(0);

      const volPill = page.getByTestId('volatility-alert-pill');
      if ((await volPill.count()) > 0 && (await volPill.first().isVisible())) {
        const box = await volPill.first().boundingBox();
        expect(box).not.toBeNull();
        expect(box!.height).toBeLessThan(38);
      }
      await expect(page.getByTestId('spike-alert-pill')).toHaveCount(0);

      guard.assertClean();
    } finally {
      await context.close();
    }
  });

  test('/map Live Map keeps mobile Measure button inside 375px and panes below tooltips (650)', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 375, height: 812 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await context.newPage();
    const guard = attachRuntimeErrorCollectors(page);

    try {
      await page.goto('/map');
      await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 25_000 });

      const measureBtn = page.getByTestId('measure-toggle-btn');
      await expect(measureBtn).toBeVisible({ timeout: 15_000 });
      const mBox = await measureBtn.boundingBox();
      expect(mBox).not.toBeNull();
      expect(mBox!.x + mBox!.width).toBeLessThanOrEqual(375);

      // Give vessel/SAR layers a brief moment to mount panes
      await page.waitForTimeout(1500);
      const zIndices = await page.evaluate(() => {
        const vp = document.querySelector('.leaflet-vessel-pane') as HTMLElement | null;
        const sp = document.querySelector('.leaflet-satellite-sar-pane-pane') as HTMLElement | null;
        return {
          vessel: vp ? Number(getComputedStyle(vp).zIndex) : null,
          sar: sp ? Number(getComputedStyle(sp).zIndex) : null,
        };
      });

      if (zIndices.vessel !== null) {
        expect(zIndices.vessel).toBeLessThan(650);
      }
      if (zIndices.sar !== null) {
        expect(zIndices.sar).toBeLessThan(650);
      }

      guard.assertClean();
    } finally {
      await context.close();
    }
  });

  test('/ports Ports loads congestion table and avoids Singapore · Singapore duplicate title', async ({ page }) => {
    const guard = attachRuntimeErrorCollectors(page);

    await page.goto('/ports');
    const firstRow = page.locator('table.data-table tbody tr').first();
    await expect(firstRow).toBeVisible({ timeout: 35_000 });

    const singaporeRow = page.locator('table.data-table tbody tr', { hasText: 'Singapore' }).first();
    if ((await singaporeRow.count()) > 0) {
      await singaporeRow.click();
      const drilldown = page.getByTestId('port-drilldown-panel');
      await expect(drilldown).toBeVisible({ timeout: 15_000 });
      await expect(drilldown).toContainText('Singapore');
      await expect(drilldown).not.toContainText('Singapore · Singapore');
    }

    guard.assertClean();
  });

  test('/analytics Analytics renders colored Fleet Breakdown donut and clean OFAC cards', async ({ page }) => {
    const guard = attachRuntimeErrorCollectors(page);

    await page.goto('/analytics');
    const fleetPanel = page.getByTestId('fleet-breakdown-panel');
    await expect(fleetPanel).toBeVisible({ timeout: 25_000 });
    await expect(fleetPanel.locator('.recharts-sector').first()).toBeVisible({ timeout: 20_000 });

    const sectorFills = await fleetPanel.locator('.recharts-sector').evaluateAll((els) =>
      els.map((el) => el.getAttribute('fill') || (el as SVGElement).style.fill)
    );
    expect(
      sectorFills.some((c) => c === '#06b6d4' || c === '#10b981'),
      `Expected colored donut slices (#06b6d4 / #10b981), got: ${sectorFills.join(', ')}`
    ).toBe(true);

    const ofacPanel = page.locator('.panel', { hasText: 'US Treasury OFAC SDN' }).first();
    await expect(ofacPanel).toBeVisible({ timeout: 15_000 });
    await expect(ofacPanel).not.toContainText('Loading OFAC SDN cross-reference…', { timeout: 20_000 });

    const locateLinks = ofacPanel.getByRole('link', { name: 'Locate →' });
    if ((await locateLinks.count()) > 0) {
      await expect(locateLinks.first()).toHaveAttribute('href', /^\/map\?mmsi=\d+$/);
    }

    guard.assertClean();
  });

  test('/market Market formats prices cleanly, omits -0.00, and tucks admin actions in Tools menu', async ({ page }) => {
    const guard = attachRuntimeErrorCollectors(page);

    await page.goto('/market', { waitUntil: 'domcontentloaded' });
    const table = page.locator('table.data-table').first();
    await expect(table).toBeVisible({ timeout: 35_000 });
    await expect(table.locator('tbody tr').first()).toBeVisible({ timeout: 20_000 });
    await expect(table).toContainText(/\$\d+\.\d{2}/);
    await expect(page.getByText('-0.00', { exact: true })).toHaveCount(0);

    await expect(page.getByRole('button', { name: /Recalculate Market Features/i })).toHaveCount(0);
    await page.getByTestId('market-tools-btn').click();
    await expect(page.getByRole('button', { name: /Recalculate Market Features/i })).toBeVisible();

    guard.assertClean();
  });

  test('/news News omits DeepModelCard and uses clean Past analogs labeling', async ({ page }) => {
    const guard = attachRuntimeErrorCollectors(page);

    await page.goto('/news');
    await expect(page.locator('h1, h2').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.getByTestId('deep-model-card')).toHaveCount(0);

    const banner = page.getByTestId('event-prediction-banner').first();
    if ((await banner.count()) > 0) {
      await expect(banner).toBeVisible({ timeout: 15_000 });
      await expect(banner).toContainText('Past analogs:');
    }

    guard.assertClean();
  });

  test('/alerts Alerts syncs dark KPI with fleet-status, switches filter tabs, and shows zone labels', async ({ page }) => {
    const guard = attachRuntimeErrorCollectors(page);

    const fleetRespPromise = page.waitForResponse(
      (res) => res.url().includes('/api/analytics/fleet-status') && res.status() === 200,
      { timeout: 25_000 }
    );

    await page.goto('/alerts', { waitUntil: 'domcontentloaded' });
    const fleetResp = await fleetRespPromise;
    const fleetJson = await fleetResp.json();

    const darkKpiValue = page.locator('.stat-card', { hasText: 'Dark Vessels' }).locator('.stat-card-value');
    await expect(darkKpiValue).toHaveText(Number(fleetJson.currently_dark).toLocaleString(), { timeout: 15_000 });

    const darkOnlyBtn = page.getByRole('button', { name: 'Dark Only' });
    const allOpenBtn = page.getByRole('button', { name: 'All Open' });
    const resolvedBtn = page.getByRole('button', { name: 'Resolved & Spoofing' });
    await expect(darkOnlyBtn).toBeVisible();
    await expect(allOpenBtn).toBeVisible();
    await expect(resolvedBtn).toBeVisible();

    await allOpenBtn.click();
    await darkOnlyBtn.click();

    await expect(page.getByText('in zone now').first()).toBeVisible({ timeout: 20_000 });

    const darkFleetPanel = page.locator('.panel', { hasText: 'Dark Fleet Monitor' });
    const vesselLink = darkFleetPanel.locator('table.data-table tbody a').first();
    if ((await vesselLink.count()) > 0) {
      await expect(vesselLink).toHaveAttribute('href', /^\/map\?mmsi=\d+/);
    }

    guard.assertClean();
  });

  test('/system System separates AIS feeds from scalar telemetry and fits within 390px mobile width', async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await context.newPage();
    const guard = attachRuntimeErrorCollectors(page);

    try {
      await page.goto('/system');
      await expect(page.getByRole('heading', { name: 'System Health & Logs' })).toBeVisible({ timeout: 20_000 });
      await expect(page.getByText('WebSocket / AIS')).toBeVisible({ timeout: 20_000 });
      await expect(page.getByText('known_tankers')).toHaveCount(0);

      const docOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
      expect(docOverflow).toBe(true);

      guard.assertClean();
    } finally {
      await context.close();
    }
  });
});
