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

// Far apart, side by side during the transfer (60 h to 40 h ago), then apart again.
const SEPARATION = Array.from({ length: 60 }, (_, i) => {
  const hoursAgo = 300 - i * 5;
  const distance_nm = hoursAgo > 60 ? (hoursAgo - 60) * 8 : hoursAgo < 40 ? (40 - hoursAgo) * 20 : 0;
  return { time: isoAgo(hoursAgo), distance_nm, estimated: hoursAgo > 200 && hoursAgo < 250 };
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
      mmsi: MMSI_A, name: "ATLAS PIONEER", flag: "PA", dwt: 300000, imo: 9234567, sanctions_program: "IRAN-EO13902",
      sanction: {
        listed_by: "US", certain: true, program: "IRAN-EO13902", listed_name: "ATLAS PIONEER", matched_on: "imo", matched_number: 9234567, confirmed_by: "imo", same_ship_mmsi: null,
        also_listed: [{ listed_by: "UK", certain: true, program: "Russia sanctions", listed_name: "ATLAS", matched_on: "imo", matched_number: 9234567, confirmed_by: "imo", same_ship_mmsi: null, measures: "Shipping sanctions", listed_since: "2025-05-09" }],
      },
      role: "giver",
      source: { basis: "loaded", place: "Ras Tanura", time: isoAgo(300), remaining_nm: null },
      destination: { basis: "next_stop", place: "Fujairah", time: isoAgo(5), remaining_nm: null },
      stops: [],
      other_identities: [{ mmsi: 613000003, name: "BAY GLOBAL", flag: "CM", first_seen: "2026-03-02T00:00:00Z", last_seen: "2026-11-09T00:00:00Z", newer: false, source: "ais" },
        { mmsi: 647000004, name: "BAY GLOBAL", flag: "MG", first_seen: "2025-06-01T00:00:00Z", last_seen: "2026-03-01T00:00:00Z", newer: false, source: "gfw" },
        { mmsi: 538000005, name: "FRONT BALDER", flag: "MH", first_seen: "2015-03-09T00:00:00Z", last_seen: "2023-03-03T00:00:00Z", newer: false, source: "gfw" },
      ],
    },
    {
      mmsi: MMSI_B, name: "EASTERN GLORY", flag: "HK", dwt: 298000, imo: null, sanctions_program: null, role: "receiver",
      source: { basis: "departed", place: "Singapore", time: isoAgo(90), remaining_nm: null },
      destination: { basis: "declared", place: "Ningbo", time: isoAgo(-48), remaining_nm: 640 },
      stops: [{ place: "Singapore", start_time: isoAgo(120), end_time: isoAgo(90) }],
    },
  ],
  sanctions_lists: [
    { listed_by: "US", ships: 1500, list_date: null, checked_at: "2026-12-30T06:00:00Z" },
    { listed_by: "UK", ships: 694, list_date: "2026-12-23", checked_at: "2026-12-30T06:00:00Z" },
  ],
  separation: SEPARATION,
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
  await page.route("**/api/alerts/sts-events/*/journey*", async (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days"));
    if (days === 30) await new Promise((done) => setTimeout(done, 700));
    await route.fulfill({ json: { ...JOURNEY, days } });
  });
});

async function openJourney(page: import("@playwright/test").Page) {
  await page.goto("/map");
  const marker = page.locator(".sts-marker-wrapper").first();
  await expect(marker).toBeVisible({ timeout: 15000 });
  await marker.click({ force: true });
  await page.getByTestId("journey-btn").click();
  return page.getByRole("dialog", { name: "STS journey" });
}

