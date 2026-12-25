// The sums behind the guided calibrations; no page needed to test them.

// How a heater came to its target and held it. points: [[seconds, °C]], `hold`: seconds judged at the end.
export function settle(points, target, hold = 60) {
  if (points.length < 2) return null;
  const start = points[0][1]; const end = points[points.length - 1][0];
  const there = points.find(([, v]) => v >= target - 1);
  if (!there) return null;
  const after = points.filter(([s]) => s >= there[0]);
  const last = after.filter(([s]) => s >= end - hold).map(([, v]) => v);
  if (end - there[0] < hold || last.length < 5) return null;
  return {
    // From nearly there an overshoot says nothing.
    overshoot: target - start >= 20 ? Math.max(0, Math.max(...after.map(([, v]) => v)) - target) : null,
    rise: target - start >= 20 ? there[0] - points[0][0] : null,
    swing: (Math.max(...last) - Math.min(...last)) / 2,
    offset: last.reduce((a, b) => a + b, 0) / last.length - target,
  };
}

// before, after: mm from the extruder to the mark; asked: mm it was told to feed
export function feed({ before, after, asked, distance }) {
  if (![before, after, asked, distance].every((v) => Number.isFinite(v) && v >= 0) || !(before > after) || !asked || !distance) return null;
  const real = before - after;
  return { real, error: real / asked - 1, distance: Math.round(distance * real / asked * 1e4) / 1e4, odd: real / asked < 0.75 || real / asked > 1.25 };
}
