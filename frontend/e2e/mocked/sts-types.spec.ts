import { test, expect, type Page } from "@playwright/test";

const isoAgo = (hours: number) => new Date(Date.now() - hours * 3600_000).toISOString();

const event = (n: number, sts_type: string | null, extra = {}) => ({
  id: `event-${n}`, vessel_a_mmsi: 100 + n, vessel_b_mmsi: 200 + n, vessel_a_name: `ALPHA ${n}`, vessel_b_name: `BRAVO ${n}`,
  start_time: isoAgo(60), end_time: isoAgo(40), lat: 5 + n * 9, lon: 30 + n * 9, distance_from_port_km: 20,
  vessel_a_draft_change: null, vessel_b_draft_change: null, estimated_volume_barrels: null, status: "confirmed",
  confidence: 0.7, sts_type, ...extra,
});

const EVENTS = [
  event(0, "cargo", { oil_from_mmsi: 200, cargo_from_mmsi: 200, estimated_volume_barrels: 452_000 }),
  event(1, "fuel_supply", { oil_from_mmsi: 101 }),
  event(2, "fuel_supply", { oil_from_mmsi: 102 }),
  event(3, null),
  event(4, "gas"),
];

test.beforeEach(async ({ page }) => {
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/vessels**", (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith("/trail")) return route.fulfill({ json: { mmsi: 1, positions: [] } });
    return route.fulfill({ json: { vessels: [], total: 0 } });
  });
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/satellite/detections*", (route) =>
    route.fulfill({ json: { detections: [], total: 0, dark_total: 0, matched_total: 0 } }),
  );
  await page.route("**/api/alerts/sts-events*", (route) => route.fulfill({ json: EVENTS }));
});

async function toggle(page: Page, type: RegExp) {
  await page.getByTestId("sts-type-btn").click();
  const dialog = page.getByRole("dialog", { name: "STS event types" });
  await dialog.getByRole("checkbox", { name: type }).click();
  await dialog.getByRole("button", { name: "Close event types" }).click();
}

test("map hides fuel supply and gas ships at first and remembers the chosen types", async ({ page }) => {
  await page.goto("/map");
  const markers = page.locator(".sts-marker-wrapper");
  await expect(markers).toHaveCount(2);
  await expect(page.getByTestId("sts-type-btn")).toContainText("STS 2/5");

  await toggle(page, /Fuel supply/);
  await expect(markers).toHaveCount(4);
  await toggle(page, /Unclear/); // The event without a type
  await expect(markers).toHaveCount(3);

  await page.reload();
  await expect(markers).toHaveCount(3);
  await page.goto("/alerts");
  await expect(page.getByTestId("sts-type-btn")).toContainText("STS 3/5");
});

test("every type shows its count and exact rule", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/alerts");
  await page.getByTestId("sts-type-btn").click();
  const dialog = page.getByRole("dialog", { name: "STS event types" });
  await expect(dialog.getByRole("checkbox")).toHaveCount(7);
  await expect(dialog.getByRole("checkbox", { name: /Fuel supply \(2\).*at least 3 different tankers/ })).not.toBeChecked();
  await expect(dialog.getByRole("checkbox", { name: /Cargo transfer \(1\).*1 m or more/ })).toBeChecked();
  await expect(dialog).toContainText("12,000 DWT or less");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("event panel names the type and who gave oil", async ({ page }) => {
  await page.goto("/map");
  await page.locator(".sts-marker-wrapper").first().click({ force: true });
  await expect(page.getByTestId("sts-type")).toContainText("Cargo transfer");
  await expect(page.getByTestId("sts-type")).toContainText("from BRAVO 0");
  await expect(page.getByTestId("sts-type")).toContainText("452k bbl");
});
