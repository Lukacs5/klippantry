import { test, expect, firstVisit, heading } from '../klippantry.js';

const step = test.step;
// Path in the address, name in the menu, heading. An error on any of them fails the test.
const PAGES = [
  ['V1', 'vibration', 'Vibration'], ['M1', 'motors', 'Motors'], ['H1', 'thermal', 'Heat and Warp'],
  ['C6', 'calibrate', 'Calibration'], ['K3', 'care', 'Maintenance'], ['D1', 'health', 'Health'],
  ['S1', 'store', 'Add-on Store'],
];

test('Every page opens from the menu', { tag: PAGES.map(([id]) => `@${id}`) }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/klippantry-settings');
  for (const [id, path, name] of PAGES) {
    await step(`When I choose "${name}", then its page opens (${id})`, async () => {
      await page.getByRole('navigation').getByRole('link', { name, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`/${path}$`));
      await expect(heading(page, name)).toBeVisible();
      await expect(page.getByText('Loading…')).toBeHidden();
    });
  }
});

test('Every page opens by its address', { tag: PAGES.map(([id]) => `@${id}`) }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  for (const [id, path, name] of PAGES) {
    await step(`When I open /${path}, then I see "${name}" (${id})`, async () => {
      await page.goto(`/${path}`);
      await expect(heading(page, name)).toBeVisible();
    });
  }
});
