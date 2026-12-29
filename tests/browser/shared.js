// Steps and lists used with the pretended and with the virtual printer.
import { test, expect, heading } from './klippantry.js';

export const FILE = 'klippantry/klipper-skew-correction.cfg';

export const choose = (page) => test.step('When I open "Skew correction" and choose Install', async () => {
  await page.getByRole('searchbox').fill('skew correction');
  await page.getByRole('link', { name: /^Skew correction \(built-in\)/ }).click();
  await page.getByRole('link', { name: 'Install', exact: true }).click();
  await expect(heading(page, 'Install Skew correction (built-in)')).toBeVisible();
});

export const start = (page) => test.step('And I trust the author and start the installation', async () => {
  await page.getByRole('checkbox', { name: /^I trust the authors/ }).check();
  await page.getByRole('button', { name: 'Install now' }).click();
});

export const remove = (page) => test.step('When I remove it again', async () => {
  await page.getByRole('link', { name: 'Back to installed add-ons' }).click();
  // The pretended Klipper folder counts as Kalico, so that one is listed, too.
  const row = page.locator('.row.between.top').filter({ hasText: 'Skew correction' });
  await row.getByRole('button', { name: 'Remove' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Remove' }).click();
});

// Feature, path in the address, name in the menu and heading. An error on any of them fails the test.
export const PAGES = [
  ['V1', 'vibration', 'Vibration'], ['M1', 'motors', 'Motors'], ['H1', 'thermal', 'Heat and Warp'],
  ['C6', 'calibrate', 'Calibration'], ['K3', 'care', 'Maintenance'], ['D1', 'health', 'Health'],
  ['S1', 'store', 'Add-on Store'],
];
export const openPages = async (page) => {
  for (const [id, path, name] of PAGES) {
    await test.step(`When I choose "${name}", then its page opens (${id})`, async () => {
      await page.getByRole('navigation').getByRole('link', { name, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`/${path}$`));
      await expect(heading(page, name)).toBeVisible();
      await expect(page.getByText('Loading…')).toBeHidden();
    });
  }
};
