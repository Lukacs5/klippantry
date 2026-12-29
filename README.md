<img src="web/img/icons/icon-192.png" width="96" height="96" alt="Klippantry logo: a box with an infill pattern on one side">

# Klippantry

An add-on store, measurement bench and maintenance log for Klipper printers, built
into [Mainsail](https://github.com/mainsail-crew/mainsail).

Klipper has hundreds of useful add-ons, each with its own installer, its own
config snippet and its own idea of what else must be there. Klippantry keeps a
catalog of them, works out the order, shows what will change, installs, checks that
Klipper starts again, and puts everything back if it does not.

[![Preview of Klippantry: store, workflows, board setup and vibration pages](https://github.com/Lukacs5/klippantry/releases/download/media/klippantry-preview.gif)](https://github.com/Lukacs5/klippantry/releases/download/media/klippantry-demo.mp4)

[Full video with sound, 2 min, 10 MB](https://github.com/Lukacs5/klippantry/releases/download/media/klippantry-demo.mp4), recorded on a simulated printer.

> **State:** early. It was developed and tested with simulated printers and runs on one
> real printer so far. Flashing has been tried on one real board, a BTT EBB36 Gen2 over USB.
> Try it on a printer you can reach over SSH.

## What is in it

Everything Mainsail does, plus these pages:

| Page | |
|---|---|
| Add-on Store | 188 catalogued add-ons with dependencies, conflicts, risk, maintenance state and needed hardware, compared with your configuration; what is installed, exactly what it consists of, updates, removal |
| Workflows | several calibrations and add-ons in the order that makes sense, with either-or steps and what is still missing; build your own and it says when the order cannot work |
| Vibration | what to measure next, input shaper runs, belt comparison, axis noise; kept across reboots and comparable. Live spectrum of the accelerometer while the printer moves, with the motors' own waves marked |
| Motors | driver settings, currents, chopper values and the tuning add-ons that fit |
| Heat and Warp | bed meshes cold and hot, their difference, frame bow estimate |
| Calibration | procedures that fit this printer's configuration; USB devices. Heaters (PID), extruder and pressure advance are guided from the first step to the saved number: live temperature curve, overshoot and swing before and after. Load cells: live touches with their peak, creep and noise, calibration with a kitchen scale, and whether the probe is still inside its safety limit |
| Health | why Klipper stopped recently, in plain words with what to check; link quality of every board, power, heat, disk and memory of the computer; overwritten options in the configuration; a report to share, with passwords, keys and addresses masked as far as they can be recognised (look through it first) |
| History | Mainsail's, plus filament by material and the distance each axis has travelled |
| Maintenance | intervals by days, hours or kilometres; reminders on the dashboard |
| Spools | Spoolman and the ways to recognise spools by NFC; only there when Spoolman is connected |
| Terminal | a shell in the browser (can be left out: `--no-terminal`) |

Ctrl+K (⌘K) finds pages, add-ons, macros and sections of the configuration, and opens the
editor at the right line. Configuration backups are made before every change and once a day
when the files changed; compare one with today's files and bring back a single file or all.

Some add-ons have a page of their own here, as a tab beside the pages above: Shake&Tune,
Klipper Maintenance, bed screws, TMC Autotune, Soak My Bed, LED effects and frame expansion.
[One file](#give-an-add-on-its-own-page) is enough to add another.

Installed add-ons say whether there is something newer, also those Moonraker does not watch;
one click adds them to its update list.

Updates started here back up the configuration first and then check that everything runs. If
something does not, the version and the configuration from before come back together. When a new
version renames or drops an option, Klippantry adapts your configuration and shows every line
before it starts; going back turns these lines round again. What is left to do by hand, such as
flashing a sensor, is listed at the end. This is
[written down per project](CONTRIBUTING.md#what-an-update-needs). System
packages cannot be put back, and Mainsail's own Update Manager works without this safety net.

About half of the catalog installs with a button. The others need decisions or
hardware work, and link to the project's own guide. Add-ons that went through an
installation in the simulator are marked as tested, with the date.

Plug in a USB device and a dialog names it, if it can be told, and shows the add-ons and
guides that go with it. For controller boards it builds Klipper, flashes it after your
click and writes the `[mcu]` section. After an update of Klipper it lists the boards with older
firmware and updates those on a USB cable, also while they are in use: it stops Klipper, reads
the bootloader offset from the board, flashes it and starts Klipper again. Common toolhead boards (BTT EBB and SB, LDO
Nitehawk, Mellow SHT36 and SB2040) have their own entry, most with a drawing of where the
BOOT and RESET buttons are. For mainboards it reads Klipper's own example
configurations; where one does not say enough, you choose chip, crystal and boot loader
yourself.

Boards that can do both, such as the BTT EBB36, ask first: USB cable or CAN bus? For CAN
it installs Katapult if you like, builds the firmware with the right pins and speed, finds
the board on the bus and flashes it there; chip and boot loader offset are compared before
anything is written. Changing between USB and CAN later replaces only the address in the
`[mcu]` section. The adapter's network needs `sudo ~/klippantry/can-setup.sh` once; the page
shows the command. Without a CAN network the page shows none of its tools.
**CAN has only been tried in the simulator so far, not on real hardware.** Reports are welcome.

When a configured board disappears, it asks whether to wait, to switch the board off
(everything that uses it is commented out, after a preview, and can be switched on again)
or to remove it. During a print it only reports. A device whose sections you
commented out by hand, such as an accelerometer you only plug in to measure, is recognized
by its serial path, and one click switches its sections on again. Devices put off or ignored are listed
under Calibration.

### Scanner probes (alpha)

Calibration → Scanner probe sets up a Cartographer, a BTT Eddy (USB or coil; Klipper's own
driver or eddy-ng) or a Beacon. It installs the software, asks where the coil sits, works out
home position and mesh area, shows every changed line before saving and then offers the maker's
calibration steps in their order. The old probe is commented out, not deleted, and one button
brings it back with its calibration.
**Alpha: the configurations are checked with Klipper and the makers' modules, but nobody has run
this with a real sensor yet.** Stay at the printer. Reports are welcome.

If an add-on's installer asks something, the dashboard says so and the question can be
answered with a button or in the terminal. Add-ons that bring their own web page get an
entry in the side menu (with several printers, for the first one).

Several printers on one computer are one Klippantry: switch between them at the top
of the page. An add-on that two printers share through one Klipper folder is
downloaded once and stays until the last of them drops it.

## Install

You need a working Klipper and Moonraker on a Debian-like system, Python 3.9 or
newer, and a normal user with sudo. Mainsail or Fluidd may stay where they are.

```bash
git clone https://github.com/Lukacs5/klippantry.git ~/klippantry
```

```bash
cd ~/klippantry && ./install.sh
```

Open the address it prints and enter the setup code to choose a password. If you agree,
`http://<printer>/klippantry` leads there too, so there is no port to remember; that is one
line in the nginx site of Mainsail or Fluidd, and uninstalling removes it. Run the installer
again if something rewrites that site.

| Option | |
|---|---|
| `--port 7177` | address of the page |
| `--https` | self-made certificate; the browser warns once |
| `--no-terminal` | no shell in the browser |
| `--yes` / `--no` | answer the installer's questions |

Run it again after adding a printer, or when the computer got another IP address: the
menu link in Mainsail uses it. `./uninstall.sh` takes Klippantry away and
leaves the add-ons and your configuration alone.

## What it does to your configuration

- What it adds goes into `config/klippantry/`, one file per add-on, pulled in by one
  `[include]` line. Your own sections win.
- Before every change it copies the configuration. If Klipper is not ready
  afterwards, files, links and downloads are put back.
- Nothing starts while any affected printer is printing.
- An add-on's own installer is a script by its author, run as your user. What it does
  to system packages and services cannot be undone automatically. The plan shows the
  script before you agree.

## Security

A password protects Klippantry's own pages, and the terminal is a real shell. The
rest is Mainsail talking to Moonraker, which follows Moonraker's own access rules.
Do not put either on the internet; use a VPN.

## Appearance

Mainsail's settings have the theme (Klippantry's yellow one, Mainsail's own and the
others), colours, corner radius, panel opacity and a page pattern. The added pages
follow them. An ordinary Mainsail on the same printer shares these settings.

## How it is built

```
klippantry/   service: catalog, plans, jobs, measurements, terminal (Python, tornado only)
catalog/      the add-ons, one JSON file per topic
nginx/        site template
ui/           Mainsail version, patch, and the added pages
web/          the built interface
```

The service measured 34 MB of memory with one printer and about 0.3 % of one
desktop core, idle or counting axis travel. Charts are computed in the browser.

`ui/build.sh` fetches the Mainsail version named in `ui/MAINSAIL_VERSION`, applies
`ui/mainsail.patch`, copies `ui/src` and `ui/public` over it and builds `web/`.

Tests:

```bash
.venv/bin/python -m unittest discover tests && node tests/i18n.mjs && node tests/live.mjs && node tests/tuning.mjs && node tests/panels.mjs && node tests/vibration.mjs && node tests/force.mjs
```

### Add an add-on

Copy an entry in `catalog/`. The fields that matter most are `requires`,
`conflicts`, `hardware`, `printer_cfg` (mark values the user has to fill in as
`<like this>`) and `install`: `script`, `link`, `config-only`, `moonraker-only`
or `manual`. A `script` starting with
`sudo ` runs as root. `install.download` names a release zip for projects that cannot be
installed from their repository. Leave `tested` out until you have installed it and, where that is automatic,
removed it.

If the add-on has its own web page, `page` names its title, address and the folder or
port it is served from. Workflows are in `catalog/data/flows.json`, toolhead boards in
`catalog/data/boards.json`, scanner probes in `catalog/data/probes.json`; board drawings are drawn by hand in
`ui/src/klippantry/boardpic.js` after the makers' documentation.

### Give an add-on its own page

One file, `catalog/panels/<add-on>.json`, puts buttons, live values, settings, curves and
result pictures of an add-on into Klippantry. No code is needed and nothing is built into the
add-on. The page appears as a tab beside Klippantry's own (Vibration, Motors, Heat and Warp,
Calibration, Maintenance, Spools), in the store and in the search, once the add-on is installed.
Klippantry's own tools stay where they are.

```json
{
 "title": "LED effects",
 "places": ["care"],
 "source": "https://github.com/julianschill/klipper-led_effect",
 "blocks": [
  { "type": "values", "title": "Effects", "each": "led_effect ",
    "items": [{ "object": "led_effect {name}", "field": "enabled", "label": "State" }] },
  { "type": "run", "title": "Effects", "each": "led_effect ", "label": "Show only this",
    "gcode": "SET_LED_EFFECT EFFECT={name} REPLACE=1 FADETIME={FADETIME}",
    "params": [{ "name": "FADETIME", "label": "Fade", "unit": "s", "default": 1, "min": 0, "max": 30 }] }
 ]
}
```

`places` can be `vibration`, `motors`, `thermal`, `calibrate`, `care` and `spools`; without one the
page is reached from the store. `each` repeats the block for every section that starts like that.
Blocks with the same `title` share one panel.

| `type` | Shows |
|---|---|
| `values` | live values: `object` and `field` as in Klipper's status reference |
| `chart` | the same as curves over the last `minutes` |
| `run` | a button with the command it sends and `params` to fill in; `moves` or `heats` make it ask first, `always` allows it during a print |
| `readout` | a table from the printer's answer: `match` is a regular expression, `columns` names its groups |
| `settings` | options of a `section`, shown as a change to the file, saved with a backup and undone if Klipper refuses them |
| `files` | the newest pictures (`match`) from a `folder` below the configuration, two side by side to compare |
| `steps` | a wizard: numbered steps, each with a `text` and its own `blocks` |

A `param` or `option` has `min` and `max` (and `whole` for whole numbers), `choices`, or
`switch`. The service refuses everything outside them, and every option no panel names.

For a drawing of your own add `"view": "<name>"` and write `ui/src/klippantry/panels/<name>.js`;
`bed-screws.js`, the bed with the turn of each screw, is an example. It gets the live values and a
`send` that checks the printer first. `python -m unittest tests.test_panels` names the first mistake in a file.

### Translate

Copy `ui/public/klippantry-i18n/en.json` to your language's code, translate the
values and add the language to `languages.json`. Texts of add-on pages can be translated in
`catalog.<lang>.json` under `panel.<add-on>`. Mainsail's own texts come from
Mainsail; Klippantry follows the language chosen there.

## Contributing

Pull requests are welcome; [CONTRIBUTING.md](CONTRIBUTING.md) says how. Only the maintainer
merges into `main`.

## Licences

Klippantry is GPL-3.0, like Mainsail, on which its interface is based. It includes
Lucide icons (ISC/MIT), xterm.js (MIT) and the Archivo font (OFL); their licences are
next to the files. Add-ons belong to their authors and are fetched from their own
repositories.
