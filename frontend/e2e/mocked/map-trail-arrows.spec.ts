import { test, expect, type Page } from "@playwright/test";

const HOUR = 3_600_000;
const start = Date.now() - 80 * HOUR;
const fix = (hours: number, latitude: number, longitude: number, speed: number) => ({
  time: new Date(start + hours * HOUR).toISOString(), latitude, longitude, speed,
});

// Sails east, waits at anchor, is silent for 30 hours, then sails back west further north
const EASTWARD = Array.from({ length: 11 }, (_, i) => fix(i, 25, 54 + i * 0.1, 10));
const WAITING = Array.from({ length: 40 }, (_, i) => fix(11 + i * 0.25, 25 + (i % 2) * 0.004, 55 + (i % 3) * 0.004, 0.2));
const WESTWARD = Array.from({ length: 11 }, (_, i) => fix(51 + i, 25.4, 55 - i * 0.1, 10));
const TRAIL = [...EASTWARD, ...WAITING, ...WESTWARD];
const LAST = TRAIL[TRAIL.length - 1];

async function openTrail(page: Page) {
  test.slow(); // the first load compiles the map
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/vessels*", (route) =>
    route.fulfill({ json: { vessels: [{
      mmsi: 555555, name: "MOCKED_MMSI", last_seen: LAST.time, last_lat: LAST.latitude, last_lon: LAST.longitude, last_speed: 10,
    }] } }),
  );
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/satellite*", (route) => route.fulfill({ json: { detections: [] } }));
  await page.route("**/api/vessels/*/trail*", (route) => route.fulfill({ json: { positions: TRAIL } }));
  await page.route("**/api/vessels/estimated-routes", (route) => route.fulfill({ json: { routes: [null] } }));

  await page.goto("/map");
  await page.getByPlaceholder("Search Ship by Name or MMSI...").fill("MOCKED");
  await page.locator("text=MOCKED_MMSI").click();
  await expect(page.locator("path.animated-dash-line-555555").first()).toBeAttached({ timeout: 20_000 });
}

type Arrow = { lat: number; lon: number; x: number; y: number; east: number };

/** Read each arrow from the drawn line: where it is and which way it points. */
const readArrows = (page: Page) =>
  page.evaluate((): Arrow[] => {
    const map = (window as any).__vesselMarkersMap.get(555555).layer._map;
    const d = document.querySelector("path.trail-arrows")!.getAttribute("d")!;
    const size = map.getSize();
    const shapes = d.split("M").filter((part) => part.includes("L"))
      .map((part) => part.split("L").map((xy) => xy.trim().split(/[ ,]+/).map(Number)));
    // Leaflet cuts lines at the edge of the view, so only arrows well inside it are whole
    const whole = shapes.filter((shape) => shape.length === 3 && shape.every((xy) => {
      const p = map.layerPointToContainerPoint(xy);
      return p.x > 0 && p.x < size.x && p.y > 0 && p.y < size.y;
    }));
    return whole.map(([a, tip, b]) => {
      const { lat, lng } = map.layerPointToLatLng(tip);
      return { lat, lon: lng, x: tip[0], y: tip[1], east: tip[0] - (a[0] + b[0]) / 2 };
    });
  });

/** Move the map and return its arrows. Retried while the app's own fit to the trail is still moving. */
async function arrowsAt(page: Page, lat: number, lon: number, zoom: number) {
  await expect(async () => {
    await page.evaluate(([y, x, z]) => {
      (window as any).__vesselMarkersMap.get(555555).layer._map.setView([y, x], z, { animate: false });
    }, [lat, lon, zoom]);
    await page.waitForTimeout(700);
    const held = await page.evaluate(() => (window as any).__vesselMarkersMap.get(555555).layer._map.getZoom());
    expect(held).toBe(zoom);
  }).toPass();
  return readArrows(page);
}

for (const [device, viewport] of [["desktop", { width: 1280, height: 720 }], ["phone", { width: 375, height: 812 }]] as const) {
  test(`arrows point the way the ship sailed, only where it moved (${device})`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await openTrail(page);

    // The whole trail, then closer to the eastward voyage
    for (const [lat, lon, zoom] of [[25.2, 54.5, 8], [25, 54.5, 10]]) {
      const arrows = await arrowsAt(page, lat, lon, zoom);
      expect(arrows.length).toBeGreaterThan(0);
      for (const arrow of arrows) {
        // Every arrow is on one of the two voyages, none in the silence between them
        const onEastward = Math.abs(arrow.lat - 25) < 0.02;
        expect(onEastward || Math.abs(arrow.lat - 25.4) < 0.02).toBe(true);
        if (onEastward) expect(arrow.east).toBeGreaterThan(4);
        else expect(arrow.east).toBeLessThan(-4);
      }
      for (const [i, a] of arrows.entries()) {
        for (const b of arrows.slice(i + 1)) expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(30);
      }
    }
  });
}

test("a waiting ship gets no arrows, and arrows take no clicks", async ({ page }) => {
  await openTrail(page);
  // Close up on the anchorage: only the voyage that ends here, west of it, may have arrows
  for (const arrow of await arrowsAt(page, 25.002, 55.004, 13)) expect(arrow.lon).toBeLessThan(55);

  const [arrow] = await arrowsAt(page, 25, 54.5, 10);
  const point = await page.evaluate(({ lat, lon }) => {
    const map = (window as any).__vesselMarkersMap.get(555555).layer._map;
    const p = map.latLngToContainerPoint([lat, lon]);
    const box = map.getContainer().getBoundingClientRect();
    return { x: box.left + p.x, y: box.top + p.y };
  }, arrow);
  await page.mouse.click(point.x, point.y);
  await expect(page.getByTestId("trail-timestamp-popup")).toBeVisible();
});
