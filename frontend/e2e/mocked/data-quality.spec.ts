import { test, expect } from "@playwright/test";

const row = (size_class: string | null, ships: number) => ({
  size_class, ships,
  capacity_sourced: ships / 2, capacity_estimated: ships / 4, capacity_unknown: ships / 4,
  cargo_estimated: (ships * 3) / 4, cargo_gas: 0, cargo_unknown: ships / 4,
});

test("data quality tab shows capacity and cargo on board per size, also on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/data-quality/cargo", (route) =>
    route.fulfill({
      json: { checked_at: "2026-12-27T10:00:00Z", window_days: 7, total: row(null, 800), sizes: [row("VLCC", 400), row(null, 400)] },
    }),
  );
  await page.goto("/data-quality");

  await expect(page.getByTestId("coverage-headline")).toHaveText(
    "We know the capacity of 75% of tankers, and the cargo on board of 75%",
  );
  await expect(page.getByTestId("coverage-VLCC")).toContainText("400 ships");
  await expect(page.getByTestId("coverage-Size unknown")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT, fullPage: true });
});

test("data quality tab says when it could not load, instead of showing zeros", async ({ page }) => {
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/data-quality/cargo", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/data-quality");

  await expect(page.getByRole("status").filter({ hasText: "could not be loaded" })).toBeVisible();
});
