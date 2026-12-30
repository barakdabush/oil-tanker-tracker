import { test, expect } from "@playwright/test";

const day = (daysAgo: number) => new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10);

test("a chart of AIS gaps marks the day on which river barges were left out", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const rows = [5, 4, 3, 2, 1].map((n) => ({
    snapshot_date: day(n), dark_vessels_count: 12, new_ais_gaps_24h: n > 3 ? 1150 : 950, total_active_vessels: 5000, brent_close_usd: 70, wti_close_usd: 66,
    is_first_day_without_barges: n === 3,
  }));
  await page.route("**/api/**", (r) => {
    const path = new URL(r.request().url()).pathname;
    if (path.endsWith("/snapshots")) return r.fulfill({ json: rows });
    if (path.endsWith("/sts-events") || path.endsWith("/chokepoints")) return r.fulfill({ json: [] });
    return r.fulfill({ status: 404, json: {} });
  });
  const note = page.getByTestId("barges-hidden-note");
  const text = `Dotted line, ${new Date(day(3)).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })}: from here river barges are left out`;

  await page.goto("/market");
  await expect(page.locator(".recharts-bar-rectangle").first()).toBeVisible();
  await expect(note).toHaveCount(0); // That count always had them
  await page.locator("select", { has: page.locator('option[value="new_ais_gaps_24h"]') }).first().selectOption("new_ais_gaps_24h");
  await expect(note).toContainText(text);
  // Every day of this count was worked out again without them
  await page.locator("select", { has: page.locator('option[value="dark_vessels_count"]') }).first().selectOption("dark_vessels_count");
  await expect(note).toHaveCount(0);
});
