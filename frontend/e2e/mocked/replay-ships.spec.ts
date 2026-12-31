import { test, expect, type Page } from "@playwright/test";

const START = Date.UTC(2026, 11, 20) / 1000;
const HOUR = 3600;
const KM_PER_DEGREE = 111.195;
/** Degrees of latitude sailed in `hours` at `knots`. */
const sailed = (hours: number, knots = 12) => (hours * knots * 1.852) / KM_PER_DEGREE;

type Point = [number, number, number, number | null, number | null];
const track = (mmsi: number, points: Point[], extra: object = {}) => ({
  mmsi, name: `SHIP ${mmsi}`, ship_type: 80, flag: "PA", dwt: null, dwt_source: null, tanker_type: null, size_class: "MR",
  operational_state: "at_port", is_sanctioned: false, sanction: null, points, ...extra,
});

async function openReplay(page: Page, vessels: object[], zoom = 11) {
  const live = {
    mmsi: 99, name: "LIVE", last_seen: new Date().toISOString(), last_lat: 25, last_lon: 55, last_speed: 0,
    tanker_type: "lng", size_class: "MR",
  };
  await page.route((url) => url.pathname.startsWith("/api/"), (route) => route.fulfill({ json: [] }));
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/vessels/**", (route) => route.fulfill({ json: { positions: [], joined: [] } }));
  await page.route("**/api/vessels?*", (route) => route.fulfill({ json: { vessels: [live], total: 1 } }));
  await page.route("**/api/vessels/replay?*", (route) =>
    route.fulfill({ json: {
      start_time: new Date(START * 1000).toISOString(), end_time: new Date((START + 12 * HOUR) * 1000).toISOString(), hours: 12,
      bbox: { lat_min: 24, lon_min: 54, lat_max: 26, lon_max: 56 }, vessel_count: vessels.length, total_points: 10,
      truncated: false, vessels,
    } }),
  );
  await page.goto("/map");
  await page.waitForFunction(() => (window as any).__vesselMarkersMap?.size === 1, null, { timeout: 20000 });
  await page.evaluate((z) => {
    const map = (window as any).__vesselMarkersMap.get(99).layer._map;
    map.setView([25, 55], z, { animate: false });
  }, zoom);
  await page.getByTestId("replay-toggle-btn").click();
  await page.waitForFunction(() => (window as any).__replayMarkersMap?.size > 0);
  await page.getByTestId("replay-play-pause").click();
}

async function seek(page: Page, hours: number) {
  await page.getByTestId("replay-scrubber").fill(String(START + hours * HOUR));
}

const looks = (page: Page) =>
  page.evaluate(() =>
    Object.fromEntries(
      [...(window as any).__replayMarkersMap].map(([mmsi, layer]: any) => [mmsi, { ...layer.look, drawn: layer._length }]),
    ),
  );

