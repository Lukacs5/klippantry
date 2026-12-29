import { test, expect, firstVisit, heading } from '../virtual.js';

const step = test.step;

test('C1 C4 Tune a heater and keep the values', { tag: ['@C1', '@C4'] }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/calibrate/pid');
  const old = (await klippantry.status('configfile')).settings.extruder;
  await step('When I tune the extruder at 100 °C', async () => {
    await page.getByLabel('Target').fill('100');
    await page.getByRole('button', { name: 'Tune' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Run' }).click();
  });
  await step('Then Klipper heats', () => expect.poll(async () => (await klippantry.status('extruder')).target).toBe(100));
  await step('And new values are found', () => expect(page.getByRole('heading', { name: 'New values' })).toBeVisible({ timeout: 150_000 }));
  await step('When I save them and let Klipper restart', async () => {
    await page.getByRole('button', { name: 'Save and restart Klipper' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Save and restart Klipper' }).click();
  });
  await step('Then the page says that they are in use', () => expect(page.getByText('In use', { exact: true })).toBeVisible({ timeout: 60_000 }));
  await step('And Klipper runs with other values than before, and the heater is off', async () => {
    const now = (await klippantry.status('configfile')).settings.extruder;
    for (const key of ['pid_kp', 'pid_ki', 'pid_kd']) expect(now[key]).not.toBe(old[key]);
    expect(await klippantry.state()).toBe('ready');
    expect((await klippantry.status('extruder')).target).toBe(0);
  });
});

test('P1 P2 Set up a scanner probe and bring the old one back', { tag: ['@P1', '@P2'] }, async ({ page, klippantry }) => {
  await step('Given a Beacon that is only pretended', () => klippantry.sh(
    // It answers on the pin of the Z endstop of this virtual printer.
    "sed 's/\\^PC4/PC6/' /klippantry/dev/fake_scanner.py > ~/klipper/klippy/extras/beacon.py"));
  await firstVisit(page, klippantry, '/calibrate/probe');
  const before = await klippantry.files();
  await step('When I choose the sensor, its address and its place', async () => {
    await page.getByRole('combobox', { name: 'Sensor' }).selectOption({ label: 'Beacon' });
    await page.getByLabel('Connection').selectOption({ label: 'Type the address' });
    await page.getByLabel('Serial path').fill('/dev/serial/by-id/usb-Beacon_1-if00');
    await page.getByLabel('X offset (mm)').fill('0');
    await page.getByLabel('Y offset (mm)').fill('20');
    await page.getByRole('button', { name: 'Show the changes' }).click();
  });
  await step('Then I see the changes, and nothing is written yet', async () => {
    await expect(page.getByText('[beacon]').first()).toBeVisible();
    expect(await klippantry.files()).toEqual(before);
  });
  await step('When I save them and Klipper restarts', () => page.getByRole('button', { name: 'Save and restart Klipper' }).click());
  await step('Then the set-up is in use', async () => {
    await expect(page.getByText('The configuration is saved and Klipper is ready.')).toBeVisible({ timeout: 60_000 });
    const { settings } = await klippantry.status('configfile');
    expect(settings.beacon.y_offset).toBe(20);
    expect(settings.stepper_z.endstop_pin).toBe('probe:z_virtual_endstop');
  });
  await step('And I am told that no such sensor is connected, which is true here', async () => {
    await page.goto('/calibrate/probe');
    const missing = page.getByRole('dialog').filter({ hasText: 'usb-Beacon_1-if00' });
    await expect(missing).toBeVisible({ timeout: 60_000 });
    await missing.getByRole('button', { name: 'Wait for it' }).click();
  });
  await step('When I go back to the previous probe', async () => {
    await page.getByRole('button', { name: 'Go back to the previous probe' }).click();
    await page.getByRole('button', { name: 'Undo the set-up' }).click();
  });
  await step('Then Klipper uses the old endstop again', async () => {
    await expect(page.getByText('The configuration is saved and Klipper is ready.')).toBeVisible({ timeout: 60_000 });
    const { settings } = await klippantry.status('configfile');
    expect(settings).not.toHaveProperty('beacon');
    expect(settings.stepper_z.endstop_pin).toBe('^PC6');
  });
  await step('And the files say what they said before', async () => {
    const { 'printer.cfg': main, ...others } = await klippantry.files();
    const { 'printer.cfg': old, ...same } = before;
    expect(others).toEqual(same);
    // The values that Klipper saved come back in another order, which means the same.
    const lines = (text) => text.split('\n').map((l) => l.trimEnd()).filter((l) => l && l !== '#*#' && !l.startsWith('[include klippantry/')).sort();
    expect(lines(main)).toEqual(lines(old));
  });
});
