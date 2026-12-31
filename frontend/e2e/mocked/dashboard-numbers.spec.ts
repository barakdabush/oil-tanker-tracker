import { test, expect, type Page } from "@playwright/test";

const DASHBOARD = {
  fleet: {
    total_vessels: 13137, in_transit: 3210, at_port: 1204, waiting: 987, stopped_at_sea: 310, state_unknown: 12,
    currently_dark: 143, silent_unclear: 1787, out_of_range: 4196, silent_not_judged: 1288, loaded: 6000, ballast: 5000,
  },
  active_alerts: 151,
  ongoing_sts_events: 4,
  congested_chokepoints: 0,
  unusual_chokepoints: 2,
  rule_alerts: 2,
  recent_cargo_events: [],
  daily_volume_barrels: 31_400_000,
};

async function openDashboard(page: Page, dashboard: { status?: number; json: unknown }) {
  await page.route("**/api/**", (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith("/api/analytics/dashboard")) return route.fulfill(dashboard);
    if (pathname.endsWith("/api/news/events")) return route.fulfill({ json: [] });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/");
}

const card = (page: Page, label: string) =>
  page.locator(".stat-card").filter({ has: page.locator(".stat-card-label", { hasText: new RegExp(`^${label}$`) }) });

for (const viewport of [{ width: 375, height: 812 }, { width: 1280, height: 900 }]) {
  test(`The dashboard says what each number means, ${viewport.width} px wide`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await openDashboard(page, { json: DASHBOARD });

    await expect(card(page, "Total Fleet")).toContainText("5,723 of them in the last 6 hours");
    await expect(card(page, "In Transit").locator(".stat-card-value")).toHaveText("3,210");
    // A ship at anchor does not load or unload
    await expect(card(page, "At Berth").locator(".stat-card-value")).toHaveText("1,204");
    await expect(card(page, "At Berth")).toContainText("987 more wait at anchor near a port");
    await expect(card(page, "Possibly Dark").locator(".stat-card-value")).toHaveText("143");
    await expect(card(page, "Port Cargo, 24 h")).toContainText("loaded plus unloaded at ports we hear");
    await expect(card(page, "Active Alerts")).toContainText("Unusual straits 2");
    await expect(card(page, "Active Alerts")).toContainText("Possible ship-to-ship transfers 4");

    const overflows = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(overflows).toBe(false);
  });
}

test("A failed request is not shown as 0 ships", async ({ page }) => {
  await openDashboard(page, { status: 500, json: {} });
  await expect(card(page, "Active Alerts")).toContainText("Could not load");
  await expect(page.locator(".stat-card-value")).toHaveText(["—", "—", "—", "—", "—", "—"]);
});

test("The Alerts page counts a strait with far fewer ships", async ({ page }) => {
  const strait = { region: "Middle East", avg_daily_oil_flow_mbd: 20, current_vessel_count: 3 };
  await page.route("**/api/**", (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith("/api/analytics/fleet-status")) return route.fulfill({ json: DASHBOARD.fleet });
    if (pathname.endsWith("/api/alerts/chokepoints")) {
      return route.fulfill({
        json: [
          { ...strait, id: 1, name: "Strait of Hormuz", congestion_status: "low" },
          { ...strait, id: 2, name: "Bosporus", congestion_status: "normal" },
        ],
      });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/alerts");
  await expect(card(page, "Unusual Straits").locator(".stat-card-value")).toHaveText("1");
  await expect(card(page, "Unusual Straits")).toContainText("1 with fewer ships than normal");
});
