import { test, expect } from "@playwright/test";

const HOUR = 3_600_000;
const time = (hoursAgo: number) => new Date(Date.now() - hoursAgo * HOUR).toISOString();
const ship = (mmsi: number, name: string, lat: number) => ({
  mmsi, name, last_seen: time(0), last_lat: lat, last_lon: 55, last_speed: 10,
});
const TRAIL = Array.from({ length: 11 }, (_, i) => ({ time: time(10 - i), latitude: 25, longitude: 54 + i * 0.1, speed: 10 }));

test("'Only this ship' leaves one ship and its path on the map", async ({ page }) => {
  test.slow(); // the first load compiles the map
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/vessels*", (route) =>
    route.fulfill({ json: { vessels: [ship(555555, "PICKED_SHIP", 25), ship(666666, "OTHER_SHIP", 25.3)] } }),
  );
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/satellite*", (route) => route.fulfill({ json: { detections: [] } }));
  await page.route("**/api/vessels/*/trail*", (route) => route.fulfill({ json: { positions: TRAIL } }));

  await page.goto("/map");
  await page.getByPlaceholder("Search Ship by Name or MMSI...").fill("PICKED");
  await page.locator("text=PICKED_SHIP").click();
  await expect(page.locator("path.animated-dash-line-555555").first()).toBeAttached({ timeout: 20_000 });

  const onMap = () => page.evaluate(() => [...(window as any).__vesselMarkersMap.keys()].sort());
  await expect.poll(onMap).toEqual([555555, 666666]);

  const toggle = page.getByTestId("only-this-ship");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect.poll(onMap).toEqual([555555]);
  await expect(page.locator("path.animated-dash-line-555555").first()).toBeAttached();

  await toggle.click();
  await expect.poll(onMap).toEqual([555555, 666666]);
});
