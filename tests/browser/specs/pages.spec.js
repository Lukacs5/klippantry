import { test, expect, firstVisit, heading } from '../klippantry.js';
import { PAGES, openPages } from '../shared.js';

const tag = PAGES.map(([id]) => `@${id}`);

test('Every page opens from the menu', { tag }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/klippantry-settings');
  await openPages(page);
});

test('Every page opens by its address', { tag }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  for (const [id, path, name] of PAGES) {
    await test.step(`When I open /${path}, then I see "${name}" (${id})`, async () => {
      await page.goto(`/${path}`);
      await expect(heading(page, name)).toBeVisible();
    });
  }
});
