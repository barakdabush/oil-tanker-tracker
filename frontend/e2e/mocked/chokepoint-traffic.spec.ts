import { test, expect } from "@playwright/test";

const place = (id: number, name: string, extra: object) => ({
  id, name, region: "", oil_reason: `Why ${name} matters`, inward_label: "into the sea", outward_label: "out of the sea",
  hearing: "none", level: "normal", level_source: "portwatch", level_against: "normal", own: null, portwatch: null, ...extra,
});
const satellite = (per_day: number, normal_per_day: number, year_ago_per_day = normal_per_day) => ({
  last_day: "2026-12-20", per_day, normal_per_day, year_ago_per_day, level: "normal",
});

const TRAFFIC = [
  place(9, "Dover Strait", {
    hearing: "good",
    own: {
      last_24_hours: { inward: 24, outward: 26, loaded: 20, empty: 10, cargo_unknown: 20 },
      per_day: 49.3, is_minimum: false, inward_per_day: 23.7, outward_per_day: 25.6, normal_per_day: null, level: "unknown",
    },
    portwatch: satellite(51.3, 57),
  }),
  place(3, "Suez Canal", { portwatch: satellite(14.3, 16) }),
  place(1, "Strait of Hormuz", {
    hearing: "part", level: "far_below", level_against: "year_ago",
    own: {
      last_24_hours: { inward: 1, outward: 0, loaded: 0, empty: 0, cargo_unknown: 1 },
      per_day: 2.7, is_minimum: true, inward_per_day: 1.1, outward_per_day: 1.1, normal_per_day: null, level: "unknown",
    },
    portwatch: satellite(0.6, 2, 25.7),
  }),
];
const HISTORY = {
  id: 9, name: "Dover Strait", inward_label: "into the sea", outward_label: "out of the sea",
  days: Array.from({ length: 30 }, (_, i) => ({
    day: new Date(Date.UTC(2026, 10, 26 + i)).toISOString().slice(0, 10),
    inward: i === 10 ? null : 22 + (i % 5), outward: i === 10 ? null : 24 + (i % 4), portwatch: i < 25 ? 50 + (i % 7) : null,
  })),
};

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/chokepoints/traffic", (route) => route.fulfill({ json: TRAFFIC }));
  await page.route("**/api/chokepoints/9/history*", (route) => route.fulfill({ json: HISTORY }));
});

test("chokepoints lead with what is unusual and never show silence as zero", async ({ page }) => {
  await page.goto("/analytics");
  const panel = page.getByTestId("chokepoint-traffic");
  await expect(panel.getByTestId("chokepoint-headline")).toHaveText("Fewer tankers than usual: Strait of Hormuz.");
  const rows = panel.getByRole("button");
  await expect(rows.first()).toContainText("Strait of Hormuz");
  await expect(rows.first()).toContainText("0.6 / 26 a year ago");
  await expect(rows.first()).toContainText("at least 2.7 a day this week · we hear only a part");
  await expect(panel.getByTestId("chokepoint-9")).not.toContainText("at least");

  const suez = panel.getByTestId("chokepoint-3");
  await expect(suez).toContainText("We hear no ships here");
  await expect(suez).toContainText("satellite count until 20 Dec");
  await expect(suez).not.toContainText("in 24 h");

  const box = await panel.boundingBox();
  expect(box!.x + box!.width).toBeLessThanOrEqual(375);
});

test("a tap on a place shows its days from both sources", async ({ page }) => {
  await page.goto("/analytics");
  await page.getByTestId("chokepoint-9").click();
  const history = page.getByTestId("chokepoint-history");
  await expect(history).toContainText("we heard 49, the satellite count says 51");
  await expect(history).toContainText("20 loaded, 10 empty, 20 unknown");
  await expect(history.locator(".recharts-bar-rectangle path").first()).toBeVisible();
  await expect(history.locator(".recharts-line-curve")).toBeVisible();

  const replay = history.getByRole("link", { name: "▶ Replay on the map" });
  await expect(replay).toHaveAttribute("href", "/map?strait=9");
  await history.getByLabel("Time to replay").selectOption("2026-12-25");
  await expect(replay).toHaveAttribute("href", "/map?strait=9&day=2026-12-25");
});

test("a failed request is not shown as no ships", async ({ page }) => {
  await page.route("**/api/chokepoints/traffic", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/analytics");
  await expect(page.getByTestId("chokepoint-traffic")).toContainText("could not be loaded");
});
