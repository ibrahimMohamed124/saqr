import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/live-preview",
  use: { baseURL: "http://127.0.0.1:3101", trace: "retain-on-failure" },
  projects: [
    { name: "mobile-chromium", use: { ...devices["Pixel 7"], browserName: "chromium" } },
    { name: "mobile-webkit", use: { ...devices["iPhone 13"], browserName: "webkit" } },
  ],
  webServer: {
    command: "npm run dev -- --hostname 127.0.0.1 --port 3101",
    url: "http://127.0.0.1:3101",
    reuseExistingServer: false,
    timeout: 120000,
    env: { NEXT_PUBLIC_API_MODE: "live", NEXT_PUBLIC_LIVE_SCAN_PREVIEW_ENABLED: "true", NEXT_PUBLIC_API_BASE_URL: "http://127.0.0.1:3101/test-api/v1" },
  },
});
