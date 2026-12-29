import { test, expect, firstVisit, heading, PASSWORD } from '../klippantry.js';

const step = test.step;
const login = async (page, password) => {
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
};

test('A1 Choose a password on the first visit', { tag: '@A1' }, async ({ page, klippantry }) => {
  await step('Given a new Klippantry', async () => {
    await page.goto('/store');
    await expect(page.getByText('Welcome! Choose a password.')).toBeVisible();
  });
  await step('When I type a wrong setup code', async () => {
    await page.getByLabel('Setup code').fill('0000-0000-0000');
    await page.getByLabel('New password').fill(PASSWORD);
    await page.getByRole('button', { name: 'Create password' }).click();
  });
  await step('Then I am told so and stay outside', async () => {
    await expect(page.getByText('This setup code is not correct.')).toBeVisible();
    await expect(heading(page, 'Add-on Store')).toBeHidden();
  });
  await step('When I type the code the installer printed', async () => {
    await page.getByLabel('Setup code').fill(klippantry.code);
    await page.getByRole('button', { name: 'Create password' }).click();
  });
  await step('Then the store opens', () => expect(heading(page, 'Add-on Store')).toBeVisible());
});

test('A2 Log out and log in again', { tag: '@A2' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/klippantry-settings');
  await step('When I log out', () => page.getByRole('button', { name: 'Log out' }).click());
  await step('Then I am asked for the password', () => expect(page.getByLabel('Password')).toBeVisible());
  await step('When I log in with a wrong password', () => login(page, 'not-this-one'));
  await step('Then I am told so', () => expect(page.getByText('This password is not correct.')).toBeVisible());
  await step('When I log in with my password', () => login(page, PASSWORD));
  await step('Then I am back on the page I left', () => expect(page.getByRole('button', { name: 'Log out' })).toBeVisible());
});

test('A3 Change the password', { tag: '@A3' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/klippantry-settings');
  await step('When I change the password', async () => {
    await page.getByRole('button', { name: 'Change password' }).click();
    await page.getByLabel('Present password').fill(PASSWORD);
    await page.getByLabel('New password').fill('another-1234');
    await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
  });
  await step('Then the page confirms it', () => expect(page.getByText('Password changed')).toBeVisible());
  await step('When I log out and use the old password', async () => {
    await page.getByRole('button', { name: 'Log out' }).click();
    await login(page, PASSWORD);
  });
  await step('Then it is refused', () => expect(page.getByText('This password is not correct.')).toBeVisible());
  await step('When I use the new password', () => login(page, 'another-1234'));
  await step('Then I am inside', () => expect(page.getByRole('button', { name: 'Log out' })).toBeVisible());
});

test.describe('with two printers', () => {
  test.use({ options: ['--printers', '2'] });

  test('A5 Switch between printers', { tag: '@A5' }, async ({ page, klippantry }) => {
    await step('Given a Klippantry with two printers', async () => {
      await page.goto('/');
      await expect(page.getByText('Select Printer')).toBeVisible();
    });
    await step('When I choose Printer B and open its motors', async () => {
      await page.getByText('Printer B').click();
      await page.getByRole('link', { name: 'Motors' }).click();
    });
    await firstVisitHere(page, klippantry);
    await step('And I apply a motor current', async () => {
      await page.getByRole('button', { name: 'Apply' }).click();
      await page.getByRole('dialog').getByRole('button', { name: 'Apply' }).click();
    });
    await step('Then only Printer B gets the command', async () => {
      await expect.poll(async () => (await klippantry.asked('printer.gcode.script', 'b')).length).toBe(1);
      expect(await klippantry.asked('printer.gcode.script', 'a')).toEqual([]);
    });
  });
});

const firstVisitHere = (page, klippantry) => step('And I set the first password', async () => {
  await page.getByLabel('Setup code').fill(klippantry.code);
  await page.getByLabel('New password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Create password' }).click();
  await expect(heading(page, 'Motors')).toBeVisible();
});