test("shows who gave to whom, the distance graph and a short timeline", async ({ page }) => {
  const dialog = await openJourney(page);

  const headline = dialog.getByTestId("sts-headline");
  await expect(headline).toContainText("Cargo transfer · very likely");
  await expect(headline).toContainText(/ATLAS PIONEER.*➜.*EASTERN GLORY/);
  await expect(headline).toContainText("1.25M bbl");

  const sanctions = dialog.getByTestId("sts-sanctions").locator("> li");
  await expect(sanctions).toHaveText([
    /ATLAS PIONEER.*SANCTIONED by the US and the UK.*on the US list as ATLAS PIONEER \(IRAN-EO13902\).*on the UK list since 9 May 2025 as ATLAS \(Russia sanctions\)/,
    /EASTERN GLORY.*Not on the US or UK list \(no IMO number/,
  ]);
  await expect(dialog.getByTestId("sanctions-lists")).toHaveText("US list checked on 30 Dec 2026 · UK list of 23 Dec 2026, checked on 30 Dec 2026");

  const identities = dialog.getByTestId("other-identities");
  await expect(identities).toContainText("Previously: BAY GLOBAL · Cameroon · MMSI 613000003 · 2 Mar 2026 – 9 Nov 2026");
  await expect(identities.getByText("FRONT BALDER")).toBeHidden();
  await identities.getByText("2 older").click();
  await expect(identities).toContainText(/FRONT BALDER · Marshall Islands .* 3 Mar 2023 · from Global Fishing Watch/);

  await expect(dialog.getByTestId("sts-route-a")).toContainText("Ras Tanura → Fujairah");
  await expect(dialog.getByTestId("sts-route-b")).toContainText("Singapore → Ningbo");

  await expect(dialog.getByRole("listitem").filter({ has: page.locator("time") })).toContainText([
    /Loaded at Ras Tanura/, /Sailed from Singapore/, /gave oil to/, /Next stop Fujairah/, /ETA.*Heading to Ningbo/,
  ]);
});

test("graph lines lie on each other during the transfer and apart before it", async ({ page }) => {
  const graph = (await openJourney(page)).getByTestId("sts-distance-graph");
  await expect(page.getByText("farthest: 1,920 nm")).toBeVisible();

  const box = (await graph.boundingBox())!;
  const hover = (share: number) => page.mouse.move(box.x + box.width * share, box.y + box.height / 2);
  await hover(0.84); // 50 h ago
  await expect(graph).toContainText("Side by side");
  await hover(0.67); // 100 h ago, during the Singapore stop
  await expect(graph).toContainText(/EASTERN GLORY\s*Singapore/);
  await expect(graph).toContainText("sailing");
});

test("explains a fuel supply in the other direction, and an unknown one", async ({ page }) => {
  const withFlow = (flow: object, roles: (string | null)[]) => ({
    ...JOURNEY,
    meeting: { ...JOURNEY.meeting, estimated_volume_barrels: null, flow },
    ships: JOURNEY.ships.map((ship, i) => ({ ...ship, role: roles[i] })),
    separation: [],
  });
  let reply = withFlow(
    { kind: "fuel_supply", from_mmsi: MMSI_B, confidence: "medium", reasons: ["EASTERN GLORY met 4 larger ships"] },
    ["receiver", "giver"],
  );
  await page.route("**/api/alerts/sts-events/*/journey*", (route) => route.fulfill({ json: reply }));
  const dialog = await openJourney(page);

  await expect(dialog.getByTestId("sts-headline")).toContainText(/Fuel supply · probably.*EASTERN GLORY.*➜.*ATLAS PIONEER/);
  await expect(dialog.getByTestId("sts-transfer")).toContainText("gave fuel to");
  await expect(dialog).toContainText("never tracked at the same time");
  const evidence = dialog.getByTestId("sts-evidence");
  await expect(evidence).toContainText("Probably");
  await expect(evidence.getByText("met 4 larger ships")).toBeVisible();

  reply = withFlow({ kind: "unknown", from_mmsi: null, confidence: null, reasons: [] }, [null, null]);
  await dialog.getByRole("button", { name: "±7d" }).click();
  await expect(dialog.getByTestId("sts-headline")).toContainText("Unclear");
  await expect(dialog.getByTestId("sts-transfer")).toContainText("who gave oil is unknown");
  await expect(evidence).toContainText("Not known");
});

test("reloads the journey for another period and closes on Escape", async ({ page }) => {
  const dialog = await openJourney(page);
  await expect(dialog.getByTestId("sts-transfer")).toBeVisible();

  const reload = page.waitForRequest((request) => request.url().includes("/journey?days=30"));
  await dialog.getByRole("button", { name: "±30d" }).click();
  await reload;
  // The old period stays readable until the new one arrives
  await expect(dialog.getByRole("status")).toBeVisible();
  await expect(dialog.getByTestId("sts-headline")).toBeVisible();
  await expect(dialog.getByRole("status")).toBeHidden();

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

test("marks the distance after a ship fell silent as an estimate", async ({ page }) => {
  // Side by side until EASTERN GLORY goes silent 30 h ago, then ATLAS PIONEER sails off at 10 kn.
  const separation = Array.from({ length: 49 }, (_, i) => {
    const hoursAgo = 54 - i;
    return { time: isoAgo(hoursAgo), distance_nm: Math.max(0, 30 - hoursAgo) * 10, estimated: hoursAgo < 30 };
  });
  let silence = { mmsi: MMSI_B, since: separation[24].time, assumed_until: separation[48].time as string | null };
  await page.route("**/api/alerts/sts-events/*/journey*", (route) =>
    route.fulfill({ json: { ...JOURNEY, separation: silence.assumed_until ? separation : separation.slice(0, 25), silence } }),
  );
  const dialog = await openJourney(page);
  await page.setViewportSize({ width: 390, height: 844 });

  const note = dialog.getByTestId("sts-silence");
  await expect(note).toContainText(/EASTERN GLORY went silent .* UTC\. After that the distance is an estimate.*about 240 nm/);
  await expect(dialog.getByText("farthest: 0 nm")).toBeVisible(); // Only what was measured
  const graph = dialog.getByTestId("sts-distance-graph");
  await expect(graph.getByText("No signal")).toBeVisible();
  await graph.scrollIntoViewIfNeeded();
  const box = (await graph.boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.8, box.y + box.height / 2);
  await expect(graph).toContainText("if EASTERN GLORY stayed in place");
  await expect(graph).toContainText(/EASTERN GLORY\s*no signal/);

  silence = { ...silence, assumed_until: null };
  await dialog.getByRole("button", { name: "±7d" }).click();
  await expect(note).toContainText("the graph stops there");
  await expect(graph.getByText("No signal")).toBeHidden();
});

test("a joined event lists its recordings and says when the amount is unknown", async ({ page }) => {
  const parts = [{ start_time: isoAgo(60), end_time: isoAgo(55) }, { start_time: isoAgo(48), end_time: isoAgo(40) }];
  const shared = { draft_basis: "shared", draft_shared_mmsi: MMSI_A, estimated_volume_barrels: null };
  await page.route("**/api/alerts/sts-events*", (route) => route.fulfill({ json: [{ ...EVENT, ...shared, meetings: parts }] }));
  await page.route("**/api/alerts/sts-events/*/journey*", (route) =>
    route.fulfill({ json: { ...JOURNEY, meeting: { ...JOURNEY.meeting, ...shared, recordings: parts } } }),
  );
  const dialog = await openJourney(page);

  for (const notes of [dialog.getByTestId("sts-counting-notes"), page.getByTestId("sts-counting-notes").first()]) {
    await expect(notes).toContainText("Amount unknown: ATLAS PIONEER met other tankers before it reported a new draft");
    await expect(notes).toContainText("One event, recorded in 2 parts");
  }
  await expect(dialog.getByTestId("sts-headline")).not.toContainText("bbl");
  await dialog.getByText("recorded in 2 parts").click();
  await expect(dialog.getByTestId("sts-counting-notes").getByRole("listitem")).toHaveCount(2);
});
