import { test, expect, type Page } from "@playwright/test";

const OLD = 613442805;
const NEW = 631010156;
const DAY = 86_400_000;
const at = (daysAgo: number) => new Date(Date.now() - daysAgo * DAY).toISOString();
const fix = (mmsi: number, daysAgo: number, latitude: number, longitude: number) => ({ mmsi, time: at(daysAgo), latitude, longitude, speed: 11 });

const POSITIONS = [
  fix(OLD, 40.4, 25.2, 57.5), fix(OLD, 40.2, 24.8, 58.6), fix(OLD, 40, 24, 60),
  fix(NEW, 9, 6, 94), fix(NEW, 8.8, 5.8, 95.5), fix(NEW, 8.6, 5.4, 97),
];
const ROUTE = [[24, 60], [21, 61.5], [8, 76], [5.6, 80], [5.8, 92], [6, 94]];
const SHIP = {
  mmsi: NEW, name: "TASSOS", imo: 9408695, ship_type: 80, length: 275, beam: 48, dwt: 160000,
  last_seen: at(8.6), last_lat: 5.4, last_lon: 97, last_speed: 11, operational_state: "in_transit_laden",
};

async function openShip(page: Page, route: number[][] | null) {
  const asked: { legs: { hours: number }[] }[] = [];
  await page.route("**/api/**", (r) => {
    const { pathname } = new URL(r.request().url());
    if (pathname.endsWith("/trail"))
      return r.fulfill({ json: { mmsi: NEW, positions: POSITIONS, joined: [{ mmsi: OLD, name: "BAY GLOBAL", probable: true }] } });
    if (pathname.endsWith("/estimated-routes")) {
      asked.push(r.request().postDataJSON());
      return r.fulfill({ json: { routes: [route] } });
    }
    if (pathname.endsWith("/api/vessels"))
      return r.fulfill({ json: { vessels: [SHIP], total: 1, also_seen_as: { [NEW]: "BAY GLOBAL" } } });
    if (pathname.endsWith("/ports")) return r.fulfill({ json: { ports: [] } });
    if (pathname.includes("/satellite")) return r.fulfill({ json: { detections: [] } });
    if (pathname.endsWith("/chokepoints") || pathname.endsWith("/sts-events")) return r.fulfill({ json: [] });
    return r.fulfill({ status: 404, json: {} });
  });
  await page.goto("/map");
  await page.getByPlaceholder("Search Ship by Name or MMSI...").fill("BAY GLOBAL");
  const result = page.getByTestId(`search-result-${NEW}`);
  await expect(result).toContainText("Also seen as BAY GLOBAL");
  await result.click();
  await expect(page.locator(`path.animated-dash-line-${NEW}`)).toHaveCount(2); // Nothing recorded across the silence
  return asked;
}

const fitTrail = (page: Page) =>
  page.evaluate((mmsi) => {
    const map = (window as any).__vesselMarkersMap.get(mmsi).layer._map;
    map.stop();
    map.fitBounds([[3, 56], [27, 98]], { padding: [20, 40], animate: false });
    const { left, top } = map.getContainer().getBoundingClientRect();
    const p = map.latLngToContainerPoint([14.5, 68.75]); // Halfway along one leg of the estimate
    return { x: left + p.x, y: top + p.y };
  }, NEW);

test.describe("One ship under two MMSIs, on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("draws a dashed estimate across the silence and explains it", async ({ page }) => {
    const asked = await openShip(page, ROUTE);
    await expect(page.locator("path.estimated-route")).toHaveCount(1);
    expect(asked[0].legs).toHaveLength(1);
    expect(Math.round(asked[0].legs[0].hours / 24)).toBe(31);

    const notes = page.getByTestId("trail-notes");
    await notes.scrollIntoViewIfNeeded();
    await expect(notes).toContainText(`Includes MMSI ${OLD} (BAY GLOBAL). Probably the same ship (matched by IMO).`);
    await expect(notes).toContainText(`No signal for 31 days. MMSI changed from ${OLD} to ${NEW}.`);
    const box = (await notes.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(390);

    const popup = page.getByTestId("estimated-route-popup");
    await expect(async () => {
      const { x, y } = await fitTrail(page);
      await page.touchscreen.tap(x, y);
      await expect(popup).toBeVisible({ timeout: 1500 });
    }).toPass({ timeout: 20000 });
    await expect(popup).toContainText("Estimated route, not recorded");
    await expect(popup).toContainText("No signal for 31 days.");
    await expect(popup).toContainText("Probably the same ship (matched by IMO)");
  });

  test("leaves the silence open when no sea route fits", async ({ page }) => {
    const asked = await openShip(page, null);
    await expect.poll(() => asked.length).toBeGreaterThan(0);
    await expect(page.getByTestId("trail-notes")).toContainText("No signal for 31 days.");
    await expect(page.locator("path.estimated-route")).toHaveCount(0);
  });
});
