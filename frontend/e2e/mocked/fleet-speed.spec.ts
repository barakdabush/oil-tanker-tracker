import { test, expect } from "@playwright/test";

const day = (daysAgo: number) => new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10);

test("the fleet speed marks the days on which our reception changed, and has no bar for unknown days", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const rows = [5, 4, 3, 2, 1, 0].map((n) => ({
    snapshot_date: day(n), total_active_vessels: 5000, brent_close_usd: 70 + n, wti_close_usd: 66 + n,
    avg_fleet_speed: n === 0 || n === 5 ? null : 10 + n / 10, is_coverage_step: n === 3,
  }));
  await page.route("**/api/**", (r) => {
    const path = new URL(r.request().url()).pathname;
    return path.endsWith("/snapshots") ? r.fulfill({ json: rows }) : r.fulfill({ status: 404, json: {} });
  });
  const note = page.getByTestId("coverage-step-note");
  await page.goto("/market");
  await expect(page.locator(".recharts-bar-rectangle path")).toHaveCount(6);
  await expect(note).toHaveCount(0);

  await page.locator("select", { has: page.locator('option[value="avg_fleet_speed"]') }).first().selectOption("avg_fleet_speed");
  await expect(page.locator(".recharts-legend-item-text", { hasText: "sailing tankers, knots" })).toBeVisible();
  await expect(page.locator(".recharts-bar-rectangle path")).toHaveCount(4);
  await expect(page.locator(".recharts-reference-line")).toHaveCount(1);
  await expect(note).toContainText("a jump is not news");
  // The page does not get wider than the phone
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
