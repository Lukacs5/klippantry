// What is built into this printer, as far as Klipper's configuration tells.
import { S } from './core.js';

const ACCEL = { adxl345: 'ADXL345', lis2dw: 'LIS2DW', lis3dh: 'LIS3DH', mpu9250: 'MPU-9250', icm20948: 'ICM-20948' };
// section: [name, add-on that drives it]
const PROBES = {
  beacon: ['Beacon', 'beacon-klipper'], cartographer: ['Cartographer', 'cartographer3d-plugin'], scanner: ['Cartographer', 'cartographer-klipper'],
  idm: ['IDM', 'idm'], probe_eddy_ng: ['Eddy', 'eddy-ng'], probe_eddy_current: ['Eddy', 'eddy'], bdsensor: ['BDsensor'], bltouch: ['BLTouch'],
  smart_effector: ['Smart Effector'], load_cell_probe: ['Load cell probe'], probe: ['Probe'],
};
const sections = (kind) => Object.keys(S.config || {}).filter((k) => k === kind || k.startsWith(`${kind} `));
const suffix = (section) => section.split(' ').slice(1).join(' ');

// 'cartographer:PA3' → the board the chip sits on.
function boardOf(cfg) {
  const pin = String(cfg.cs_pin || cfg.spi_software_sclk_pin || '').match(/^[!^~]*(\w+)\s*:/)?.[1] || cfg.i2c_mcu;
  if (!pin || pin === 'mcu') return '';
  if (/carto|scanner/i.test(pin)) return 'Cartographer';
  return /eddy/i.test(pin) ? 'Eddy' : pin;
}

export function probes() {
  return Object.entries(PROBES).flatMap(([kind, [title, addon]]) => sections(kind).map((section) => {
    const own = S.config[section]; const name = kind === 'scanner' && own.sensor === 'idm' ? 'IDM' : title;
    return { role: 'probe', section, addon, name: kind.startsWith('probe_eddy') && /btt/i.test(suffix(section)) ? 'BTT Eddy' : name };
  }));
}

export function accelerometers() {
  const found = Object.entries(ACCEL).flatMap(([kind, name]) => sections(kind).map((section) => (
    { role: 'accel', section, name, label: suffix(section), board: boardOf(S.config[section]) })));
  // Only newer Beacons have one; [resonance_tester] naming it settles the matter.
  const tester = S.config?.resonance_tester || {};
  for (const section of sections('beacon')) {
    const used = [tester.accel_chip, tester.accel_chip_x, tester.accel_chip_y].some((c) => /beacon/i.test(c || ''));
    if (used) found.push({ role: 'accel', section, name: 'Beacon', label: '', board: '' });
  }
  return found;
}
// As they are written in the configuration: Klipper's data stream wants the exact name.
export const loadCells = () => [...sections('load_cell'), ...sections('load_cell_probe')].map((k) => (S.sections || []).find((x) => x.toLowerCase() === k) || k);
export const chipName = (a) => a.name + (a.board && a.board !== a.name ? ` (${a.board})` : a.label ? ` (${a.label})` : '');

const drivers = () => [...new Set(Object.keys(S.config || {}).filter((k) => /^tmc\d+ /.test(k)).map((k) => k.split(' ')[0].toUpperCase()))];
const named = (kinds, pattern) => () => kinds.flatMap(sections).filter((s) => !pattern || pattern.test(s)).map((s) => `[${s}]`);
const probeNames = (pattern) => () => probes().filter((p) => !pattern || pattern.test(p.name)).map((p) => p.name);

// Words in the catalog's hardware list → [short name, what we have of it].
// Whatever no rule knows (cables, printed parts) stays an open question.
const RULES = [
  [/^optional/i, null],
  [/accelerometer|adxl|lis2dw|lis3dh/i, 'accelerometer', () => accelerometers().map(chipName)],
  [/beacon.*probe|beacon eddy/i, 'Beacon', probeNames(/Beacon/)],
  [/ldc1612|btt eddy/i, 'eddy', probeNames(/Eddy/)],
  [/^cartographer/i, 'Cartographer', probeNames(/Cartographer/)],
  [/^idm /i, 'IDM', probeNames(/IDM/)],
  [/bdsensor/i, 'BDsensor', probeNames(/BDsensor/)],
  [/bed probe|^a supported probe|^probe capable/i, 'probe', probeNames()],
  [/tmc\d{4}|tmc drivers|trinamic drivers/i, 'drivers', (text) => {
    const wanted = text.match(/\d{4}/g);
    return drivers().filter((d) => !wanted || wanted.includes(d.slice(3)));
  }],
  [/load cell/i, 'loadcell', named(['load_cell', 'load_cell_probe'])],
  [/addressable leds|^led/i, 'leds', named(['neopixel', 'dotstar', 'led', 'pca9533', 'pca9632'])],
  [/^corexy printer/i, 'corexy', () => (/corexy/.test(S.config?.printer?.kinematics) ? ['CoreXY'] : [])],
  [/^heated bed/i, 'bed', named(['heater_bed'])],
  [/(chamber|gantry|frame) thermistor/i, 'thermistor', (text) => named(['temperature_sensor', 'temperature_fan', 'heater_generic'], new RegExp(text.match(/chamber|gantry|frame/i)[0], 'i'))()],
];

// → { text, short, state: 'here' | 'missing' | 'open', found }
export function need(text) {
  const [, short, look] = RULES.find(([pattern]) => pattern.test(text)) || [];
  if (!look || !Object.keys(S.config || {}).length) return { text, short, state: 'open', found: [] };
  const found = look(text);
  return { text, short, state: found.length ? 'here' : 'missing', found };
}
export const needsOf = (e) => e.hardware.map(need);
export const fits = (e) => e.hardware.length > 0 && needsOf(e).every((n) => n.state === 'here');
