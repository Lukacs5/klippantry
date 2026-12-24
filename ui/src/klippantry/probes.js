// What the store and the USB dialog need to know about the probe set-up.
import { h, t } from './core.js';

// Catalog entry → solution of the set-up page.
export const PROBE_SETUP = { 'cartographer3d-plugin': 'cartographer', 'beacon-klipper': 'beacon', eddy: 'eddy', 'eddy-ng': 'eddy-ng' };
export const alphaTag = () => h('span', { class: 'tag warn' }, t('probe.alpha'));
export const setupLink = (solution) => `#/calibrate/probe${solution ? `-${solution}` : ''}`;
