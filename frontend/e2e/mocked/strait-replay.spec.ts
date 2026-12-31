import { test, expect } from "@playwright/test";

const DAY = "2026-12-26";
const at = (hour: number) => Date.parse(`${DAY}T00:00:00Z`) / 1000 + hour * 3600;
const iso = (hour: number) => new Date(at(hour) * 1000).toISOString();

/** A tanker that sails over the line of Dover in two hours around `hour`. */
const ship = (mmsi: number, hour: number, inward: boolean) => ({
  mmsi, name: `SHIP ${mmsi}`, ship_type: 80, flag: "PA", dwt: null, dwt_source: null, tanker_type: null, size_class: "MR",
  operational_state: null, is_sanctioned: false, sanction: null,
  points: [-1, 0, 1].map((h) => {
    const east = inward ? h : -h;
    return [at(hour + h), 51.0 + east * 0.15, 1.48 + east * 0.25, 12, null];
  }),
});

const REPLAY = {
  id: 9, name: "Dover Strait", inward_label: "into the North Sea", outward_label: "into the Channel",
  line: [[51.17, 1.3], [50.84, 1.66]], inward_side: [51.09, 1.56], outward_side: [50.92, 1.4],
  start_time: iso(0), end_time: iso(24), few_heard: false,
  passages: [
    { mmsi: 1, passed_at: iso(6), inward: true, silence_hours: 0.5 },
    { mmsi: 2, passed_at: iso(12), inward: false, silence_hours: 9 },
  ],
  vessels: [ship(1, 6, true), ship(2, 12, false)],
};

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/chokepoints/9/replay*", (route) => route.fulfill({ json: REPLAY }));
});

test("the counters go up when a ship passes, and only counted ships are shown", async ({ page }) => {
  await page.goto(`/map?strait=9&day=${DAY}`);
  const inward = page.getByTestId("count-inward");
  const outward = page.getByTestId("count-outward");
  await expect(inward).toContainText("/ 1");
  await page.getByRole("button", { name: "Pause replay" }).click();

  const seek = (hour: number) => page.getByTestId("replay-scrubber").fill(String(at(hour)));
  const colors = () =>
    page.evaluate(() => Object.fromEntries([...(window as any).__replayMarkersMap].map(([mmsi, m]: any) => [mmsi, m.look.color])));

  await seek(5.5);
  await expect(inward).toHaveText("0 / 1into the North Sea");
  expect(await colors()).toEqual({ 1: "#cbd5e1" });

  await seek(6.5);
  await expect(inward).toHaveText("1 / 1into the North Sea");
  await expect(outward).toHaveText("0 / 1into the Channel");
  expect(await colors()).toEqual({ 1: "#0891b2" });

  await seek(12.5);
  await expect(outward).toHaveText("1 / 1into the Channel");
  await expect(page.getByTestId("last-passage")).toContainText("SHIP 2, into the Channel · not heard for 9 h");

  const box = await page.getByTestId("strait-replay").boundingBox();
  expect(box!.width).toBeLessThanOrEqual(375);
});

test("a failed replay says so instead of showing zero", async ({ page }) => {
  await page.route("**/api/chokepoints/9/replay*", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/map?strait=9");
  await expect(page.getByText("The replay could not be loaded.")).toBeVisible();
  await expect(page.getByTestId("count-inward")).toHaveCount(0);
});

test("a ship that passed while silent stays on the map, marked as an estimate", async ({ page }) => {
  // Heard 5 h before the line and again 6 h after it: 11 hours of silence
  const silent = {
    ...ship(3, 12, false),
    points: [[at(7), 51.15, 1.73, 10, null], [at(18), 50.85, 1.23, 10, null]],
  };
  const replay = { ...REPLAY, passages: [{ mmsi: 3, passed_at: iso(12), inward: false, silence_hours: 11 }], vessels: [silent] };
  await page.route("**/api/chokepoints/9/replay*", (route) => route.fulfill({ json: replay }));
  await page.route("**/api/vessels/estimated-routes", (route) =>
    route.fulfill({ json: { routes: [[[51.15, 1.73], [51.0, 1.48], [50.85, 1.23]]] } })
  );
  await page.goto(`/map?strait=9&day=${DAY}`);
  await page.getByRole("button", { name: "Pause replay" }).click();
  const marker = () =>
    page.evaluate(() => {
      const m = (window as any).__replayMarkersMap.get(3);
      return m ? { ...m.getLatLng(), opacity: m.look.opacity } : null;
    });

  await page.getByTestId("replay-scrubber").fill(String(at(12)));
  await expect(page.getByTestId("estimate-note")).toBeVisible();
  await expect.poll(async () => (await marker())?.opacity).toBe(0.65);
  const atLine = (await marker())!;
  // It is at the line at the time it was counted, not 6 hours' worth of the way off
  expect(Math.abs(atLine.lat - 51.0)).toBeLessThan(0.05);
  await expect(page.locator("path.estimated-route")).toHaveCount(1);

  await page.getByTestId("replay-scrubber").fill(String(at(7)));
  expect((await marker())!.opacity).toBe(1);
  // No ship is passing then, so no route is drawn
  await expect(page.locator("path.estimated-route")).toHaveCount(0);
});
