import { test, expect, type Page, type WebSocketRoute } from "@playwright/test";

const HERE = { last_lat: 25, last_lon: 55 };
const PER_DEGREE_PX = (256 * 2 ** 11) / 360;

const ship = (mmsi: number, eastPx: number, extra: object = {}) => ({
  mmsi, name: `SHIP ${mmsi}`, imo: null, flag: "PA", length: 183, beam: 32, draft: 10, dwt: null, dwt_source: null,
  cargo_status: "ballast", cargo_fill: 0, last_speed: 12, last_course: 90, last_heading: 0,
  last_seen: new Date().toISOString(), operational_state: "in_transit_ballast",
  tanker_type: null, tanker_type_source: null, size_class: "MR",
  last_lat: HERE.last_lat, last_lon: HERE.last_lon + eastPx / PER_DEGREE_PX, ...extra,
});

async function openMap(page: Page, vessels: object[], zoom = 11) {
  await page.route((url) => url.pathname.startsWith("/api/"), (route) => route.fulfill({ json: [] }));
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/vessels/**", (route) => route.fulfill({ json: { positions: [], joined: [] } }));
  await page.route("**/api/vessels?*", (route) => route.fulfill({ json: { vessels, total: vessels.length } }));
  await page.goto("/map");
  await page.waitForFunction((n) => (window as any).__vesselMarkersMap?.size === n, vessels.length, { timeout: 20000 });
  await setZoom(page, zoom);
}

