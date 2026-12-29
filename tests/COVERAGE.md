# What is tested, feature by feature

A judgement from reading the tests, kept by hand. `tests/test_coverage.py` checks that the totals fit the
rows, that the tests named here exist, and that every Automated feature has a test with its ID. How to run them: [README.md](README.md).

| Status | Features |
| --- | --- |
| Tests today: Good | 55 |
| Tests today: Partial | 14 |
| Tests today: None | 10 |
| End-to-end: Automated | 21 |
| End-to-end: Planned | 4 |
| End-to-end: Page opens only | 7 |
| End-to-end: No plan | 47 |

## How to read and update this

- **Tests today** covers the service and its calculations. Good: the main behaviour and important failures
  are tested. Partial: some of it. None: no test.
- **End-to-end** covers a real page or a real Klipper. Automated: a test uses the feature. Page opens only:
  the page is loaded, the feature is not used. Planned and No plan: no test yet.
- Good never means that the page itself is tested. The end-to-end column says that.
- With a new test, change the status, name the test in the last column and correct the totals.
- The ID starts the title of a browser test and is its tag: `npm test -- --grep @S4`.

## Access and printers

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| A1 | First visit: setup code and password | Good | Automated | `test_login`; `access.spec.js` |
| A2 | Log in and log out | Good | Automated | `test_origin`; `access.spec.js` |
| A3 | Change password; lock after wrong attempts | Good | Automated | `test_service.py` covers the change and the lock; `access.spec.js` the change |
| A4 | Refuse requests from other websites | Good | No plan | `test_login`, `test_origin` |
| A5 | Switch between printers | Good | Automated | `live.mjs`, `test_public_config`; `access.spec.js` |
| A6 | Recover when the connection returns | Partial | No plan | `live.mjs` covers stale data; reconnecting is untested |

## Add-on store

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| S1 | Browse, filter and search add-ons | None | Automated | `store.spec.js` searches and filters; the logic alone has no test |
| S2 | Catalog entries are sound | Partial | No plan | `i18n.mjs` checks categories and labels; no check of every entry's fields |
| S3 | Show the plan: order, needs, conflicts | Good | Automated | `test_plan_needs_and_conflicts`; `store.spec.js` |
| S4 | Install an add-on | Good | Automated | `test_script`, `test_per_printer_config_only`; `store.spec.js`, also with a real Klipper |
| S5 | Remove an add-on | Good | Automated | `test_separate_checkouts`, `test_removal_rollback`; `store.spec.js`, also with a real Klipper |
| S6 | Undo a failed install | Good | Automated | `test_busy_and_rollback`, `test_script_rollback`; `store.spec.js`, also with a real Klipper |
| S7 | Refuse changes during a print | Good | Automated | `test_busy_and_rollback`; `store.spec.js`, also during a real virtual print |
| S8 | Share one add-on between two printers | Good | No plan | `test_shared_lifetime`, `test_shared_moonraker_only` |
| S9 | Answer an installer's questions | Partial | No plan | `test_question`; sending the answer from the page is untested |
| S10 | Cancel a running installation | Partial | No plan | `test_question_lifetime`; the page's request is untested |
| S11 | Show what an add-on consists of | Good | No plan | `test_contents` |
| S12 | Notice newer versions | Good | No plan | `test_newer.py` |
| S13 | Update, and go back when something breaks | Good | No plan | `test_updates`, `test_update_needs_firmware`, `test_update_services`, `test_update_of_several`, `test_track_updates` |
| S14 | Install from a release download | None | No plan | Unpacking is untested |
| S15 | Adapt the configuration to a new version | Good | No plan | `test_update_adapts_the_settings`, `test_migrations.py` |
| S16 | Say what to know and do around an update | Good | No plan | `test_books`, `test_runbooks`, `test_help`; the pages do not |
| S17 | Update Klippantry itself | Good | No plan | `test_own_update` |

## Workflows

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| W1 | Ready-made workflows | Partial | No plan | `test_flows_name_known_steps` checks names only |
| W2 | Build your own, with order warnings | None | No plan | The warning rules have no test |

## Vibration, motors and heat

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| V1 | Suggest what to measure next | Good | Page opens only | `vibration.mjs`; `pages.spec.js` opens the page |
| V2 | Run, keep and delete measurements | Good | No plan | `test_run_keep_label_delete` and four more in `test_service.py` |
| V3 | Show the input shaper in use and saved | Good | No plan | `test_in_use_until_restart`, `test_shaper_in_an_included_file` |
| V4 | Live spectrum while moving | Good | No plan | `test_live`, `vibration.mjs` |
| V5 | Explain curves and compare belts | Partial | No plan | Curve hints tested; belt comparison is not |
| M1 | Show and change motor drivers | Good | Automated | `test_motor_current`; `control.spec.js` |
| H1 | Compare bed meshes; estimate frame bow | Partial | Page opens only | `test_bed_mesh` covers measuring; comparing and the frame bow are untested |

## Calibration

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| C1 | Guided heater tuning (PID) | Good | Automated | `test_pid`, `test_endless_pid`, `tuning.mjs`; `calibration.spec.js` with a real Klipper |
| C2 | Guided extruder distance | Good | No plan | `test_feed`, `tuning.mjs` |
| C3 | Guided pressure advance | Partial | No plan | Saving is tested; the guided steps are not |
| C4 | Save a measured number to the configuration | Good | Automated | `test_tuned.py`, `test_settings_job`; `calibration.spec.js`, with heater tuning |
| C5 | Stop safely on a lost line or a new print | Good | No plan | `test_line_lost_while_heating`, `test_print_takes_over` |
| C6 | Other procedures as buttons | None | Page opens only | No test; `pages.spec.js` opens the page |
| C7 | Load cells: touches, calibration, safety limit | Good | No plan | `force.mjs`, `test_load_cell`, `test_load_cell_saved_by_klipper`; the page is untested |

