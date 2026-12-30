import { test, expect, type Page } from "@playwright/test";

const OLD = 613442805;
const NEW = 631010156;

async function openShip(page: Page, certain: boolean, changes = {}) {
  const sanction = {
    listed_by: "US", certain, program: "IRAN-EO13902", listed_name: "BAY GLOBAL", matched_on: "imo", matched_number: 9408695, same_ship_mmsi: OLD, ...changes,
  };
  const ship = {
    mmsi: NEW, name: "TASSOS", imo: null, ship_type: 80, last_seen: new Date().toISOString(), last_lat: 5.4, last_lon: 97, last_speed: 11,
    is_sanctioned: certain, sanctions_program: certain ? sanction.program : null, sanction,
  };
  await page.route("**/api/**", (r) => {
    const { pathname } = new URL(r.request().url());
    if (pathname.endsWith("/api/vessels")) return r.fulfill({ json: { vessels: [ship], total: 1 } });
    if (pathname.endsWith("/trail")) return r.fulfill({ json: { mmsi: NEW, positions: [] } });
    if (pathname.endsWith("/journey"))
      return r.fulfill({ json: { mmsi: NEW, name: ship.name, destination: null, sanctioned: certain, sanction, days: 14, steps: [] } });
    if (pathname.endsWith("/ports")) return r.fulfill({ json: { ports: [] } });
    if (pathname.includes("/satellite")) return r.fulfill({ json: { detections: [] } });
    if (pathname.endsWith("/chokepoints") || pathname.endsWith("/sts-events")) return r.fulfill({ json: [] });
    return r.fulfill({ status: 404, json: {} });
  });
  await page.goto("/map");
  await page.getByPlaceholder("Search Ship by Name or MMSI...").fill("TASSOS");
  await page.getByTestId(`search-result-${NEW}`).click();
}

test.describe("Sanctions of a ship that changed its MMSI, on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("a sure match is shown as sanctioned, with the reason", async ({ page }) => {
    await openShip(page, true);
    await expect(page.getByTestId("sanction-badge")).toHaveText("⛔ Sanctioned · US");
    await expect(page.getByTestId("sanction-reason")).toHaveText(
      `The same ship as MMSI ${OLD}, on the US list as BAY GLOBAL (IRAN-EO13902), matched by IMO 9408695.`
    );
  });

  test("a probable match is only possibly sanctioned, on the panel and in the journey", async ({ page }) => {
    await openShip(page, false);
    await expect(page.getByTestId("sanction-badge")).toHaveText("Possibly sanctioned");
    const reason = page.getByTestId("sanction-reason");
    await expect(reason).toHaveText(
      `Possibly sanctioned: Probably the same ship as MMSI ${OLD}, on the US list as BAY GLOBAL (IRAN-EO13902), matched by IMO 9408695.`
    );
    const box = (await reason.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(390);

    await page.getByRole("button", { name: /journey/i }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("TASSOS · possibly sanctioned");
    await expect(dialog.getByTestId("sanction-reason")).toContainText(`Probably the same ship as MMSI ${OLD}`);
  });

  test("a match by MMSI alone is only possibly sanctioned, and says why", async ({ page }) => {
    await openShip(page, false, { matched_on: "mmsi", matched_number: NEW, same_ship_mmsi: null, confirmed_by: null });
    await expect(page.getByTestId("sanction-badge")).toHaveText("Possibly sanctioned");
    await expect(page.getByTestId("sanction-reason")).toHaveText(
      `Possibly sanctioned: MMSI ${NEW}, used by this ship, is on the US list as BAY GLOBAL (IRAN-EO13902). ` +
        "No IMO, name or call sign confirms it, and an MMSI can pass to another ship."
    );
  });
});
