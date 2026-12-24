import { test, expect } from "@playwright/test";

const LAST_HEARD = new Date(Date.now() - 30 * 3_600_000).toISOString();

const CASES = [
  { reason: "changed_mmsi", state: "out_of_range", badge: "MMSI CHANGED", label: "Now Uses Another MMSI" },
  { reason: "probably_changed_mmsi", state: "dark", badge: "EXTENDED DARK", label: "Silent · Probably Changed MMSI" },
];

test.describe("A record whose ship went on under another MMSI, on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  for (const { reason, state, badge, label } of CASES) {
    test(`${reason} is shown as ${badge}`, async ({ page }) => {
      const ship = {
        mmsi: 613442805, name: "BAY GLOBAL", ship_type: 80, last_seen: LAST_HEARD, last_lat: 5.4, last_lon: 97, last_speed: 11,
        operational_state: state, state_reason: reason, state_since: LAST_HEARD,
      };
      await page.route("**/api/**", (r) => {
        const { pathname } = new URL(r.request().url());
        if (pathname.endsWith("/api/vessels")) return r.fulfill({ json: { vessels: [ship], total: 1 } });
        if (pathname.endsWith("/trail")) return r.fulfill({ json: { mmsi: ship.mmsi, positions: [] } });
        if (pathname.endsWith("/ports")) return r.fulfill({ json: { ports: [] } });
        if (pathname.includes("/satellite")) return r.fulfill({ json: { detections: [] } });
        if (pathname.endsWith("/chokepoints") || pathname.endsWith("/sts-events")) return r.fulfill({ json: [] });
        return r.fulfill({ status: 404, json: {} });
      });
      await page.goto("/map");
      await page.getByPlaceholder("Search Ship by Name or MMSI...").fill("BAY GLOBAL");
      await page.getByTestId(`search-result-${ship.mmsi}`).click();
      await expect(page.getByText(new RegExp(`^${badge}`))).toBeVisible();
      await expect(page.getByText(label)).toBeAttached();
    });
  }
});
