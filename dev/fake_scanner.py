"""Stand-in for a bed scanner, only for trying the probe set-up in the simulator.

Copy it over cartographer.py, beacon.py, probe_eddy_current.py or probe_eddy_ng.py in
klippy/extras. It answers the same commands and saves the same sections, but measures
nothing: the simulator's Z endstop pin plays the probe. In the package probe_eddy_ng the
import is `from ..`. The set-up knows the current plugin by the words cartographer.extra.
"""
import json
from . import manual_probe, probe

PIN = "^PC4"
MANUAL = {"CARTOGRAPHER_SCAN_CALIBRATE": ("cartographer scan_model default", "coefficients"),
          "BEACON_CALIBRATE": ("beacon model default", "model_coef"),
          "PROBE_EDDY_CURRENT_CALIBRATE": (None, "calibrate"),
          "PROBE_EDDY_NG_SETUP": (None, "calibration_version")}
DIRECT = {"CARTOGRAPHER_TOUCH_CALIBRATE": ("cartographer touch_model default", "threshold"),
          "BEACON_AUTO_CALIBRATE": ("beacon model default", "model_coef"),
          "LDC_CALIBRATE_DRIVE_CURRENT": (None, "reg_drive_current"),
          "PROBE_EDDY_CURRENT_TAP_CALIBRATE": (None, "tap_threshold"),
          "PROBE_EDDY_NG_STATUS": None, "PROBE_EDDY_NG_TAP": None}
KIND = {"cartographer": "CARTOGRAPHER", "beacon": "BEACON", "probe_eddy_ng": "PROBE_EDDY_NG",
        "probe_eddy_current": ("PROBE_EDDY_CURRENT", "LDC_")}


class FakeScanner(probe.PrinterProbe):
    def __init__(self, config):
        self.section = config.get_name()
        for option in config.get_prefix_options(""):
            config.get(option)              # the real module knows them all
        zconfig = config.getsection("stepper_z")
        kind = self.section.split()[0]
        if kind in ("cartographer", "beacon") and zconfig.getfloat("homing_retract_dist", 5., note_valid=False):
            raise config.error("Option 'homing_retract_dist' in section 'stepper_z' must be set to 0")
        for option, value in (("pin", PIN), ("z_offset", "0")):
            if not config.fileconfig.has_option(self.section, option):
                config.fileconfig.set(self.section, option, value)
        super().__init__(config)
        self.calibrated = any(config.has_section(s) for s, _ in filter(None, MANUAL.values()) if s) or any(
            config.get(o, None) for s, o in filter(None, MANUAL.values()) if s is None)
        self.gcode = self.printer.lookup_object("gcode")
        for table, handler in ((MANUAL, self.manual), (DIRECT, self.direct)):
            for name in table:
                if name.startswith(KIND[kind]):
                    self.gcode.register_command(name, handler, desc="stand-in")
        self.printer.register_event_handler("klippy:connect", self.connect)

    def connect(self):
        """The pin cannot measure a bed, so these two only answer."""
        for name, handler in (("PROBE_ACCURACY", self.accuracy), ("BED_MESH_CALIBRATE", self.mesh)):
            self.gcode.register_command(name, None)
            self.gcode.register_command(name, handler)

    def accuracy(self, gcmd):
        self.homed(gcmd)
        gcmd.respond_info("stand-in: probe accuracy results: maximum 0.002, minimum 0.000, range 0.002")

    def homed(self, gcmd):
        now = self.printer.get_reactor().monotonic()
        if self.printer.lookup_object("toolhead").get_status(now)["homed_axes"] != "xyz":
            raise gcmd.error("Must home before probing")

    def mesh(self, gcmd):
        self.homed(gcmd)
        saved = dict(version=1, points="\n  0.01, 0.02, 0.01\n  0.00, 0.01, 0.02\n  0.01, 0.01, 0.00", tension=0.2,
                     algo="lagrange", x_count=3, y_count=3, mesh_x_pps=2, mesh_y_pps=2,
                     min_x=10, min_y=10, max_x=200, max_y=200)
        for option, value in saved.items():
            self.printer.lookup_object("configfile").set("bed_mesh default", option, value)
        gcmd.respond_info("stand-in: mesh saved to profile [default]. SAVE_CONFIG keeps it.")

    def save(self, target, value):
        section, option = target
        self.printer.lookup_object("configfile").set(section or self.section, option, value)
        self.gcode.respond_info("stand-in: %s of [%s] measured. SAVE_CONFIG keeps it." % (option, section or self.section))

    def manual(self, gcmd):
        toolhead = self.printer.lookup_object("toolhead")
        now = self.printer.get_reactor().monotonic()
        homed = toolhead.get_status(now)["homed_axes"]
        if "x" not in homed or "y" not in homed:
            raise gcmd.error("Must home X and Y before calibration")
        if "z" not in homed:
            position = toolhead.get_position()
            position[2] = toolhead.get_status(now)["axis_maximum"][2] - 10.
            toolhead.set_position(position, homing_axes="z")
        target = MANUAL[gcmd.get_command()]
        manual_probe.ManualProbeHelper(self.printer, gcmd, lambda result: result and self.save(target, json.dumps([1.5, 2.5])))

    def direct(self, gcmd):
        target = DIRECT[gcmd.get_command()]
        if target:
            self.save(target, "15")
        else:
            gcmd.respond_info("stand-in: Last coil value: 3189314.38 raw: 0x4409e8b")


def load_config(config):
    scanner = FakeScanner(config)
    config.get_printer().add_object("probe", scanner)
    return scanner


class SavedModel:
    def __init__(self, config):
        for option in config.get_prefix_options(""):
            config.get(option)


def load_config_prefix(config):
    # [cartographer scan_model default] is a saved result, [probe_eddy_current btt_eddy] a probe.
    return SavedModel(config) if "model" in config.get_name() else load_config(config)
