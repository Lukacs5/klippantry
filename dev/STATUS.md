# Status (2026-12-23)

Works in the simulator (mainsail-crew/virtual-klipper-printer), not tried on a real printer:
Mainsail 2.20.0 with the added pages, installing and removing add-ons with rollback, one and
two printers, installer with nginx and uninstaller.

Notes
- 7177 is nginx, 7178 the service (7130 is Moonraker's TLS port).
- `tested` in the catalog holds the date of a real installation in the simulator, nothing else.
- 78 of the 96 add-ons with a button went through an installation there. The rest need hardware,
  an account, a menu nobody answered, or system services the simulator lacks.
- Simulated only by made-up data: accelerometer runs, bed meshes, TMC drivers, print history.
- Live view: tried with an accelerometer made from the simulator's own moves. A real sensor adds
  load to the board; not measured. Two viewers at most.
- Load cell page: tried with `dev/sim_load_cell.py` (noise, creep, heat, presses, faults). Its numbers follow
  recordings of an HX711 at 80 samples a second on a CR-6 SE. The live view has also run on that printer;
  calibrating with a weight and saving have not been tried there.
- Axis travel counts from the first start on; past prints have no such data.
- New boards: the firmware for an EBB36 really compiles in the simulator, and Klipper connected to
  the new `[mcu]` (Klipper's Linux process standing in for the board). `dfu-util` was a stand-in,
  so flashing itself has never been tried. `dev/fake_board.py` makes the devices.
- EBB36 v1.1 has its heater on PA2, a pin the STM32G0 boot loader can drive: 24 V off for DFU.
- Toolhead boards other than the EBB36: settings and drawings follow the makers' documents. Firmware for
  Nitehawk-SB V2, Nitehawk-36, EBB36 Gen2, SHT36 v2 and SB2040 v3 was compiled, none was flashed. The
  Nitehawk-36 drawing is Rev C. No drawing for EBB36/42 v1.0, SB2209 USB and the first SHT36/42.
- Klipper's 197 example configurations: 14 name everything a build needs, 73 more after confirming
  defaults, 110 do not say enough (other chips, or no hint of the settings).
- A controller that kept its shutdown gets one FIRMWARE_RESTART before a change counts as failed.
  In the simulator the request was sent, but Klipper's Linux process did not survive the reset.
- Pages of add-ons: Chordata, KlipperFleet, Phase Correction and VRTX (not tried), for the first printer only.
- `klippantry.site` and `klippantry.setup` run with the system's Python in the installer: no tornado there.
- Vuetify owns class names such as `primary`, `accent`, `error`, `row`: ours must differ or be scoped.
- The simulator needs about one CPU core per printer, or Klipper stops with "Timer too close".
