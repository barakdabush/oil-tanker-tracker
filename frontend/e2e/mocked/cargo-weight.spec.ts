import { test, expect, type Page } from "@playwright/test";

const ship = (mmsi: number, name: string, cargo: object) => ({
  mmsi, name, imo: 9876543, flag: "PA", dwt: 299000, dwt_source: "registry", length: 333, beam: 60, draft: 18.5,
  last_seen: new Date().toISOString(), last_lat: 25.4, last_lon: 55.5, last_speed: 12.4, last_course: 112, ...cargo,
});

async function openShip(page: Page, name: string, mmsi: number) {
  await page.getByPlaceholder("Search Ship by Name or MMSI...").fill(name);
  await page.getByTestId(`search-result-${mmsi}`).click();
  await expect(page.locator(`h3:has-text("${name}")`)).toBeVisible();
}

test("vessel panel shows the cargo weight and where the deadweight comes from", async ({ page }) => {
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/satellite*", (route) => route.fulfill({ json: { detections: [] } }));
  await page.route("**/api/vessels/**", (route) => route.fulfill({ json: { positions: [] } }));
  await page.route("**/api/vessels?*", (route) =>
    route.fulfill({
      json: {
        vessels: [
          ship(111111111, "LOADED ONE", {
            cargo_status: "laden", cargo_tonnes: 200000, cargo_tonnes_low: 150000, cargo_tonnes_high: 250000, cargo_fill: 0.74,
          }),
          ship(222222222, "EMPTY TWO", { dwt: 48900, dwt_source: "gross_tonnage", cargo_status: "ballast", cargo_tonnes: 0, cargo_tonnes_low: 0, cargo_tonnes_high: 0, cargo_fill: 0 }),
          ship(444444444, "SAME SIZE", { dwt: 50000, dwt_source: "sister_ships", cargo_tonnes: null }),
          ship(333333333, "NO SOURCE", { dwt: null, dwt_source: null, cargo_tonnes: null }),
        ],
      },
    }),
  );
  await page.goto("/map");

  const cargo = page.getByTestId("cargo-weight");
  const deadweight = page.getByTestId("deadweight");
  await openShip(page, "LOADED ONE", 111111111);
  await expect(cargo).toContainText("≈ 200K t");
  await expect(cargo).toHaveAttribute("title", /150K–250K t/);
  await expect(deadweight).toHaveText("299K t · ship register");
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
  await openShip(page, "EMPTY TWO", 222222222);
  await expect(cargo).toContainText("Empty");
  await expect(deadweight).toHaveText("≈ 49K t · est. from tonnage");
  await openShip(page, "SAME SIZE", 444444444);
  await expect(deadweight).toHaveText("≈ 50K t · est. from same-size ships");
  await openShip(page, "NO SOURCE", 333333333);
  await expect(cargo).toHaveCount(0);
  await expect(deadweight).toHaveText("Unknown");
});
