import { test, expect } from "@playwright/test";

const isoAgo = (hours: number) => new Date(Date.now() - hours * 3600_000).toISOString();

const MMSI_A = 351000001;
const MMSI_B = 477000002;

const vessel = (mmsi: number, name: string) => ({
  mmsi, name, imo: null, ship_type: 80, flag: null, callsign: null, length: 333, beam: 60, draft: 20, dwt: 300000,
  destination: null, eta: null, last_seen: isoAgo(1), last_lat: 2.16, last_lon: 102.18, last_speed: 0.1,
  last_course: 90, is_sanctioned: false, sanctions_program: null,
});

const EVENT = {
  id: "11111111-2222-3333-4444-555555555555", vessel_a_mmsi: MMSI_A, vessel_b_mmsi: MMSI_B,
  vessel_a_name: "ATLAS PIONEER", vessel_b_name: "EASTERN GLORY", start_time: isoAgo(60), end_time: isoAgo(40),
  lat: 2.16, lon: 102.18, distance_from_port_km: 20, vessel_a_draft_change: -10, vessel_b_draft_change: 9,
  estimated_volume_barrels: 1_250_000, status: "confirmed", confidence: 0.9, cargo_transfer: "confirmed", cargo_from_mmsi: MMSI_A,
};

const sail = (from: number, to: number, load: string, from_place: string, to_place: string, silent_hours = 1) => ({
  kind: "sail", start_time: isoAgo(from), end_time: isoAgo(to), load, from_place, to_place,
  distance_nm: 900, silent_hours, place: null, draft_in: null, draft_out: null, encounters: [],
});

const stop = (from: number, to: number, place: string, encounters: object[] = []) => ({
  kind: "stop", start_time: isoAgo(from), end_time: isoAgo(to), load: "empty", place,
  draft_in: 10.5, draft_out: 10.5, distance_nm: null, silent_hours: null, encounters,
});

const JOURNEY = {
  event_id: EVENT.id, days: 14,
  meeting: {
    start_time: EVENT.start_time, end_time: EVENT.end_time, ongoing: false, place: "Melaka",
    estimated_volume_barrels: 1_250_000, confidence: 0.9,
    flow: { kind: "cargo", from_mmsi: MMSI_A, confidence: "high", reasons: ["Drafts moved in opposite directions"] },
  },
  ships: [
    {
      mmsi: MMSI_A, name: "ATLAS PIONEER", flag: "PA", dwt: 300000, sanctioned: true, role: "giver",
      source: { basis: "loaded", place: "Ras Tanura", time: isoAgo(300), remaining_nm: null },
      destination: { basis: "next_stop", place: "Fujairah", time: isoAgo(5), remaining_nm: null },
      draft_static: false, draft_before: 21, draft_after: 10.5, fill_before: 0.95, fill_after: 0.05, barrels_before: 1_900_000, barrels_after: 100_000,
      load_before: "loaded", load_after: "empty",
      steps_before: [sail(300, 60, "loaded", "Ras Tanura", "Melaka", 130)],
      steps_after: [sail(40, 5, "empty", "Melaka", "Fujairah")],
    },
    {
      mmsi: MMSI_B, name: "EASTERN GLORY", flag: "HK", dwt: 298000, sanctioned: false, role: "receiver",
      source: { basis: "departed", place: "Singapore", time: isoAgo(90), remaining_nm: null },
      destination: { basis: "declared", place: "Ningbo", time: isoAgo(-48), remaining_nm: 640 },
      draft_static: false, draft_before: 10.8, draft_after: 19.8, fill_before: 0.07, fill_after: 0.85, barrels_before: 140_000, barrels_after: 1_700_000,
      load_before: "empty", load_after: "loaded",
      steps_before: [
        stop(120, 90, "Singapore", [{
          partner_mmsi: 563000003, partner_name: "BUNKER QUEEN", partner_dwt: 6000, partner_sanctioned: false,
          start_time: isoAgo(110), end_time: isoAgo(100), verdict: "supply", cargo_from_mmsi: null,
          estimated_volume_barrels: null, draft_change: null, partner_draft_change: null, confidence: 0.3,
        }]),
        sail(90, 60, "empty", "Singapore", "Melaka"),
      ],
      steps_after: [sail(40, 1, "loaded", "Melaka", "Open sea (12.00, 110.00)")],
    },
  ],
};

