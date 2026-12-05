import { defineConfig, devices } from '@playwright/test';

const liveBaseUrl =
  process.env.LIVE_BASE_URL ||
  (process.env.TEST_ENV === 'live' ? 'http://localhost:3002' : undefined);

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: 'html',
  use: {
    // If LIVE_BASE_URL is set, run against that external deployment without launching Next dev.
    // Otherwise fall back to docker-compose.test.yml (3002) or local mocked dev server (3333).
    baseURL: liveBaseUrl || 'http://localhost:3333',
    trace: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: liveBaseUrl
    ? undefined
    : {
        command: 'PLAYWRIGHT_TESTING=1 PORT=3333 npm run dev',
        url: 'http://localhost:3333',
        reuseExistingServer: false,
        timeout: 120 * 1000,
      },
});
