# Tests

| Tests | Command | Needs | On GitHub |
| --- | --- | --- | --- |
| Service, `test_*.py` | `.venv/bin/python -m unittest discover tests` | Python 3.9 or newer | Every pull request |
| Interface logic, `*.mjs` | `node tests/i18n.mjs` and so on | Node | Every pull request |
| Pages in a browser, `browser/specs/` | `npm test` in `tests/browser` | Node, Chromium | Every pull request |
| Virtual printer, `browser/virtual/` | `npm run virtual` in `tests/browser` | also Docker | Every night |
| Your own USB or CAN board, `test_devices.py` | see below | The board | Never |
| Installer, `real_install.py` | see below | A throwaway computer | When the installer changes |

None of them needs a printer. [COVERAGE.md](COVERAGE.md) lists every feature and what tests it.

The set-up of `.venv` is in [CONTRIBUTING.md](../CONTRIBUTING.md#tests). One service test reads Klipper's example
configurations and is skipped without them: `KLIPPER_CONFIG=~/klipper/config`.

## Pages in a browser

These tests click through the real pages. The service runs, the printer is pretended
(`tests/pretend.py`), and nothing outside a temporary folder is touched.

```bash
cd tests/browser && npm ci && npx playwright install chromium && npm test
```

They use `web/` as it is; after a change in `ui/` run `ui/build.sh` first and do not commit the result.
`npm test -- --grep @S4` runs one feature.

### When one fails

The console names the step that broke. `npx playwright show-report` shows more, and GitHub keeps the same
report for 14 days as `browser-report` on the page of the run:

| In the report | Answers |
| --- | --- |
| Steps with their times | Which step broke? |
| Screenshot | What was on the page? |
| Trace | What did the page, console and network do before and after each action? |
| `klippantry.log` | Did the service fail, or only the page? |
| `klippy.log`, `moonraker.log` | The same for the virtual printer |

### Writing one

A test is a list of steps that read like instructions to a person:

- **Given** the starting state, **When** I do something, **Then** I see something. Checks belong in Then.
- Say what a person sees ("choose Install"), not selectors. One action or one result per step.
- Find elements by their role and visible name.
- Start the title with the ID from [COVERAGE.md](COVERAGE.md), and tag it.
- Shared steps live in `tests/browser/klippantry.js` and `tests/browser/shared.js`.

### With a virtual printer

`npm run virtual` does the same with a real Klipper and Moonraker and a simulated controller, in a
container (`tests/browser/virtual.js`). It needs Docker and no printer. GitHub runs it every night.

## USB and CAN devices

`tests/test_devices.py` simulates controllers with `dev/fake_board.py`, also a mainboard that is the CAN
adapter for other boards. With a real one on this computer, name it, and it is looked at too:

```bash
KLIPPANTRY_TEST_USB=/dev/serial/by-id/usb-Klipper_...-if00 python -m unittest -v tests.test_devices
KLIPPANTRY_TEST_CAN=can0:0e0d81e4210c python -m unittest -v tests.test_devices
```

No device is ever chosen for you, and nothing is reset, configured or flashed. The CAN test asks the bus who
is there, and only when it is certain that nothing prints: Moonraker (`KLIPPANTRY_TEST_MOONRAKER`, by default
the one on this computer) has to report an idle printer, or that Klipper's service is stopped. Name the
Moonraker of the printer on that bus. A board that a running Klipper uses does not answer: stop Klipper and
switch the board off and on. The test needs Klipper in `~/klipper` (or `KLIPPANTRY_TEST_KLIPPER`) and
`~/klippy-env`.

A mainboard that is the CAN bridge, such as an Octopus, is found by its own UUID, and the boards behind it by
theirs. It is never reset or flashed: that would stop the printer and take the network away.

## The installer

`tests/real_install.py` runs `install.sh` and `uninstall.sh` with real nginx and systemd. It is only for
a computer that is thrown away; GitHub runs it when the installer changes. By hand, on such a computer:

```bash
KLIPPANTRY_THROWAWAY=yes python3 tests/real_install.py
```
