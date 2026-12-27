import { test, expect, type Page } from "@playwright/test";

const STARTED = new Date(Date.now() - 5 * 3_600_000).toISOString();

/** Alerts API with an in-memory rule list that accepts only the key "good-key". */
async function mockAlertsApi(page: Page) {
  const rules = [
    { id: 1, metric: "port_wait_hours", target_id: null, target_name: null, direction: "any", threshold: 6, unit: "absolute", enabled: true },
  ];
  const alerts = [
    { id: 1, rule_id: 1, metric: "port_wait_hours", target_id: 7, target_name: "Cristobal", current_value: 24, baseline_value: 14.9, started_at: STARTED, resolved_at: null as string | null },
    { id: 2, rule_id: 1, metric: "port_wait_hours", target_id: 8, target_name: "Mersin", current_value: 4, baseline_value: 68.9, started_at: STARTED, resolved_at: STARTED },
  ];
  await page.route("**/api/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/api/alerts/chokepoints", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/ports?*", (route) =>
    route.fulfill({ json: { total: 1, ports: [{ id: 7, name: "Cristobal" }] } })
  );
  await page.route("**/api/alerts/triggered*", (route) => {
    const onlyOpen = route.request().url().includes("days=0");
    return route.fulfill({ json: alerts.filter((a) => !onlyOpen || a.resolved_at === null) });
  });
  await page.route("**/api/alerts/rules**", async (route) => {
    const request = route.request();
    if (request.method() === "GET") return route.fulfill({ json: rules });
    if (request.headers().authorization !== "Bearer good-key") return route.fulfill({ status: 401, json: {} });
    if (request.method() === "POST") {
      const body = request.postDataJSON();
      rules.push({ ...body, id: 2, target_name: "Cristobal", enabled: true });
      alerts.push({ ...alerts[0], id: 3, rule_id: 2, metric: body.metric, current_value: 40, baseline_value: 20 });
      return route.fulfill({ status: 201, json: rules[1] });
    }
    const rule = rules.find((r) => request.url().endsWith(`/${r.id}`))!;
    if (request.method() === "DELETE") {
      rules.splice(rules.indexOf(rule), 1);
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: Object.assign(rule, request.postDataJSON()) });
  });
}

test.beforeEach(async ({ page }) => {
  await mockAlertsApi(page);
  await page.goto("/alerts");
});

test("shows both values with their unit and period, and counts open alerts in the menu", async ({ page }) => {
  const openAlert = page.getByTestId("triggered-alert").first();
  await expect(openAlert).toContainText("Cristobal");
  await expect(openAlert).toContainText("Alert started 5 hours ago");
  await expect(openAlert.getByTestId("alert-current")).toHaveText("↑ 24.0 hours last 7 days");
  await expect(openAlert.getByTestId("alert-before")).toHaveText("14.9 hours 7 days before");
  await expect(openAlert).toHaveAttribute("href", "/ports?port_id=7");
  await expect(page.getByTestId("open-alerts-badge")).toHaveText("1");

  await expect(page.getByText("Mersin")).toBeHidden();
  await page.getByText("Ended in the last 7 days (1)").click();
  await expect(page.getByText("Mersin")).toBeVisible();
});

test("groups alerts under their subject, the biggest change first", async ({ page }) => {
  const alert = (id: number, metric: string, target_name: string, current_value: number, baseline_value: number) =>
    ({ id, rule_id: 1, metric, target_id: id, target_name, current_value, baseline_value, started_at: STARTED, resolved_at: null });
  await page.route("**/api/alerts/triggered*", (route) =>
    route.fulfill({
      json: [
        alert(1, "port_wait_hours", "Small rise", 24, 18),
        alert(2, "chokepoint_transits", "Some strait", 30, 20),
        alert(3, "port_wait_hours", "Big drop", 4, 40),
      ],
    })
  );
  await page.reload();

  const groups = page.getByTestId("alert-group");
  await expect(groups.getByRole("heading")).toHaveText(["⏱️ Port wait time", "🚢 Strait traffic"]);
  await expect(groups.first().getByTestId("triggered-alert")).toContainText(["Big drop", "Small rise"]);
});

test("adds an alert after asking for the admin key once", async ({ page }) => {
  await page.getByRole("button", { name: "Add or edit alerts" }).click();
  await page.getByLabel("What to watch").selectOption("port_waiting_ships");
  await page.getByLabel("Where").selectOption({ label: "Cristobal" });
  await page.getByLabel("Direction").selectOption("up");
  await page.getByLabel("By at least").fill("50");
  await page.getByLabel("Unit").selectOption("percent");
  await page.getByRole("button", { name: "Add alert", exact: true }).click();

  await page.getByLabel("Admin key").fill("bad-key");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Wrong admin key")).toBeVisible();
  await page.getByLabel("Admin key").fill("good-key");
  await page.getByRole("button", { name: "Save" }).click();

  const added = page.getByTestId("alert-rule").nth(1);
  await expect(added).toContainText("Ships waiting at port · Cristobal ↑ rises by");
  await expect(added.getByRole("spinbutton")).toHaveValue("50");
  await expect(page.getByTestId("open-alerts-badge")).toHaveText("2");

  // The key is remembered: pausing does not ask again
  await added.getByRole("button", { name: "Pause" }).click();
  await expect(added.getByRole("button", { name: "Resume" })).toBeVisible();

  await added.getByRole("spinbutton").fill("75");
  await added.getByRole("spinbutton").press("Enter");
  await expect(added.getByRole("spinbutton")).toHaveValue("75");

  page.on("dialog", (dialog) => dialog.accept());
  await added.getByRole("button", { name: /Delete/ }).click();
  await expect(page.getByTestId("alert-rule")).toHaveCount(1);
});
