import { test, expect } from "@playwright/test";

const NOW_MS = Date.now();
const isoAgo = (hoursAgo: number) => new Date(NOW_MS - hoursAgo * 3600_000).toISOString();

const VESSEL_A = {
  mmsi: 750907000,
  name: "MT. SHELIF",
  imo: 9102241,
  ship_type: 80,
  flag: null,
  callsign: null,
  length: 340,
  beam: 56,
  draft: 10.5,
  dwt: null,
  destination: "AESHJ",
  eta: null,
  last_seen: isoAgo(1),
  last_lat: 25.713,
  last_lon: 55.091,
  last_speed: 0.1,
  last_course: 156,
  is_sanctioned: true,
  sanctions_program: "IRAN-EO13846",
  sanction: { listed_by: "US", certain: true, program: "IRAN-EO13846", listed_name: "X", matched_on: "mmsi", matched_number: 750907000, confirmed_by: "name", same_ship_mmsi: null },
};

const VESSEL_B = {
  mmsi: 996928383,
  name: "TRANSFER MATE",
  imo: null,
  ship_type: 80,
  flag: null,
  callsign: null,
  length: 190,
  beam: 32,
  draft: 8.2,
  dwt: null,
  destination: null,
  eta: null,
  last_seen: isoAgo(1),
  last_lat: 25.721,
  last_lon: 55.098,
  last_speed: 6.2,
  last_course: 85,
  is_sanctioned: false,
  sanctions_program: null,
};

const STS_EVENT = {
  id: "sts-test-001",
  vessel_a_mmsi: 750907000,
  vessel_b_mmsi: 996928383,
  start_time: isoAgo(4),
  end_time: isoAgo(2),
  lat: 25.7155,
  lon: 55.0935,
  distance_from_port_km: 18.5,
  vessel_a_draft_change: 0.5,
  vessel_b_draft_change: -0.4,
  estimated_volume_barrels: null,
  status: "detected",
  confidence: 0.4,
};

// Approach (far) -> coupled (~22m apart for 2h) -> diverging (far)
const TRAIL_A = {
  mmsi: 750907000,
  positions: [
    { time: isoAgo(5), mmsi: 750907000, latitude: 25.706, longitude: 55.086, speed: 5.0, course: 45, heading: null, draft: 10.2, source: "aishub" },
    { time: isoAgo(4), mmsi: 750907000, latitude: 25.715, longitude: 55.093, speed: 0.1, course: 150, heading: null, draft: 10.3, source: "aishub" },
    { time: isoAgo(3), mmsi: 750907000, latitude: 25.7155, longitude: 55.0935, speed: 0.0, course: 150, heading: null, draft: 10.4, source: "aishub" },
    { time: isoAgo(2), mmsi: 750907000, latitude: 25.716, longitude: 55.094, speed: 0.1, course: 155, heading: null, draft: 10.5, source: "aishub" },
    { time: isoAgo(1), mmsi: 750907000, latitude: 25.713, longitude: 55.091, speed: 0.1, course: 156, heading: null, draft: 10.5, source: "aishub" },
  ],
};

const TRAIL_B = {
  mmsi: 996928383,
  positions: [
    { time: isoAgo(5), mmsi: 996928383, latitude: 25.724, longitude: 55.086, speed: 6.0, course: 135, heading: null, draft: 8.6, source: "hormuz_now" },
    { time: isoAgo(4), mmsi: 996928383, latitude: 25.7152, longitude: 55.093, speed: 0.1, course: 150, heading: null, draft: 8.5, source: "hormuz_now" },
    { time: isoAgo(3), mmsi: 996928383, latitude: 25.71565, longitude: 55.0935, speed: 0.0, course: 150, heading: null, draft: 8.3, source: "hormuz_now" },
    { time: isoAgo(2), mmsi: 996928383, latitude: 25.71615, longitude: 55.094, speed: 0.2, course: 140, heading: null, draft: 8.2, source: "hormuz_now" },
    { time: isoAgo(1), mmsi: 996928383, latitude: 25.721, longitude: 55.098, speed: 6.2, course: 85, heading: null, draft: 8.2, source: "hormuz_now" },
  ],
};

test.describe("Map STS Close-Contact Area Highlight", () => {
  test("renders distinct vessel trails and highlights close-contact STS zone in cyan with legend and summary stat", async ({ page }) => {
    await page.route("**/api/vessels**", async (route) => {
      const { pathname } = new URL(route.request().url());
      if (pathname.endsWith("/750907000/trail")) {
        return route.fulfill({ json: TRAIL_A });
      }
      if (pathname.endsWith("/996928383/trail")) {
        return route.fulfill({ json: TRAIL_B });
      }
      if (pathname.endsWith("/750907000")) {
        return route.fulfill({ json: VESSEL_A });
      }
      if (pathname.endsWith("/996928383")) {
        return route.fulfill({ json: VESSEL_B });
      }
      return route.fulfill({ json: { vessels: [VESSEL_A, VESSEL_B] } });
    });

    await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
    await page.route("**/api/chokepoints*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/alerts/sts-events*", (route) => route.fulfill({ json: [STS_EVENT] }));
    await page.route("**/api/satellite/scenes*", (route) => route.fulfill({ json: [] }));
    await page.route("**/api/satellite/detections*", (route) =>
      route.fulfill({ json: { detections: [], total: 0, dark_total: 0, matched_total: 0 } })
    );

    await page.goto("/map");
    await expect(page.locator(".leaflet-container")).toBeVisible({ timeout: 15000 });

    const stsMarker = page.locator(".sts-marker-wrapper").first();
    await expect(stsMarker).toBeVisible({ timeout: 10000 });
    await stsMarker.click({ force: true });

    const legend = page.getByTestId("sts-trail-legend");
    await expect(legend).toBeVisible({ timeout: 10000 });
    await expect(legend).toContainText("Vessel A");
    await expect(legend).toContainText("Vessel B");
    await expect(legend).toContainText("STS Contact");

    const pairLooks = () =>
      page.evaluate(() =>
        [750907000, 996928383].map((mmsi) => {
          const { emphasis, color } = (window as any).__vesselMarkersMap.get(mmsi)?.layer.look ?? {};
          return [emphasis, color];
        })
      );
    await expect.poll(pairLooks).toEqual([["pair", "#f97316"], ["pair", "#d946ef"]]);

    const closeContactStat = page.getByTestId("sts-close-contact-stat");
    await expect(closeContactStat).toBeVisible();
    await expect(closeContactStat).toContainText("2h");
    await expect(closeContactStat).toContainText("min ");

    await expect(page.getByTestId("sanction-badge")).toHaveText("⛔ Sanctioned · US");

    const trailA = page.locator(".leaflet-sts-trail-pane-pane path.sts-trail-a");
    const trailB = page.locator(".leaflet-sts-trail-pane-pane path.sts-trail-b");
    const contactLine = page.locator(".leaflet-sts-trail-pane-pane path.sts-contact-line");
    // The recorded tracks of both ships carry direction arrows
    await expect(page.locator(".leaflet-sts-trail-pane-pane path.trail-arrows[d*='L']").first()).toBeAttached();

    await expect(trailA).toHaveCount(1);
    await expect(trailB).toHaveCount(1);
    await expect(contactLine).toHaveCount(1);

    await expect(trailA).toHaveAttribute("stroke", "#f97316");
    await expect(trailB).toHaveAttribute("stroke", "#d946ef");
    await expect(contactLine).toHaveAttribute("stroke", "#22d3ee");
  });
});
