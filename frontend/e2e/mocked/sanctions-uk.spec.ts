import { test, expect, type Page } from "@playwright/test";

const MMSI = 273126530;
const IMO = 9305568;

const uk = {
  listed_by: "UK", certain: true, program: "Russia sanctions", listed_name: "SCF Baltica", matched_on: "imo", matched_number: IMO,
  confirmed_by: "imo", same_ship_mmsi: null, measures: "Shipping sanctions", listed_since: "2024-09-11", also_listed: [],
};
const us = { ...uk, listed_by: "US", program: "RUSSIA-EO14024", listed_name: "SCF BALTICA", measures: null, listed_since: null };

const UK_REASON =
  `This ship is on the UK list since 11 Sept 2024 as SCF Baltica (Russia sanctions), matched by IMO ${IMO}. The list says: shipping sanctions.`;

async function openShip(page: Page, sanction: { certain: boolean; program: string; also_listed: object[] }) {
  const ship = {
    mmsi: MMSI, name: "BREEZE", imo: IMO, ship_type: 80, last_seen: new Date().toISOString(), last_lat: 5.4, last_lon: 97, last_speed: 11,
    is_sanctioned: sanction.certain, sanctions_program: sanction.certain ? sanction.program : null, sanction,
  };
  await page.route("**/api/**", (r) => {
    const { pathname } = new URL(r.request().url());
    if (pathname.endsWith("/api/vessels")) return r.fulfill({ json: { vessels: [ship], total: 1 } });
    if (pathname.endsWith("/trail")) return r.fulfill({ json: { mmsi: MMSI, positions: [] } });
    if (pathname.endsWith("/ports")) return r.fulfill({ json: { ports: [] } });
    if (pathname.includes("/satellite")) return r.fulfill({ json: { detections: [] } });
    if (pathname.endsWith("/chokepoints") || pathname.endsWith("/sts-events")) return r.fulfill({ json: [] });
    return r.fulfill({ status: 404, json: {} });
  });
  await page.goto("/map");
  await page.getByPlaceholder("Search Ship by Name or MMSI...").fill("BREEZE");
  await page.getByTestId(`search-result-${MMSI}`).click();
}

for (const [device, width, height] of [["phone", 375, 812], ["desktop", 1280, 800]] as const) {
  test.describe(`UK sanctions of a ship, on a ${device}`, () => {
    test.use({ viewport: { width, height } });

    test("a ship on the UK list only is sanctioned, and the reason names that list", async ({ page }) => {
      await openShip(page, uk);
      await expect(page.getByTestId("sanction-badge")).toHaveText("⛔ Sanctioned · UK");
      await expect(page.getByTestId("sanction-reason")).toHaveText(UK_REASON);
    });

    test("a ship on both lists has a reason for each", async ({ page }) => {
      await openShip(page, { ...us, also_listed: [uk] });
      await expect(page.getByTestId("sanction-badge")).toHaveText("⛔ Sanctioned · US, UK");
      const reasons = page.getByTestId("sanction-reason").locator("> div");
      await expect(reasons).toHaveText([
        `This ship is on the US list as SCF BALTICA (RUSSIA-EO14024), matched by IMO ${IMO}.`, UK_REASON,
      ]);
      const box = (await reasons.last().boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      await page.screenshot({ path: test.info().outputPath("both-lists.png") });
    });

    test("the badge names only the list that is sure", async ({ page }) => {
      await openShip(page, { ...uk, also_listed: [{ ...us, certain: false, matched_on: "mmsi", matched_number: MMSI, confirmed_by: null }] });
      await expect(page.getByTestId("sanction-badge")).toHaveText("⛔ Sanctioned · UK");
      await expect(page.getByTestId("sanction-reason")).toContainText(`Possibly sanctioned: MMSI ${MMSI}, used by this ship, is on the US list`);
    });
  });
}
