import { test, expect } from "@playwright/test";

const day = (daysAgo: number) => new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10);

test("charts of dark ships mark the day on which river barges were left out", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const rows = [5, 4, 3, 2, 1].map((n) => ({
    snapshot_date: day(n), dark_vessels_count: n > 3 ? 1150 : 950, total_active_vessels: 5000, brent_close_usd: 70, wti_close_usd: 66,
    is_first_day_without_barges: n === 3,
  }));
  const daily = rows.map((r) => ({
    date: r.snapshot_date, is_partial_day: false, laden_mbbl: 40, laden_transits: 30, ballast_transits: 30, unknown_transits: 0, total_transits: 60,
    laden_share_pct: 50, coverage_pct: 100, avg_laden_dwt_kt: 100, cargo_events_mbbl: 1, floating_storage_vessels: 1,
    dark_vessels: r.dark_vessels_count, brent_close: null,
  }));
  await page.route("**/api/**", (r) => {
    const path = new URL(r.request().url()).pathname;
    if (path.endsWith("/snapshots")) return r.fulfill({ json: rows });
    if (path.endsWith("/oil-flow-pulse")) {
      return r.fulfill({ json: { as_of: day(0), days: 30, chokepoint_id: null, headline: null, chokepoints: [], daily_series: daily, barges_hidden_from: day(3) } });
    }
    if (path.endsWith("/sts-events") || path.endsWith("/chokepoints")) return r.fulfill({ json: [] });
    return r.fulfill({ status: 404, json: {} });
  });
  const note = page.getByTestId("barges-hidden-note");
  const text = `Dotted line, ${new Date(day(3)).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })}: from here river barges are left out`;

  await page.goto("/alerts");
  await expect(note).toContainText(text);
  await expect(page.getByTestId("dark-trend-chart").locator(".recharts-reference-line")).toHaveCount(1);

  await page.goto("/market");
  await expect(page.locator(".recharts-bar-rectangle").first()).toBeVisible();
  await expect(note).toHaveCount(0); // That count always had them
  await page.locator("select", { has: page.locator('option[value="dark_vessels_count"]') }).first().selectOption("dark_vessels_count");
  await expect(note).toContainText(text);

  await page.goto("/analytics");
  await page.locator("select", { has: page.locator('option[value="dark_vessels"]') }).first().selectOption("dark_vessels");
  await expect(note).toContainText(text);
});
