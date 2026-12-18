import { defineConfig } from "@playwright/test";

const baseURL = "http://127.0.0.1:18763";

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  use: {
    baseURL,
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  },
  webServer: {
    command: "python e2e/serve.py",
    url: baseURL + "/api/health",
    reuseExistingServer: false,
  },
});