test("the replay draws ships by type and size, and nothing that is not known of the past", async ({ page }) => {
  const still: Point[] = [[START, 25, 55, 0, 10], [START + HOUR, 25, 55, 0, 20]];
  const match = { listed_by: "US", program: "IRAN", listed_name: "X", matched_on: "mmsi", matched_number: 2, same_ship_mmsi: null };
  await openReplay(page, [
    track(1, still, { tanker_type: "crude", size_class: "VLCC", is_sanctioned: true, sanction: { ...match, certain: true } }),
    track(2, [[START, 25.05, 55, 12, 0], [START + HOUR, 25.05 + sailed(1), 55, 12, 0]], { sanction: { ...match, certain: false } }),
    track(3, [[START, 25.1, 55, null, null]], { size_class: "Small" }),
  ]);
  await seek(page, 0);
  await expect.poll(async () => Object.keys(await looks(page)).length).toBe(3);
  const drawn = await looks(page);
  expect(drawn[1]).toMatchObject({ kind: "crude", drawn: 46, sanction: "certain", color: "#f59e0b", fill: null, badge: null });
  expect(drawn[2]).toMatchObject({ kind: "unknown", drawn: 23, sanction: "possible", color: "#10b981", fill: null, badge: null });
  expect(drawn[3]).toMatchObject({ drawn: 13, color: "#64748b", bow: null });

  const legend = page.getByTestId("map-legend");
  await expect(legend).toContainText("Ships in the replay3");
  const [legendBox, controlsBox] = [await legend.boundingBox(), await page.getByTestId("replay-controls").boundingBox()];
  expect(legendBox!.y + legendBox!.height).toBeLessThanOrEqual(controlsBox!.y);
  await expect(legend).toContainText("Speed unknown");
  await expect(legend).not.toContainText("At Berth");
  await page.getByTestId("ship-shapes-toggle").click();
  await expect(page.getByTestId("ship-kind-crude")).toContainText("1");
  await expect(page.getByTestId("ship-kind-lng")).toContainText("0");
  await expect(page.getByTestId("ship-shape-legend")).not.toContainText("Half");

  await page.getByTestId("ship-colour-type").click();
  await expect.poll(async () => (await looks(page))[1].color).toBe("#f97316");
  await page.getByTestId("ship-kind-crude").click();
  await expect.poll(async () => Object.keys(await looks(page))).toEqual(["2", "3"]);
  await expect(page.getByTestId("ship-filter-reset")).toHaveText("1 hidden · Show all");
});

test("the bow follows the course, turns the short way and stays when the ship stops", async ({ page }) => {
  const north = 25 + sailed(1);
  await openReplay(page, [
    // Turns from 350 to 10 degrees, then lies still while its course is noise
    track(1, [
      [START, 25, 55, 12, 350], [START + HOUR, north, 55, 12, 10], [START + 2 * HOUR, north + sailed(1), 55, 0, 200],
      [START + 3 * HOUR, north + sailed(1), 55, 0.3, 90],
    ]),
    // Sends no course (360): the track tells, which goes north
    track(2, [[START, 25, 55.1, null, 360], [START + HOUR, north, 55.1, null, 360]]),
    // Never moved, so its direction is not known
    track(3, [[START, 25, 55.2, 0.2, 120], [START + 3 * HOUR, 25.0001, 55.2, 0.1, 310]]),
  ]);
  const bow = async (mmsi: number) => (await looks(page))[mmsi]?.bow;
  await seek(page, 0.25);
  await expect.poll(() => bow(1)).toBeCloseTo(355, 0);
  expect(await bow(2)).toBeCloseTo(0, 0);
  expect((await looks(page))[2].color).toBe("#10b981");
  expect(await bow(3)).toBeNull();
  await seek(page, 0.75);
  await expect.poll(() => bow(1)).toBeCloseTo(5, 0);
  await seek(page, 2.5);
  await expect.poll(() => bow(1)).toBe(10);
  expect((await looks(page))[1].color).toBe("#f59e0b");
});

test("ships in the replay are dots when zoomed out, and can be selected", async ({ page }) => {
  await openReplay(page, [track(1, [[START, 25, 55, 0, 0], [START + 12 * HOUR, 25, 55, 0, 0]], { tanker_type: "lpg" })], 8);
  expect((await looks(page))[1].drawn).toBeNull();
  const at = await page.evaluate(() => {
    const layer = (window as any).__replayMarkersMap.get(1);
    const box = layer._map.getContainer().getBoundingClientRect();
    const point = layer._map.latLngToContainerPoint(layer.getLatLng());
    return { x: box.left + point.x, y: box.top + point.y };
  });
  await page.mouse.move(at.x + 3, at.y);
  await expect(page.locator(".leaflet-tooltip")).toHaveText("SHIP 1 · 0.0 knLPG · MR");
  await page.mouse.click(at.x + 3, at.y);
  await expect.poll(async () => (await looks(page))[1].emphasis).toBe("selected");
  await expect(page.getByTestId("ship-type")).toContainText("LPG");
});
