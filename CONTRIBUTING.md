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

[tests/README.md](tests/README.md) explains the other tests: the pages in a browser, a virtual printer, your
own USB or CAN board, and the installer. [tests/COVERAGE.md](tests/COVERAGE.md) lists every feature and what
tests it; update it with a new test.

## Bug reports

Name the printer's board, the Klipper version and the steps. Before you attach logs or
configuration, remove passwords, tokens and addresses.

## Licence

Contributions are published under the GPL-3.0, like the rest of Klippantry.