async function setZoom(page: Page, zoom: number) {
  await page.evaluate(
    ([lat, lon, z]) => [...(window as any).__vesselMarkersMap.values()][0].layer._map.setView([lat, lon], z, { animate: false }),
    [HERE.last_lat, HERE.last_lon, zoom],
  );
  // The canvas draws in the next frame
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

/** Colour of the ship canvas at an offset from a ship, as [r, g, b, a]. */
const pixel = (page: Page, mmsi: number, dx: number, dy: number) =>
  page.evaluate(
    ([id, x, y]) => {
      const { layer } = (window as any).__vesselMarkersMap.get(id);
      const { _ctx: ctx, _bounds: bounds, _container: canvas } = layer._renderer;
      const scale = canvas.width / bounds.getSize().x;
      const at = layer._point.subtract(bounds.min).add([x, y]).multiplyBy(scale);
      return [...ctx.getImageData(Math.round(at.x), Math.round(at.y), 1, 1).data];
    },
    [mmsi, dx, dy],
  );

const look = (page: Page, mmsi: number) =>
  page.evaluate((id) => {
    const { layer } = (window as any).__vesselMarkersMap.get(id);
    return { ...layer.look, drawn: layer._length };
  }, mmsi);

async function clickAt(page: Page, mmsi: number, dx = 0, dy = 0) {
  const at = await page.evaluate((id) => {
    const { layer } = (window as any).__vesselMarkersMap.get(id);
    const box = layer._map.getContainer().getBoundingClientRect();
    const p = layer._map.latLngToContainerPoint(layer.getLatLng());
    return { x: box.left + p.x, y: box.top + p.y };
  }, mmsi);
  await page.mouse.click(at.x + dx, at.y + dy);
}

test("ships are dots when zoomed out, and drawn by size from zoom 9", async ({ page }) => {
  await openMap(page, [ship(1, 0, { size_class: "VLCC" }), ship(2, 100, { size_class: "Small" })], 8);
  expect((await look(page, 1)).drawn).toBeNull();
  expect((await look(page, 1)).dot).toBeGreaterThan((await look(page, 2)).dot);
  await setZoom(page, 9);
  expect((await look(page, 1)).drawn).toBeGreaterThan((await look(page, 2)).drawn);
  await setZoom(page, 11);
  expect((await look(page, 1)).drawn).toBe(46);
  expect((await look(page, 2)).drawn).toBe(13);
});

test("the hull fills from the stern, and the bow points where the ship is heading", async ({ page }) => {
  const big = { size_class: "VLCC", tanker_type: null };
  await openMap(page, [
    ship(1, -120, { ...big, cargo_fill: 0.5, cargo_status: "laden" }),
    ship(2, 0, { ...big, cargo_fill: 0.5, cargo_status: "laden", last_heading: 180 }),
    ship(3, 120, big),
  ]);
  const isGreen = ([r, g, , a]: number[]) => a > 250 && g > 150 && r < 60;
  expect(isGreen(await pixel(page, 1, 0, 5))).toBe(true);
  expect(isGreen(await pixel(page, 1, 0, -5))).toBe(false);
  expect(isGreen(await pixel(page, 2, 0, 5))).toBe(false);
  expect(isGreen(await pixel(page, 2, 0, -5))).toBe(true);
  expect(isGreen(await pixel(page, 3, 0, 5))).toBe(false);
});

test("a stopped ship keeps its last direction, and its course is not used", async ({ page }) => {
  const stopped = { last_speed: 0.1, last_course: 77 };
  await openMap(page, [
    ship(1, 0, { ...stopped, last_heading: 200 }),
    ship(2, 60, { ...stopped, last_heading: null }),
    ship(3, 120, { last_heading: null }),
  ]);
  expect((await look(page, 1)).bow).toBe(200);
  expect((await look(page, 2)).bow).toBeNull();
  expect((await look(page, 3)).bow).toBe(90);
});

test("only a sure sanctions match gets the red edge", async ({ page }) => {
  const match = { listed_by: "US", program: "IRAN", listed_name: "X", matched_on: "mmsi", matched_number: 2, same_ship_mmsi: null };
  await openMap(page, [
    ship(1, 0, { is_sanctioned: true, sanction: { ...match, certain: true } }),
    ship(2, 100, { is_sanctioned: false, sanction: { ...match, certain: false } }),
    ship(3, 200),
  ]);
  expect([(await look(page, 1)).sanction, (await look(page, 2)).sanction, (await look(page, 3)).sanction]).toEqual([
    "certain", "possible", null,
  ]);
});

test("the colour switch shows the type and is remembered", async ({ page }) => {
  await openMap(page, [ship(1, 0, { tanker_type: "lng", tanker_type_source: "registry" }), ship(2, 100)]);
  expect((await look(page, 1)).color).toBe("#10b981");
  await page.getByTestId("ship-shapes-toggle").click();
  await expect(page.getByTestId("ship-shape-legend")).toContainText("LNG");
  await page.getByTestId("ship-colour-type").click();
  await expect.poll(async () => (await look(page, 1)).color).toBe("#c084fc");
  expect((await look(page, 2)).color).toBe("#94a3b8");
  await page.reload();
  await page.waitForFunction(() => (window as any).__vesselMarkersMap?.size === 2);
  await expect.poll(async () => (await look(page, 1)).color).toBe("#c084fc");
});

test("berths and anchorages keep their sign without an element per ship", async ({ page }) => {
  await openMap(page, [
    ship(1, 0, { operational_state: "at_port", last_speed: 0 }),
    ship(2, 100, { operational_state: "anchored_waiting", last_speed: 0, state_reason: "nav_anchored_locked_anomaly" }),
  ], 12);
  expect(await look(page, 1)).toMatchObject({ badge: "berth", color: "#38bdf8", anomaly: false });
  expect(await look(page, 2)).toMatchObject({ badge: "anchor", color: "#f59e0b", anomaly: true });
  await expect(page.locator(".leaflet-vessel-pane .leaflet-marker-icon, .vessel-state-div-icon")).toHaveCount(0);
});

test("a click near a small ship picks the nearest one, and the panel says how the type is known", async ({ page }) => {
  await openMap(page, [
    ship(1, 0, { size_class: "VLCC", tanker_type: "crude", tanker_type_source: "size", dwt: null }),
    ship(2, 30, { size_class: "Small", tanker_type: "lpg", tanker_type_source: "name" }),
  ]);
  await clickAt(page, 2, 7, 2);
  await expect(page.getByTestId("ship-type")).toContainText("LPG");
  await expect(page.getByTestId("ship-type")).toContainText("from its name");
  await expect(page.getByTestId("ship-size")).toContainText("As a Small tanker");
  expect((await look(page, 2)).emphasis).toBe("selected");
  await expect(async () => {
    await setZoom(page, 11);
    await clickAt(page, 1);
    await expect(page.getByTestId("ship-type")).toContainText("Crude oil", { timeout: 1000 });
  }).toPass({ timeout: 15000 });
  await expect(page.getByTestId("ship-type")).toContainText("probably, from its size");
  await expect(page.getByTestId("ship-size")).toContainText("VLCC · from its length");
});

test("a live position turns and moves the ship at once, and older data does not undo it", async ({ page }) => {
  // In dev mode the page connects twice and closes the first connection, so send to every one
  const sockets: WebSocketRoute[] = [];
  await page.routeWebSocket(/\/api\/ws\/vessels/, (ws) => void sockets.push(ws));
  await openMap(page, [ship(1, 0)]);
  const latitude = () => page.evaluate(() => (window as any).__vesselMarkersMap.get(1).layer.getLatLng().lat);
  await expect(async () => {
    const update = {
      type: "POSITION_UPDATE", mmsi: 1, lat: 25.01, lon: 55, speed: 11, course: 40, heading: 135, source: "test",
      timestamp: new Date().toISOString(),
    };
    for (const ws of sockets) ws.send(JSON.stringify(update));
    await expect.poll(async () => (await look(page, 1)).bow, { timeout: 1000 }).toBe(135);
  }).toPass({ timeout: 15000 });
  expect(await latitude()).toBe(25.01);
  await page.getByTestId("ship-colour-type").click();
  await expect.poll(async () => (await look(page, 1)).color).toBe("#94a3b8");
  expect((await look(page, 1)).bow).toBe(135);
  expect(await latitude()).toBe(25.01);
});

test("types and sizes can be hidden, but never the selected ship", async ({ page }) => {
  await openMap(page, [
    ship(1, 0, { tanker_type: "crude", size_class: "VLCC" }), ship(2, 100, { tanker_type: "lpg" }), ship(3, 200),
  ]);
  const shown = () => page.evaluate(() => [...(window as any).__vesselMarkersMap.keys()].sort());
  await page.getByTestId("ship-shapes-toggle").click();
  await page.getByTestId("ship-kind-lpg").click();
  await expect.poll(shown).toEqual([1, 3]);
  await page.getByTestId("ship-size-VLCC").click();
  await expect.poll(shown).toEqual([3]);
  await expect(page.getByTestId("ship-kind-crude")).toContainText("1");
  await expect(page.getByTestId("ship-filter-reset")).toHaveText("2 hidden · Show all");
  await page.getByTestId("ship-filter-reset").click();
  await expect.poll(shown).toEqual([1, 2, 3]);

  await clickAt(page, 1);
  await expect(page.getByTestId("ship-type")).toContainText("Crude oil");
  await page.getByTestId("ship-kind-crude").click();
  await page.getByTestId("ship-kind-unknown").click();
  await expect.poll(shown).toEqual([1, 2]);
});

test("sanctioned only shows the sure matches, also ones past the ship limit, and combines with size", async ({ page }) => {
  const sanctioned = { is_sanctioned: true };
  const loaded = [ship(1, 0, { ...sanctioned, size_class: "VLCC" }), ship(2, 100)];
  await openMap(page, loaded);
  // Only the server's sanctioned list has ship 3, as when the ship limit cut it off
  await page.route((url) => url.searchParams.get("sanctioned_only") === "true", (route) =>
    route.fulfill({ json: { vessels: [loaded[0], ship(3, 200, sanctioned)], total: 2 } }),
  );
  const shown = () => page.evaluate(() => [...(window as any).__vesselMarkersMap.keys()].sort());
  await page.getByTestId("ship-sanctioned-only").click();
  await expect.poll(shown).toEqual([1, 3]);
  await page.getByTestId("ship-size-VLCC").click();
  await expect.poll(shown).toEqual([3]);
  await page.getByTestId("ship-filter-reset").click();
  await expect.poll(shown).toEqual([1, 2, 3]);
});

test("a newer live position does not hide a new status from the list", async ({ page }) => {
  const sockets: WebSocketRoute[] = [];
  await page.routeWebSocket(/\/api\/ws\/vessels/, (ws) => void sockets.push(ws));
  // Silent for 7 hours; the live report is a minute newer than the stored one
  const stored = Date.now() - 7 * 3600_000;
  const silent = { last_seen: new Date(stored).toISOString() };
  const vessels = [
    ship(1, 0, { ...silent, operational_state: "in_transit_laden" }),
    ship(2, 100, { ...silent, operational_state: "in_transit_laden" }),
    ship(3, 200, { operational_state: "in_transit_laden" }),
  ];
  await openMap(page, vessels);
  await expect(async () => {
    for (const ws of sockets) {
      for (const mmsi of [1, 2, 3]) {
        const timestamp = new Date((mmsi === 3 ? Date.now() : stored) + 60_000).toISOString();
        ws.send(JSON.stringify({ type: "POSITION_UPDATE", mmsi, lat: 25.01, lon: 55, speed: 11, course: 40, heading: 135, timestamp }));
      }
    }
    await expect.poll(async () => (await look(page, 3)).bow, { timeout: 1000 }).toBe(135);
  }).toPass({ timeout: 15000 });

  Object.assign(vessels[0], { operational_state: "out_of_range" });
  Object.assign(vessels[1], { operational_state: "dark", is_sanctioned: true, tanker_type: "crude" });
  Object.assign(vessels[2], { operational_state: "at_port", cargo_fill: 0.5 });
  await setZoom(page, 9);
  await expect.poll(async () => (await look(page, 1)).color).toBe("#64748b");
  expect(await look(page, 2)).toMatchObject({ color: "#ef4444", sanction: "certain", kind: "crude", bow: 135 });
  expect(await look(page, 3)).toMatchObject({ color: "#38bdf8", badge: "berth", fill: 0.5, bow: 135 });
  expect(await page.evaluate(() => (window as any).__vesselMarkersMap.get(2).layer.getLatLng().lat)).toBe(25.01);
});

test("a ship without a known speed is not shown as stopped in port", async ({ page }) => {
  // Not classified yet, so the status comes from the speed
  const fresh = { operational_state: null, last_heading: null };
  await openMap(page, [
    ship(1, 0, { ...fresh, last_speed: null }), ship(2, 100, { ...fresh, last_speed: 0.2 }), ship(3, 200, { ...fresh, last_speed: 9 }),
  ]);
  expect(await look(page, 1)).toMatchObject({ color: "#64748b", badge: null, bow: null });
  expect(await look(page, 2)).toMatchObject({ color: "#38bdf8", badge: "berth" });
  expect(await look(page, 3)).toMatchObject({ color: "#10b981", badge: null });
  await clickAt(page, 1);
  const panel = page.locator(".detail-panel-shell");
  await expect(panel).toContainText("Speed Unknown");
  await expect(panel).toContainText("— kn");
});

test("crude ships carry an oil drop, not a cross, and it stays whole on a half full hull", async ({ page }) => {
  const crude = { tanker_type: "crude", size_class: "VLCC", cargo_status: "laden" };
  await openMap(page, [ship(1, -100, { ...crude, cargo_fill: 1 }), ship(2, 0, { ...crude, cargo_fill: 0.5 }), ship(3, 100, { ...crude, cargo_fill: 0 })]);
  const isGreen = ([r, g]: number[]) => g > 130 && r < 60;
  // Round part of the drop, on both sides of its middle line
  for (const dx of [-3, 0, 3]) {
    expect(isGreen(await pixel(page, 1, dx, 3))).toBe(false);
    expect(isGreen(await pixel(page, 2, dx, 3))).toBe(false);
    expect(isGreen(await pixel(page, 3, dx, 3))).toBe(true);
  }
  // Beside its point, and towards the bow, there is no bar and no pipe
  for (const [dx, dy] of [[-4, -6], [4, -6], [0, -14]]) {
    expect(isGreen(await pixel(page, 1, dx, dy))).toBe(true);
    expect(isGreen(await pixel(page, 3, dx, dy))).toBe(false);
  }
});
