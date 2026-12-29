# Contributing

Bug reports, add-ons for the catalog, translations and code are welcome.

## How a change gets in

1. Fork the repository and make a branch.
2. Keep one topic per pull request. For larger changes open an issue first.
3. Open the pull request against `main`.

Only the maintainer can write to `main`, so every change is read before it goes in.
Klippantry runs on people's printers and executes installers; that is the reason.

## What helps

- **An add-on or a translation:** the README explains both ("Add an add-on", "Translate").
  A page for an add-on you use is one JSON file ("Give an add-on its own page").
  Set `tested` only for what you installed yourself.
- **Results from real hardware:** boards over USB and CAN, and the scanner probes, have
  mostly been tried in a simulator. Say which board or sensor, what worked and what did not.
- **Code:** change the files in `ui/`, not in `web/`. The maintainer rebuilds `web/`, because
  a built bundle cannot be reviewed.

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
.venv/bin/python -m unittest discover tests && node tests/i18n.mjs && node tests/live.mjs && node tests/tuning.mjs && node tests/panels.mjs && node tests/vibration.mjs
```

### In a browser

These tests click through the real pages. The service runs, the printer is pretended
(`tests/pretend.py`), and nothing outside a temporary folder is touched.

```bash
cd tests/browser && npm ci && npx playwright install chromium && npm test
```

They use `web/` as it is; after a change in `ui/` run `ui/build.sh` first and do not commit the result.
`npm test -- --grep @S4` runs one feature, `npx playwright show-report` shows the steps, a
screenshot and a trace of what failed.

Write a test as steps that read like instructions to a person:

- **Given** the starting state, **When** I do something, **Then** I see something. Checks belong in Then.
- Say what a person sees ("choose Install"), not selectors. One action or one result per step.
- Find elements by their role and visible name.
- Shared steps live in `tests/browser/klippantry.js` and `tests/browser/shared.js`.

`npm run virtual` does the same with a real Klipper and Moonraker and a simulated controller, in a
container (`tests/browser/virtual.js`). It needs Docker and no printer. GitHub runs it every night.

### USB and CAN devices

`tests/test_devices.py` simulates controllers with `dev/fake_board.py`, also a mainboard that is the CAN
adapter for other boards. With a real one on this computer, name it, and it is looked at too:

```bash
KLIPPANTRY_TEST_USB=/dev/serial/by-id/usb-Klipper_...-if00 python -m unittest -v tests.test_devices
KLIPPANTRY_TEST_CAN=can0:0e0d81e4210c python -m unittest -v tests.test_devices
```

No device is ever chosen for you, and nothing is reset, configured or flashed. The CAN test asks the bus
who is there, and refuses while Moonraker (`KLIPPANTRY_TEST_MOONRAKER`) reports a print. A board that a
running Klipper uses does not answer. It needs Klipper in `~/klipper` (or `KLIPPANTRY_TEST_KLIPPER`)
and `~/klippy-env`.

### The installer

`tests/real_install.py` runs `install.sh` and `uninstall.sh` with real nginx and systemd. It is only for
a computer that is thrown away; GitHub runs it when the installer changes.

## Bug reports

Name the printer's board, the Klipper version and the steps. Before you attach logs or
configuration, remove passwords, tokens and addresses.

## Licence

Contributions are published under the GPL-3.0, like the rest of Klippantry.
