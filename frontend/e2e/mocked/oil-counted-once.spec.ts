import { test, expect } from "@playwright/test";

const DAY = 86_400_000;
const point = (daysAgo: number, total: number) => ({
  time: new Date(Date.now() - daysAgo * DAY).toISOString(), total_bbl: total, low_bbl: total * 0.9, high_bbl: total * 1.1, ships_live: 900, ships_carried: 300,
});

test("the oil chart marks where double counting stopped", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const since = { time: "2026-12-24T22:00:00Z", ships: 42, bbl: 6_400_000 };
  await page.route("**/api/**", (r) => {
    if (!new URL(r.request().url()).pathname.endsWith("/oil-on-water")) return r.fulfill({ status: 404, json: {} });
    const current = {
      total_bbl: 1.1e9, low_bbl: 1e9, high_bbl: 1.2e9, ships_counted: 1200, ships_live: 900, ships_carried: 300, ships_expired: 50,
      ships_laden: 500, ships_ballast: 500, ships_unknown: 200, random_sigma_bbl: 1e7, systematic_bbl: 5e7, by_group: {}, by_basis: {},
      laden_share_by_class: {}, untracked_extrapolated_bbl: 0,
    };
    return r.fulfill({
      json: { as_of: since.time, method: "x", current, counted_once_since: since, history: [point(3, 1.11e9), point(2, 1.11e9), point(1, 1.1e9)] },
    });
  });
  await page.goto("/");
  await expect(page.getByTestId("oil-on-water-step")).toHaveText(
    "Dashed line, 24 Dec: from here a ship that changed its MMSI counts once. Earlier points counted 42 old records too, about 6.4M bbl."
  );
});
