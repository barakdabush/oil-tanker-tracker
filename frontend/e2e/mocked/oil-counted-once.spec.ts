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

test("the oil cards say from which day cargo is worked out in a new way", async ({ page }) => {
  const changed = "2026-12-26T09:30:00Z";
  const days = [3, 2, 1].map((n) => ({
    date: new Date(Date.parse(changed) - (n - 2) * DAY).toISOString().slice(0, 10), is_partial_day: false, laden_mbbl: 40, laden_transits: 30,
    ballast_transits: 30, unknown_transits: 0, total_transits: 60, laden_share_pct: 50, coverage_pct: 100, avg_laden_dwt_kt: 100,
    cargo_events_mbbl: 1, floating_storage_vessels: 1, dark_vessels: 1, brent_close: null,
  }));
  await page.route("**/api/**", (r) => {
    const path = new URL(r.request().url()).pathname;
    if (path.endsWith("/oil-flow-pulse")) {
      return r.fulfill({ json: { as_of: changed, days: 30, chokepoint_id: null, headline: null, chokepoints: [], daily_series: days } });
    }
    if (path.endsWith("/oil-on-water")) {
      const current = {
        total_bbl: 1e9, low_bbl: 9e8, high_bbl: 1.1e9, ships_counted: 1200, ships_live: 900, ships_carried: 300, ships_expired: 50,
        ships_laden: 500, ships_ballast: 500, ships_unknown: 200, random_sigma_bbl: 1e7, systematic_bbl: 5e7, by_group: {}, by_basis: {},
        laden_share_by_class: {}, untracked_extrapolated_bbl: 0,
      };
      return r.fulfill({ json: { as_of: changed, method: "x", current, calculation_changed_at: changed, history: [point(3, 1e9), point(1, 1e9)] } });
    }
    return r.fulfill({ status: 404, json: {} });
  });
  await page.goto("/");
  await expect(page.getByTestId("oil-on-water-changed")).toContainText("Dotted line, 26 Dec: from here we work out the cargo of a loaded ship in a new way");
  await page.goto("/analytics");
  // Its passages were all counted again, so it has no step on one day
  await expect(page.getByText("only ships that really passed a strait")).toBeVisible();
});

test("the oil flow chart leaves a day without data empty and says so", async ({ page }) => {
  const day = (n: number, ships: number | null) => ({
    date: new Date(Date.now() - n * DAY).toISOString().slice(0, 10), is_partial_day: false, laden_mbbl: ships, laden_transits: ships,
    ballast_transits: ships, unknown_transits: ships, total_transits: ships, laden_share_pct: null, coverage_pct: null, avg_laden_dwt_kt: null,
    cargo_events_mbbl: 1, floating_storage_vessels: 1, dark_vessels: 1, brent_close: null,
  });
  let series = [day(3, 40), day(2, null), day(1, 50)];
  await page.route("**/api/**", (r) =>
    new URL(r.request().url()).pathname.endsWith("/oil-flow-pulse")
      ? r.fulfill({ json: { as_of: "", days: 30, chokepoint_id: null, headline: null, chokepoints: [], daily_series: series } })
      : r.fulfill({ status: 404, json: {} })
  );
  await page.goto("/analytics");
  await expect(page.getByTestId("oil-flow-no-data")).toContainText("It does not mean that no ships passed");
  series = [day(3, 40), day(2, 0), day(1, 50)];
  await page.reload();
  await expect(page.getByText("only ships that really passed a strait")).toBeVisible();
  await expect(page.getByTestId("oil-flow-no-data")).toHaveCount(0);
});
