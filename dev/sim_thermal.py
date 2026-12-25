"""Heaters that heat, only for the simulator, whose thermistors always read the same.

Copy it to klippy/extras, put [sim_thermal] first in printer.cfg and set
`sensor_type: sim_thermal` for the heater. `sim_rate` is °C/s at full power,
`sim_top` the temperature it would reach. Never use it on a real printer.
"""
STEP = 0.3
ROOM = 25.


class SimThermal:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name().split()[-1]
        self.rate = config.getfloat("sim_rate", 4., above=0.)
        self.top = config.getfloat("sim_top", 330., above=ROOM)
        self.block = self.seen = ROOM
        self.timer = self.reactor.register_timer(self.step)
        self.printer.register_event_handler("klippy:ready", self.start)

    def start(self):
        self.heater = self.printer.lookup_object("heaters").lookup_heater(self.name)
        self.mcu = self.printer.lookup_object("mcu")
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def step(self, eventtime):
        loss = (self.block - ROOM) / (self.top - ROOM)
        self.block += (self.heater.last_pwm_value - loss) * self.rate * STEP
        self.seen += (self.block - self.seen) * STEP / 2.    # the thermistor lags behind
        self.callback(self.mcu.estimated_print_time(eventtime), self.seen)
        return eventtime + STEP

    def setup_minmax(self, min_temp, max_temp):
        pass

    def setup_callback(self, callback):
        self.callback = callback

    def get_report_time_delta(self):
        return STEP


def load_config(config):
    config.get_printer().load_object(config, "heaters").add_sensor_factory("sim_thermal", SimThermal)
