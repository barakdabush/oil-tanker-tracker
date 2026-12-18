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


const PNG_1PX = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64"
);

const S1_PASS = {
  product_id: "S1A_IW_GRDH_1SDV_TEST.SAFE",
  mission: "sentinel-1",
  satellite: "S1A",
  acquired_at: isoAgo(3),
  cloud_cover: null,
  relation: "during",
  in_window: true,
  minutes_after_start: 60,
  minutes_outside_window: null,
  center_lat: 25.7155,
  center_lon: 55.0935,
  radius_km: 1.5,
  vessels: [
    { mmsi: 750907000, role: "a", lat: 25.7155, lon: 55.0935, x_frac: 0.49, y_frac: 0.5, sample_gap_min: 0, interpolated: false },
    { mmsi: 996928383, role: "b", lat: 25.71565, lon: 55.0935, x_frac: 0.51, y_frac: 0.49, sample_gap_min: 0, interpolated: false },
  ],
};

const S2_PASS = {
  ...S1_PASS,
  product_id: "S2B_MSIL2A_TEST.SAFE",
  mission: "sentinel-2",
  satellite: "S2B",
  acquired_at: isoAgo(2.5),
  cloud_cover: 4.2,
  minutes_after_start: 90,
};

const S1_BEFORE = {
  ...S1_PASS,
  product_id: "S1C_IW_GRDH_1SDV_BEFORE.SAFE",
  satellite: "S1C",
  acquired_at: isoAgo(6),
  relation: "before",
  in_window: false,
  minutes_after_start: -120,
  minutes_outside_window: 120,
};

function passesBody(passes: unknown[], nearbyDays: number | null = null) {
  return {
    event_id: STS_EVENT.id,
    window_start: STS_EVENT.start_time,
    window_end: STS_EVENT.end_time,
    ongoing: false,
    passes,
    nearby_days: nearbyDays,
    imagery_available: true,
    imagery_unavailable_reason: null,
    catalog_error: null,
  };
}

async function mockMap(page: import("@playwright/test").Page) {
  await page.route("**/api/vessels**", async (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith("/750907000/trail")) return route.fulfill({ json: TRAIL_A });
    if (pathname.endsWith("/996928383/trail")) return route.fulfill({ json: TRAIL_B });
    if (pathname.endsWith("/750907000")) return route.fulfill({ json: VESSEL_A });
    if (pathname.endsWith("/996928383")) return route.fulfill({ json: VESSEL_B });
    return route.fulfill({ json: { vessels: [VESSEL_A, VESSEL_B] } });
  });
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/chokepoints*", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/alerts/sts-events*", (route) => route.fulfill({ json: [STS_EVENT] }));
  await page.route("**/api/satellite/scenes*", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/satellite/detections*", (route) =>
    route.fulfill({ json: { detections: [], total: 0, dark_total: 0, matched_total: 0 } })
  );
}

async function openStsPanel(page: import("@playwright/test").Page) {
  await page.goto("/map");
  await expect(page.locator(".leaflet-container")).toBeVisible({ timeout: 15000 });
  const stsMarker = page.locator(".sts-marker-wrapper").first();
  await expect(stsMarker).toBeVisible({ timeout: 10000 });
  await stsMarker.click({ force: true });
  await expect(page.getByTestId("sts-satellite-section")).toBeVisible({ timeout: 10000 });
}

test.describe("STS satellite verification", () => {
  test("finds passes inside the STS window and shows the image with AIS markers", async ({ page }) => {
    await mockMap(page);
    const imageRequests: string[] = [];
    await page.route("**/api/satellite/sts/**", (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/passes")) {
        return route.fulfill({
          json: passesBody([S1_PASS, S2_PASS]),
        });
      }
      imageRequests.push(url.searchParams.get("product_id") || "");
      return route.fulfill({ body: PNG_1PX, contentType: "image/png" });
    });

    await openStsPanel(page);
    await page.getByTestId("sts-satellite-search").click();

    const passes = page.getByTestId("sts-satellite-pass");
    await expect(passes).toHaveCount(2);
    await expect(passes.nth(0)).toContainText("Radar");
    await expect(passes.nth(0)).toHaveAttribute("aria-checked", "true");
    await expect(passes.nth(1)).toContainText("☁ 4%");

    await expect(page.getByTestId("sts-satellite-image")).toBeVisible();
    await expect(page.getByTestId("sts-satellite-marker-a")).toBeVisible();
    await expect(page.getByTestId("sts-satellite-marker-b")).toBeVisible();
    expect(imageRequests).toContain(S1_PASS.product_id);

    await passes.nth(1).click();
    await expect(passes.nth(1)).toHaveAttribute("aria-checked", "true");
    await expect.poll(() => imageRequests).toContain(S2_PASS.product_id);
    await expect(page.getByTestId("sts-satellite-browser-link")).toHaveAttribute(
      "href",
      /browser\.dataspace\.copernicus\.eu/
    );
  });

  test("says so when no satellite passed during the transfer", async ({ page }) => {
    await mockMap(page);
    await page.route("**/api/satellite/sts/**", (route) =>
      route.fulfill({
        json: passesBody([]),
      })
    );
    await openStsPanel(page);
    await page.getByTestId("sts-satellite-search").click();
    await expect(page.getByTestId("sts-satellite-empty")).toBeVisible();
    await expect(page.getByTestId("sts-satellite-pass")).toHaveCount(0);
  });

  test("nearest before/after toggle adds clearly marked passes outside the window", async ({ page }) => {
    await mockMap(page);
    const passRequests: string[] = [];
    const imageRequests: string[] = [];
    await page.route("**/api/satellite/sts/**", (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/passes")) {
        const nearby = url.searchParams.get("include_nearby") === "true";
        passRequests.push(nearby ? "nearby" : "window");
        return route.fulfill({ json: passesBody(nearby ? [S1_BEFORE] : [], nearby ? 3 : null) });
      }
      imageRequests.push(url.search);
      return route.fulfill({ body: PNG_1PX, contentType: "image/png" });
    });

    await openStsPanel(page);
    await page.getByTestId("sts-satellite-search").click();
    await expect(page.getByTestId("sts-satellite-empty")).toContainText("nearest passes");
    await expect(page.getByTestId("sts-satellite-pass")).toHaveCount(0);

    await page.getByTestId("sts-satellite-nearby-toggle").check();
    const pass = page.getByTestId("sts-satellite-pass");
    await expect(pass).toHaveCount(1);
    await expect(pass).toHaveAttribute("data-relation", "before");
    await expect(pass).toContainText("2h before start");
    await expect(page.getByTestId("sts-satellite-empty")).toBeVisible();
    await expect(page.getByTestId("sts-satellite-outside-badge")).toContainText("OUTSIDE STS WINDOW");
    await expect.poll(() => imageRequests.join(" ")).toContain("include_nearby=true");
    expect(passRequests).toEqual(["window", "nearby"]);

    await page.getByTestId("sts-satellite-nearby-toggle").uncheck();
    await expect(page.getByTestId("sts-satellite-pass")).toHaveCount(0);
  });
});
