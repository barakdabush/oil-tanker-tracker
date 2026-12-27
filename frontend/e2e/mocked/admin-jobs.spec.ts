import { test, expect, type Page } from "@playwright/test";

/** An API without data, whose jobs accept only the key "good-key". Returns the jobs that were started. */
async function mockApi(page: Page) {
  const startedJobs: string[] = [];
  await page.route("**/api/**", (route) => {
    const request = route.request();
    if (request.method() !== "POST") return route.fulfill({ status: 404, json: {} });
    if (request.headers().authorization !== "Bearer good-key") return route.fulfill({ status: 401, json: {} });
    startedJobs.push(new URL(request.url()).pathname);
    return route.fulfill({ json: { status: "running" } });
  });
  await page.route("**/api/global-oil-features/snapshots*", (route) => route.fulfill({ json: [] }));
  return startedJobs;
}

test.use({ viewport: { width: 375, height: 812 } });

test("market recalculation starts only with the right admin key", async ({ page }) => {
  const startedJobs = await mockApi(page);
  await page.goto("/market");
  await page.getByTestId("market-tools-btn").click();
  await page.getByRole("button", { name: /Recalculate Market Features/ }).click();

  await page.getByLabel("Admin key").fill("bad-key");
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page.getByText("Wrong admin key")).toBeVisible();
  expect(startedJobs).toEqual([]);

  await page.getByLabel("Admin key").fill("good-key");
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page.getByLabel("Admin key")).toHaveCount(0);
  expect(startedJobs).toEqual(["/api/global-oil-features/recalculate"]);
});

test("refreshing the news needs no key and starts no job", async ({ page }) => {
  const startedJobs = await mockApi(page);
  await page.goto("/news");
  const reloaded = page.waitForRequest("**/api/news/summary");
  await page.getByRole("button", { name: "↻ Refresh" }).click();
  await reloaded;

  await expect(page.getByLabel("Admin key")).toHaveCount(0);
  expect(startedJobs).toEqual([]);

  await page.getByRole("button", { name: "Pipeline tools" }).click();
  await page.getByRole("button", { name: /Recompute Full Pipeline/ }).click();
  await expect(page.getByLabel("Admin key")).toBeVisible();
});