test.beforeEach(async ({ page }) => {
  await page.route("**/api/**", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/vessels**", (route) => {
    const { pathname } = new URL(route.request().url());
    const mmsi = pathname.includes(String(MMSI_B)) ? MMSI_B : MMSI_A;
    if (pathname.endsWith("/trail")) return route.fulfill({ json: { mmsi, positions: [] } });
    if (pathname.endsWith(String(mmsi))) return route.fulfill({ json: vessel(mmsi, "SHIP") });
    return route.fulfill({ json: { vessels: [vessel(MMSI_A, "ATLAS PIONEER"), vessel(MMSI_B, "EASTERN GLORY")], total: 2 } });
  });
  await page.route("**/api/ports*", (route) => route.fulfill({ json: { ports: [] } }));
  await page.route("**/api/satellite/detections*", (route) =>
    route.fulfill({ json: { detections: [], total: 0, dark_total: 0, matched_total: 0 } }),
  );
  await page.route("**/api/alerts/sts-events*", (route) => route.fulfill({ json: [EVENT] }));
  await page.route("**/api/alerts/sts-events/*/journey*", (route) => route.fulfill({ json: JOURNEY }));
});

async function openJourney(page: import("@playwright/test").Page) {
  await page.goto("/map");
  const marker = page.locator(".sts-marker-wrapper").first();
  await expect(marker).toBeVisible({ timeout: 15000 });
  await marker.click({ force: true });
  await page.getByTestId("journey-btn").click();
  return page.getByRole("dialog", { name: "STS journey" });
}

test("shows both ships on one timeline from source to destination", async ({ page }) => {
  const dialog = await openJourney(page);

  await expect(dialog.getByTestId("sts-source-a")).toContainText("Ras Tanura");
  await expect(dialog.getByTestId("sts-transfer")).toContainText("1.25M bbl");
  await expect(dialog.getByTestId("sts-destination-b")).toContainText("Ningbo");
  await expect(dialog.getByTestId("sts-destination-b")).toContainText("640 nm to go");

  await expect(dialog.getByTestId("sts-step-a")).toHaveCount(2);
  await expect(dialog.getByTestId("sts-step-b")).toHaveCount(3);
  await expect(dialog.getByTestId("journey-silence")).toContainText("no signal 5d 10h");
  await expect(dialog.getByTestId("journey-meeting")).toContainText("BUNKER QUEEN");

  // Steps that overlap in time sit side by side: B's stop starts and ends within A's voyage.
  const voyageA = (await dialog.getByTestId("sts-step-a").first().boundingBox())!;
  const stopB = (await dialog.getByTestId("sts-step-b").first().boundingBox())!;
  expect(stopB.y).toBeGreaterThan(voyageA.y);
  expect(stopB.y + stopB.height).toBeLessThan(voyageA.y + voyageA.height);
  expect(stopB.x).toBeGreaterThan(voyageA.x + voyageA.width);
});

test("explains a fuel supply and shows no barrels when drafts were never updated", async ({ page }) => {
  const noCargo = {
    draft_static: true, fill_before: null, fill_after: null, barrels_before: null, barrels_after: null,
    load_before: "unknown", load_after: "unknown",
  };
  const supply = {
    ...JOURNEY,
    meeting: {
      ...JOURNEY.meeting, estimated_volume_barrels: null,
      flow: { kind: "fuel_supply", from_mmsi: MMSI_B, confidence: "high", reasons: ["EASTERN GLORY met 9 larger ships in 90 days"] },
    },
    ships: JOURNEY.ships.map((ship) => ({ ...ship, ...noCargo })),
  };
  await page.route("**/api/alerts/sts-events/*/journey*", (route) => route.fulfill({ json: supply }));
  const transfer = (await openJourney(page)).getByTestId("sts-transfer");

  await expect(transfer).toContainText("Very likely fuel supply");
  await expect(transfer.getByTestId("sts-reasons")).toContainText("met 9 larger ships");
  await expect(transfer.getByText("draft never updated")).toHaveCount(2);
  await expect(transfer).not.toContainText("bbl");
});

test("reloads the shared timeline for another period and closes on Escape", async ({ page }) => {
  const dialog = await openJourney(page);
  await expect(dialog.getByTestId("sts-transfer")).toBeVisible();

  const reload = page.waitForRequest((request) => request.url().includes("/journey?days=30"));
  await dialog.getByRole("button", { name: "±30d" }).click();
  await reload;

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("fits a phone screen", async ({ page }) => {
  // Open first: on a phone-sized map the marker itself may be off-screen.
  const dialog = await openJourney(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(dialog.getByTestId("sts-transfer")).toBeVisible();
  const overflow = await dialog.evaluate((node) =>
    Array.from(node.querySelectorAll("*")).some((el) => el.getBoundingClientRect().right > window.innerWidth + 1),
  );
  expect(overflow).toBe(false);
});
