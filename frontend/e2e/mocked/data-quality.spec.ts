import { test, expect } from "@playwright/test";

const row = (size_class: string | null, ships: number) => ({
  size_class, ships,
  capacity_sourced: ships / 2, capacity_estimated: ships / 4, capacity_unknown: ships / 4,
  cargo_estimated: (ships * 3) / 4, cargo_gas: 0, cargo_unknown: ships / 4,
});
const coverage = { checked_at: "2026-12-27T10:00:00Z", window_days: 7, total: row(null, 800), sizes: [row("VLCC", 400), row(null, 400)] };
const week = (week_ending: string, official_kbd: number, ours_kbd: number | null) => ({
  week_ending, official_kbd, ours_kbd,
  ours_possible_kbd: ours_kbd === null ? null : ours_kbd + 200, loadings: ours_kbd === null ? 0 : 20, unmeasured_calls: 3,
});

test("data quality tab shows capacity and cargo on board per size, also on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/data-quality/us-crude-exports", (route) => route.fulfill({ status: 500, json: {} }));
  await page.route("**/api/data-quality/cargo", (route) => route.fulfill({ json: coverage }));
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
  await page.route("**/api/data-quality/us-crude-exports", (route) => route.fulfill({ status: 500, json: {} }));
  await page.route("**/api/data-quality/cargo", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/data-quality");

  await expect(page.getByRole("status").filter({ hasText: "Data quality could not be loaded" })).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "US exports could not be loaded" })).toBeVisible();
});

test("our US crude exports stand next to the official figure, also on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/data-quality/cargo", (route) => route.fulfill({ json: coverage }));
  await page.route("**/api/data-quality/us-crude-exports", (route) =>
    route.fulfill({
      json: {
        weeks: [
          ...["10-02", "10-09", "10-16", "10-23", "10-30", "11-06", "11-13", "11-20", "11-27"].map((d) => week(`2026-${d}`, 4000, 2400)),
          week("2026-12-04", 3500, null), week("2026-12-11", 4300, 2600), week("2026-12-18", 4000, 2200),
        ],
        compared_weeks: 11, share_pct: 59.6, share_possible_pct: 64.6,
        ports: [{ name: "Corpus Christi", ours_kbd: 1600 }, { name: "Valdez", ours_kbd: 0 }],
      },
    }),
  );
  await page.goto("/data-quality");

  const check = page.getByTestId("crude-export-check");
  await expect(check.getByRole("heading")).toHaveText(
    "We saw 60–65% of the crude the US officially exported, over 11 weeks",
  );
  await expect(check.getByTestId("not-listening")).toHaveCount(1);
  await expect(check).toContainText("We saw none at Valdez");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  if (process.env.SHOT) await check.screenshot({ path: process.env.SHOT });
});
