import { test, expect } from "@playwright/test";

const isoAgo = (hours: number) => new Date(Date.now() - hours * 3600_000).toISOString();

const vessel = (mmsi: number, name: string) => ({
  mmsi, name, imo: null, ship_type: 80, flag: null, callsign: null, length: 333, beam: 60,
  draft: 20, dwt: 300000, destination: "JP KII", eta: null, last_seen: isoAgo(1),
  last_lat: 2.16, last_lon: 102.18, last_speed: 0.1, last_course: 90, is_sanctioned: false, sanctions_program: null,
});

const journey = (mmsi: number, name: string, giver: number, partner: number, partnerName: string) => ({
  mmsi, name, destination: "JP KII", sanctioned: false, days: 14,
  other_identities: [{ mmsi: 613000003, name: null, flag: null, first_seen: isoAgo(9000), last_seen: isoAgo(1), newer: true, source: "ais" }],
  steps: [
    {
      kind: "stop", start_time: isoAgo(80), end_time: isoAgo(18), load: "loaded", place: "Melaka", draft_in: 11, draft_out: 20,
      encounters: [{
        partner_mmsi: partner, partner_name: partnerName, partner_dwt: 299400, partner_sanctioned: false,
        start_time: isoAgo(75), end_time: isoAgo(20), verdict: "transfer", cargo_from_mmsi: giver,
        estimated_volume_barrels: 1253000, draft_change: 9, partner_draft_change: -10.5, confidence: 0.7,
      }],
      distance_nm: null, silent_hours: null,
    },
    { kind: "sail", start_time: isoAgo(18), end_time: isoAgo(1), load: "loaded", place: null, draft_in: null, draft_out: null, encounters: [], distance_nm: 180, silent_hours: 1,
      passages: [{ name: "Strait of Malacca", direction: "to East Asia", estimated: true, time: null, silent_from: isoAgo(17), silent_to: isoAgo(2), other_way_possible: true, or_ways: [["Sunda Strait"]] }] },
  ],
});

test("analyzes a vessel journey and follows the transfer partner", async ({ page }) => {
  await page.route("**/api/vessels*", (route) =>
    route.fulfill({ json: { vessels: [vessel(111000111, "BRIGHT HORIZON")], total: 1, limit: 50, offset: 0 } }),
  );
  await page.route("**/api/vessels/111000111", (route) => route.fulfill({ json: vessel(111000111, "BRIGHT HORIZON") }));
  await page.route("**/api/vessels/111000111/journey*", (route) =>
    route.fulfill({ json: journey(111000111, "BRIGHT HORIZON", 222000222, 222000222, "DHT AMAZON") }),
  );
  await page.route("**/api/vessels/222000222/journey*", (route) =>
    route.fulfill({ json: journey(222000222, "DHT AMAZON", 222000222, 111000111, "BRIGHT HORIZON") }),
  );

  await page.goto("/map?mmsi=111000111");
  await page.getByTestId("journey-btn").click();

  const dialog = page.getByRole("dialog", { name: "Vessel journey" });
  await expect(dialog.getByTestId("journey-meeting")).toContainText("received oil from");
  await expect(dialog.getByTestId("other-identities")).toContainText("Later: no name · MMSI 613000003");
  await expect(dialog.getByTestId("journey-sail")).toContainText("180 nm");
  await expect(dialog.getByTestId("journey-passage")).toContainText("Possibly passed Strait of Malacca · to East Asia");
  await expect(dialog.getByTestId("journey-passage")).toContainText("or passed Sunda Strait");

  await dialog.getByRole("button", { name: "DHT AMAZON" }).click();
  await expect(dialog.getByTestId("journey-meeting")).toContainText("gave oil to");
});