## Boards, USB and CAN

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| B1 | Recognise USB devices | Good | Planned | `test_device_rules`, `test_composite_devices`, `test_devices.py` (can use your own board); not yet through the page |
| B2 | Handle a board that disappears or returns | Good | Planned | `test_missing`; the scanner probe test meets the message, but no board is unplugged |
| B3 | Switch a board's sections off and on | Good | No plan | `test_switch_sections`, `test_commented_by_hand` |
| B4 | Choose firmware settings for a board | Good | No plan | `test_known_boards`, `test_settings` |
| B5 | Build and flash over USB | Partial | No plan | `test_firmware` with pretended tools; real hardware by hand |
| B6 | Find boards on the CAN bus | Good | Planned | `test_can_bus`, `test_devices.py` (can use your own board); not yet through the page |
| B7 | Flash over CAN | Partial | No plan | `test_can_flash` with pretended tools; real hardware by hand |
| B8 | Mainboard as CAN bridge, such as an Octopus | Good | Planned | `test_can_bridge`, `test_boards_behind_a_mainboard`; not yet through the page |
| B9 | Set up the CAN network | Good | No plan | `test_can_setup.py`, with stand-ins for system commands |
| B10 | Update board firmware after a Klipper update | Partial | No plan | `test_update_of_a_board_in_use`, `test_klipper_starts_again_after_a_failed_update`, `test_flash_offset`, with pretended tools; real hardware by hand |

## Scanner probes

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| P1 | Set up a Cartographer, Eddy or Beacon | Good | Automated | `test_every_solution_and_back`, `test_probe_setup`; `calibration.spec.js` with a pretended Beacon only |
| P2 | Bring the old probe back | Good | Automated | `test_every_solution_and_back`; `calibration.spec.js` |
| P3 | Follow the maker's calibration steps | Partial | No plan | `test_steps` checks the commands; real sensor by hand |

## Health, history and maintenance

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| D1 | Explain why Klipper stopped | Good | Page opens only | `test_health.py`, all 35 known reasons; `pages.spec.js` opens the page |
| D2 | Board links, power, heat, disk and memory | Good | Page opens only | `test_last_hour`, `test_host`; `pages.spec.js` opens the page |
| D3 | Find overwritten configuration options | Good | Page opens only | `test_display_and_multiline`, `test_order_and_saved`; `pages.spec.js` opens the page |
| D4 | Report with secrets masked | Good | No plan | `test_secrets`, `test_more_secrets`, `test_api_and_archive` |
| K1 | Filament used by material | Good | No plan | `test_usage` |
| K2 | Distance each axis travelled | Good | No plan | `test_travel` |
| K3 | Maintenance tasks and intervals | None | Page opens only | The due dates have no test; `pages.spec.js` opens the page |
| K4 | Reminders on the dashboard | None | No plan | No test |
| T1 | Spools (Spoolman and NFC) | None | No plan | No test |

## Add-on pages

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| N1 | Page definitions are valid | Good | No plan | `test_shipped`, `test_mistakes` |
| N2 | Settings stay within their limits | Good | No plan | `test_options` |
| N3 | Draw the page; its buttons and steps work | None | No plan | Only the bed screw calculations are tested, in `panels.mjs` |
| N4 | Show result pictures safely | Good | No plan | `test_pictures` |
| N5 | Link an add-on's own web page | Partial | No plan | `test_addon_pages` covers the menu; serving files is untested |

## Backups and everyday tools

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| F1 | Back up the configuration automatically | Good | No plan | `test_automatic_backup` |
| F2 | Compare a backup with today | Good | No plan | `test_compare_backup` |
| F3 | Restore or delete backups | Good | No plan | `test_restore_stays_inside`, `test_delete_backups` |
| E1 | Terminal in the browser | Good | Automated | `test_shell`, `test_needs_login`, `test_switched_off`; `control.spec.js`, on and off |
| E2 | Search with Ctrl+K | None | No plan | No test |
| E3 | Emergency stop and restart requests | Good | Automated | `test_emergency_stop_at_any_time`, `test_restart_only_when_idle`; `control.spec.js` and a real Klipper. The restart button itself is not pressed |
| L1 | Theme, colours and layout | None | No plan | No test |
| L2 | Every text key exists | Good | No plan | `i18n.mjs` |

## Installing Klippantry itself

| ID | Feature | Tests today | End-to-end | Test, or what is missing |
| --- | --- | --- | --- | --- |
| I1 | Install, run again, add a printer | Good | Automated | `test_install_again_and_uninstall`; `real_install.py`. Adding a printer only with stand-ins |
| I2 | Uninstall and restore files | Good | Automated | `test_install_again_and_uninstall`; `real_install.py` |
| I3 | HTTPS | Partial | Automated | `test_nginx` checks the text; `real_install.py` runs `--https` |
| I4 | Short address and menu link | Good | Automated | `test_only_printer_sites_on_port_80`; `real_install.py` |
| I5 | Carry over data from older versions | Good | No plan | `test_migration` |

## Biggest gaps, in order

1. **S14, release downloads:** unpacking someone else's archive is untested.
2. **A6, reconnecting:** nothing tests the page after the connection returns.
3. **B1, B2, B6 and B8, boards:** the service is tested, but no test uses the boards page.
4. **S13 and S15, updates:** the service is tested, but no test updates anything through the page.
5. **W2, own workflows:** the order warnings have no test.
6. **K3 and K4, maintenance:** due dates and reminders have no test.
