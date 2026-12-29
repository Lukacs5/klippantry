import { test, expect, firstVisit, heading } from '../klippantry.js';

const step = test.step;

test('E3 Emergency stop reaches the printer during a print', { tag: '@E3' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  await step('And the printer is printing', () => klippantry.change({ printing: 'printing' }));
  await step('When I press Emergency Stop', () => page.getByRole('button', { name: 'Emergency Stop' }).click());
  await step('Then the printer is told to stop', () => expect.poll(async () => (await klippantry.asked('printer.emergency_stop')).length).toBe(1));
});

test('M1 Try another motor current', { tag: '@M1' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/motors');
  await step('Then the driver and its current are shown', async () => {
    await expect(heading(page, 'Motors')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'stepper_x' })).toBeVisible();
    await expect(page.getByText('0.80 A').first()).toBeVisible();
  });
  await step('And I cannot choose more than half above the configured current', () => expect(page.getByLabel('Current for stepper_x')).toHaveAttribute('max', '1.20'));
  await step('When I choose 0.60 A but do not confirm', async () => {
    await page.getByLabel('Current for stepper_x').fill('0.6');
    await page.getByRole('button', { name: 'Apply' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
  });
  await step('Then the printer gets no command', async () => expect(await klippantry.asked('printer.gcode.script')).toEqual([]));
  await step('When I confirm', async () => {
    await page.getByRole('button', { name: 'Apply' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Apply' }).click();
  });
  await step('Then the printer gets exactly this current', () => expect.poll(() => klippantry.asked('printer.gcode.script'))
    .toEqual([{ script: 'SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.60' }]));
  await step('And during a print the button is locked', async () => {
    await klippantry.change({ printing: 'printing' });
    await expect(page.getByRole('button', { name: 'Apply' })).toBeDisabled();
  });
});

test('E1 The terminal stays closed when it is switched off', { tag: '@E1' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  await step('When I open the address of the terminal', () => page.goto('/terminal'));
  const screen = page.locator('.xterm-rows');
  await step('Then the connection is closed at once', () => expect(screen).toContainText('The connection is closed.'));
  await step('And typing has no effect', async () => {
    await page.getByLabel('Terminal input').focus();
    await page.keyboard.type('echo $((6 * 7))x\n');
    await expect(screen).not.toContainText('echo');
  });
});

test.describe('with the terminal', () => {
  test.use({ options: ['--terminal'] });

  test('E1 Type a command in the terminal', { tag: '@E1' }, async ({ page, klippantry }) => {
    await firstVisit(page, klippantry, '/terminal');
    await step('When I type a sum', async () => {
      await page.getByLabel('Terminal input').focus();
      await page.keyboard.type('echo $((6 * 7))x\n');
    });
    await step('Then the shell answers', () => expect(page.locator('.xterm-rows')).toContainText('42x'));
  });
});
