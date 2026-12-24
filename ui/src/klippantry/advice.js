// What to do next for a calm printer: decided from the configuration and the
// saved runs. No page, no server: everything comes in through `f`.
//   f.kinematics, f.accelerometers, f.probes, f.tester, f.shaper, f.used {x: {name, freq}, y}, f.maxAccel, f.center
//   f.noise {worst}, f.belts {time, similarity, shift}, f.found {x: {name, freq, vibrations, maxAccel}, y}, f.foundAt
//   f.off {file, sections}  accelerometer commented out in the configuration
//   f.repaired  when work on the mechanics was last ticked off, f.missing(id) add-on not installed, f.drivers
// → [{ id, level, vars, run | copy | addons | href }], most important first
const GUIDE = 'https://www.klipper3d.org/Measuring_Resonances.html';
const up = (s) => String(s || '').toUpperCase();
export const configured = (shaper, axis) => ({ name: shaper?.[`shaper_type_${axis}`] || shaper?.shaper_type || 'mzv', freq: +shaper?.[`shaper_freq_${axis}`] || 0 });

export const shaperText = (shaper) => ['x', 'y'].filter((a) => configured(shaper, a).freq)
  .map((a) => { const c = configured(shaper, a); return `${up(a)} ${up(c.name)} ${c.freq} Hz`; }).join(', ');

export function advice(f) {
  const out = [];
  const say = (id, level, vars, act) => out.push({ id, level, vars, ...act });
  const has = (name) => f.probes.some((p) => p.name === name);
  const point = `probe_points: ${(f.center || [100, 100]).map(Math.round).join(', ')}, 20`;

  if (!f.accelerometers.length) {
    if (has('Beacon')) say('beacon_accel', 'warn', {}, { copy: `[resonance_tester]\naccel_chip: beacon\n${point}` });
    else if (has('Cartographer')) say('carto_accel', 'warn', {}, { href: 'https://docs.cartographer3d.com' });
    else if (shaperText(f.shaper)) say(f.off ? 'shaper_set_off' : 'shaper_set', '', { list: shaperText(f.shaper), file: f.off?.file }, f.off ? {} : { href: GUIDE });
    else if (f.off) say('accel_off', 'warn', { file: f.off.file }, {});
    else say('no_accel', 'warn', {}, { href: GUIDE });
    return out;
  }
  if (!f.tester) {
    say('no_tester', 'warn', { chip: f.accelerometers[0].section }, { copy: `[resonance_tester]\naccel_chip: ${f.accelerometers[0].section}\n${point}` });
    return out;
  }
  if (!f.noise) say('noise', '', {}, { run: 'noise' });
  else if (f.noise.worst >= 100) say('noise_high', 'warn', { v: Math.round(f.noise.worst) }, { run: 'noise' });

  // Belts first: a shaper measured on uneven belts has to be measured again.
  if (/corexy|corexz/.test(f.kinematics)) {
    const b = f.belts;
    if (!b) say('belts', '', {}, { run: 'belts' });
    else if (f.repaired > b.time) say('belts_old', 'warn', {}, { run: 'belts' });
    else if (b.similarity < 70 || Math.abs(b.shift) > 8) {
      say('belts_off', 'warn', { v: Math.round(b.similarity), f: Math.abs(b.shift).toFixed(1) }, { addons: ['live-belt-tension', 'klippain-shaketune'].filter(f.missing) });
    }
  } else if (f.kinematics === 'cartesian' && f.tester.accel_chip && !f.tester.accel_chip_y) say('bed_sensor', '', {}, {});

  const axes = ['x', 'y'].filter((a) => f.found?.[a]);
  const set = ['x', 'y'].filter((a) => configured(f.shaper, a).freq);
  if (!axes.length) {
    if (!set.length) say('shaper', 'warn', {}, { run: 'shaper' });
    else say('shaper_unknown', '', { list: shaperText(f.shaper) }, { run: 'shaper' });
  } else if (f.repaired > f.foundAt) say('shaper_old', 'warn', {}, { run: 'shaper' });
  else {
    const differ = axes.filter((a) => { const c = configured(f.shaper, a); return c.name !== f.found[a].name || Math.abs(c.freq - f.found[a].freq) > 0.02 * f.found[a].freq; });
    if (differ.length) {
      const same = (c, n) => c && c.name === n.name && Math.abs(c.freq - n.freq) < 0.06;
      const running = differ.every((a) => same(f.used?.[a], f.found[a]));
      say(running ? 'shaper_running' : 'shaper_unsaved', running ? '' : 'warn', { list: differ.map((a) => { const c = configured(f.shaper, a); const n = f.found[a]; return `${up(a)} ${c.freq ? `${up(c.name)} ${c.freq}` : '–'} → ${up(n.name)} ${n.freq} Hz`; }).join(', ') },
        { copy: `[input_shaper]\n${axes.map((a) => `shaper_type_${a}: ${f.found[a].name}\nshaper_freq_${a}: ${f.found[a].freq}`).join('\n')}` });
    }
    const limit = Math.min(...axes.map((a) => f.found[a].maxAccel || Infinity));
    if (Number.isFinite(limit) && f.maxAccel > limit) say('accel_high', 'warn', { now: f.maxAccel, to: limit }, { copy: `max_accel: ${limit}` });
    const rest = Math.max(...axes.map((a) => f.found[a].vibrations || 0));
    if (rest > 5) say('rest', 'warn', { v: rest.toFixed(1) }, { addons: ['klippain-shaketune'].filter(f.missing) });
  }
  const motor = ['klipper-phase-correction', 'chopper-resonance-tuner', 'klipper-tmc-autotune'].filter(f.missing);
  if (f.drivers && motor.length === 3) say('motors', '', {}, { addons: motor });
  return out;
}
