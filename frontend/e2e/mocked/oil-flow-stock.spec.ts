import { test, expect, type Page } from "@playwright/test";

const day = (daysAgo: number) => new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10);
const STRAIT = {
  chokepoint_id: 1, name: "Strait of Hormuz", laden_mbbl_24h: 12.5, laden_mbbl_7d_avg: 12, baseline_30d_mbbl_d: 12, baseline_days: 29,
  delta_vs_30d_pct: 4.2, status: "normal", laden_vessels_24h: 10, ballast_vessels_24h: 9, unknown_vessels_24h: 1, coverage_pct: 95,
};
const FLOW = {
  estimated_oil_moved_24h_mbbl: 88.4, baseline_30d_mbbl_d: 85, baseline_days: 29, delta_vs_30d_pct: 4, status: "normal", laden_transits_24h: 90,
  ballast_transits_24h: 80, unknown_transits_24h: 5, laden_share_pct: 53, coverage_pct: 97,
};
const STOCK = {
  oil_on_water_as_of: "2026-12-29T10:00:00Z", oil_on_water_mbbl: 917.2, floating_storage_vessels: 21, floating_storage_mbbl: 18.6,
  in_transit_laden_vessels: 640, in_transit_laden_mbbl: 402.3, silent_vessels: 1204, silent_mbbl: 391.8,
};
const NO_SPLIT = Object.fromEntries(Object.keys(STOCK).map((name) => [name, null]));

async function openAnalytics(page: Page, stock: object) {
  const daily_series = [3, 2, 1].map((n) => ({
    date: day(n), is_partial_day: false, laden_mbbl: 80 + n, laden_transits: 90, ballast_transits: 80, unknown_transits: 5, total_transits: 175,
    laden_share_pct: 53, coverage_pct: 97, avg_laden_dwt_kt: 100, cargo_events_mbbl: 1, floating_storage_vessels: n > 2 ? 4 : 9, is_floating_storage_step: n === 2, dark_vessels: 950, brent_close: 70,
  }));
  await page.route("**/api/**", (r) =>
    new URL(r.request().url()).pathname.endsWith("/oil-flow-pulse")
      ? r.fulfill({ json: { as_of: "", days: 30, chokepoint_id: null, headline: { ...FLOW, ...stock }, chokepoints: [STRAIT], daily_series } })
      : r.fulfill({ status: 404, json: {} })
  );
  await page.goto("/analytics");
}

for (const [device, width] of [["phone", 375], ["desktop", 1280]] as const) {
  test(`oil at sea is shown as parts of the oil on water, with its time (${device})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await openAnalytics(page, STOCK);
    const tiles = page.getByTestId("oil-at-sea-tile");
    await expect(tiles.nth(0)).toContainText("18.6 M bbl");
    await expect(tiles.nth(1)).toContainText("402.3 M bbl");
    const note = page.getByTestId("oil-at-sea-note");
    await expect(note).toContainText("parts of the 917M bbl of oil on the tankers we track, as of 29 Dec 2026 10:00 UTC");
    await expect(note).toContainText("Another 392M bbl is on 1,204 silent tankers");
    const isTooWide = () => page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(await isTooWide()).toBe(false);
  });
}

test("oil at sea that is not known says Unknown and not zero", async ({ page }) => {
  await openAnalytics(page, { ...NO_SPLIT, oil_on_water_as_of: STOCK.oil_on_water_as_of, oil_on_water_mbbl: 917.2 });
  await expect(page.getByTestId("oil-at-sea-tile").filter({ hasText: "Unknown" })).toHaveCount(2);
  await expect(page.getByTestId("oil-at-sea-note")).toContainText("does not say yet how much is in each part");
  await openAnalytics(page, NO_SPLIT);
  await expect(page.getByTestId("oil-at-sea-note")).toContainText("no estimate yet");
});

test("oil through all straits says that a ship counts at each strait, one strait does not", async ({ page }) => {
  await openAnalytics(page, STOCK);
  await expect(page.getByText("Oil Through Straits (Last 24h)")).toBeVisible();
  await expect(page.getByText(/oil moved/i)).toHaveCount(0);
  const perStrait = page.getByText("A ship counts at each strait it passes.");
  await expect(perStrait).toHaveCount(2); // In the tile and above the chart
  await page.getByLabel("Filter by chokepoint").selectOption("1");
  await expect(perStrait).toHaveCount(0);
  await page.getByLabel("Select daily feature").selectOption("dark_vessels");
  await expect(page.getByText("They may have turned their signal off")).toBeVisible();
});

test("floating storage marks the day on which it changed only because we hear other ships", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 900 });
  await openAnalytics(page, STOCK);
  const note = page.getByTestId("floating-storage-step");
  await expect(page.getByText("Oil Through Straits (Last 24h)")).toBeVisible();
  await expect(note).toHaveCount(0);
  await page.getByLabel("Select daily feature").selectOption("floating_storage_vessels");
  await expect(note).toContainText("is not news");
  await expect(page.locator('.recharts-reference-line line[stroke="#94a3b8"]')).toHaveCount(1);
});
