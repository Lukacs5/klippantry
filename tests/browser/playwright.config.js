import { defineConfig } from '@playwright/test';

export default defineConfig({
  projects: [
    { name: 'pretended', testDir: 'specs', timeout: 60_000 },
    // Needs Docker: npx playwright test --project virtual
    { name: 'virtual', testDir: 'virtual', timeout: 240_000 },
  ],
  expect: { timeout: 15_000 },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  // A test that passes only the second time is reported as flaky, not hidden.
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 2 : undefined,
  // Every step with its time, on the console and in playwright-report/.
  reporter: [['list', { printSteps: true }], ['html', { open: 'never' }]],
  use: {
    viewport: { width: 1280, height: 900 },
    locale: 'en-US',
    actionTimeout: 10_000,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
