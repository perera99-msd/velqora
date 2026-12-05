import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.PLAYWRIGHT_PORT ?? 3100);
const artifactPort = Number(process.env.PLAYWRIGHT_ARTIFACT_PORT ?? 3001);
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${port}`;
const artifactOrigin =
  process.env.NEXT_PUBLIC_ARTIFACT_ORIGIN ?? `http://127.0.0.1:${artifactPort}`;

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    baseURL,
    trace: "retain-on-failure",
  },
  webServer: process.env.PLAYWRIGHT_SKIP_WEBSERVER
    ? undefined
    : [
        {
          command: `npx next dev -p ${port} -H 127.0.0.1`,
          url: baseURL,
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
          env: {
            NEXT_PUBLIC_API_BASE_URL:
              process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000",
            NEXT_PUBLIC_APP_ORIGIN: baseURL,
            NEXT_PUBLIC_ARTIFACT_ORIGIN: artifactOrigin,
            NEXT_PUBLIC_TURNSTILE_SITE_KEY: "mock-turnstile-site-key",
            NEXT_PUBLIC_ANALYTICS_MODE: "noop",
          },
        },
        {
          command: `npx next dev -p ${artifactPort} -H 127.0.0.1`,
          url: `${artifactOrigin}/artifact-viewer`,
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
          env: {
            NEXT_DIST_DIR: ".next-artifact",
            NEXT_PUBLIC_APP_ORIGIN: baseURL,
            NEXT_PUBLIC_ARTIFACT_ORIGIN: artifactOrigin,
          },
        },
      ],
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
