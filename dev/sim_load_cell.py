"""A load cell probe that feels something, only for the simulator, which has no sensor.

Copy it to klippy/extras and put [sim_load_cell] first in printer.cfg. Then
[load_cell_probe] and [load_cell ...] accept `sensor_type: sim_load_cell`. The signal has
noise, creeps, and moves with the nozzle's heat. SIM_PRESS GRAMS=280 SECONDS=0.4 presses it,
SIM_FAULT KIND=spike|shift|error|silent does what a loose wire does.
Never use it on a real printer.
"""
import math
import random

from . import hx71x, load_cell, load_cell_probe

STEP, RATE, PER_GRAM, COLD = 0.1, 80, 54., 85515.


class SimCell:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.clients, self.presses = [], []
        self.errors = 0
        self.shift = self.spike = self.creep = 0.
        self.warm = self.silent = 0.
        self.timer = self.reactor.register_timer(self.step)
        self.printer.register_event_handler("klippy:ready", self.start)
        gcode = self.printer.lookup_object("gcode")
        gcode.register_command("SIM_PRESS", self.press)
        gcode.register_command("SIM_FAULT", self.fault)

    def start(self):
        self.mcu = self.printer.lookup_object("mcu")
        self.last = self.now()
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def now(self):
        return self.reactor.monotonic()     # the simulator's controller runs slower than the clock

    def press(self, gcmd):
        self.push(gcmd.get_float("GRAMS", 280.), gcmd.get_float("SECONDS", .4, above=0.))

    def push(self, grams, seconds, after=0.2):
        self.presses.append((self.now() + after, seconds, grams))

    def fault(self, gcmd):
        kind = gcmd.get("KIND")
        if kind == "spike":
            self.spike = 17000.
        elif kind == "shift":
            self.shift += 1000.
        elif kind == "error":
            self.errors += 1
        elif kind == "silent":
            self.silent = self.now() + 8.

    def load(self, time):
        grams = self.shift + self.creep + random.gauss(0., 1.5) - 14.7 * self.warm
        for start, seconds, force in self.presses:
            part = (time - start) / seconds
            if 0. <= part < 1.:
                # a short touch is a bump, a long one a weight that lies there
                grams += force * (math.sin(math.pi * part) if seconds < 2. else 1.)
        return grams

    def step(self, eventtime):
        end = eventtime
        extruder = self.printer.lookup_object("extruder", None)
        if extruder is not None:
            heat = extruder.get_status(eventtime)["temperature"] - 25.
            self.warm += (heat - self.warm) * STEP / 20.
        self.creep += 6. / 60. * STEP
        rows = []
        while self.last + 1. / RATE <= end:
            self.last += 1. / RATE
            rows.append((round(self.last, 6), int(COLD + PER_GRAM * (self.load(self.last) + self.spike)), 0.))
            self.spike = 0.
        self.presses = [p for p in self.presses if p[0] + p[1] > end]
        if rows and end > self.silent:
            msg = {"data": rows, "errors": self.errors, "overflows": 0}
            self.clients = [c for c in self.clients if c(msg)]
        return eventtime + STEP

    # what load_cell.py asks of a sensor
    def add_client(self, callback):
        self.clients.append(callback)

    def get_mcu(self):
        return self.mcu

    def get_samples_per_second(self):
        return RATE

    def get_range(self):
        return -0x800000, 0x7FFFFF

    def get_status(self, eventtime):
        return {"errors": self.errors, "overflows": 0, "sample_rate": RATE}


class SimProbe:
    """Stands in for load_cell_probe: the same options and commands, without a controller."""
    def __init__(self, config):
        self.printer = config.get_printer()
        config.getchoice("sensor_type", {"sim_load_cell": 1})
        self.sensor = SimCell(config)
        self.cell = load_cell.LoadCell(config, self.sensor)
        self.limit = config.getint("force_safety_limit", 2000)
        config.getint("trigger_force", 75)
        config.getfloat("z_offset", 0.)
        self.printer.register_event_handler("klippy:connect", self.commands)

    def commands(self):
        gcode = self.printer.lookup_object("gcode")
        gcode.register_command("LOAD_CELL_TEST_TAP", self.test_tap)
        gcode.register_command("PROBE_ACCURACY", None)      # of a [probe] beside it
        gcode.register_command("PROBE_ACCURACY", self.accuracy)

    def touch(self, gcmd):
        reactor = self.printer.get_reactor()
        away = self.cell.avg_counts(16) - (self.cell.get_reference_tare_counts() or 0)
        if abs(away) > self.limit * (self.cell.get_counts_per_gram() or 1.):
            raise gcmd.error("Load cell probe: the load is beyond the safety limit")
        self.sensor.push(random.uniform(230., 390.), .4)
        reactor.pause(reactor.monotonic() + 1.5)

    def test_tap(self, gcmd):
        gcmd.respond_info("Tap the load cell 3 times:")
        for _ in range(3):
            self.touch(gcmd)
            gcmd.respond_info("Tap Detected!")
        gcmd.respond_info("Test complete, 3 taps detected")

    def accuracy(self, gcmd):
        seen = []
        for _ in range(gcmd.get_int("SAMPLES", 10, minval=1)):
            self.touch(gcmd)
            seen.append(random.gauss(.052, .003))
            gcmd.respond_info("probe: at 117.500,117.500 bed will contact at z=%.6f" % seen[-1])
        mean = sum(seen) / len(seen)
        gcmd.respond_info(
            "probe accuracy results: maximum %.6f, minimum %.6f, range %.6f, average %.6f, median %.6f,"
            " standard deviation %.6f" % (max(seen), min(seen), max(seen) - min(seen), mean,
                                          sorted(seen)[len(seen) // 2],
                                          (sum((v - mean) ** 2 for v in seen) / len(seen)) ** .5))

    def get_status(self, eventtime):
        return self.cell.get_status(eventtime)


def load_config(config):
    hx71x.HX71X_SENSOR_TYPES["sim_load_cell"] = SimCell
    load_cell_probe.load_config = SimProbe
