"""Klipper src/*/Kconfig choices. Send the same allowed values to the dialog."""
import re

from .util import UserError

STM32 = {
    "f031": (0, 4), "f042": (0, 4, 8), "f070": (0, 4, 8), "f072": (0, 4, 8, 16),
    "f103": (0, 2, 4, 8, 16, 20, 28, 32, 34, 36, 64),
    "f207": (0, 16, 32), "f401": (0, 16, 32, 48, 64),
    "f405": (0, 16, 32, 48, 64, 128.5), "f407": (0, 16, 32, 48, 64, 128.5),
    "f429": (0, 16, 32, 48, 64, 128.5), "f446": (0, 32, 64),
    "f765": (0, 32, 128), "g070": (0, 8), "g071": (0, 8),
    "g0b0": (0, 8), "g0b1": (0, 8), "g431": (0, 8), "g474": (0, 8),
    "h723": (0, 128), "h743": (0, 128), "h750": (0, 32, 128), "l412": (0,),
}
START = {0: "0000", 2: "800", 4: "1000", 8: "2000", 16: "4000", 20: "5000",
         28: "7000", 32: "8000", 34: "8800", 36: "9000", 48: "C000",
         64: "10000", 128: "20000", 128.5: "20200"}
CLOCK = {8: "8M", 12: "12M", 16: "16M", 20: "20M", 24: "24M", 25: "25M", "internal": "INTERNAL"}
PINS = {"PA11/PA12": "STM32_USB_PA11_PA12", "PA9/PA10": "STM32_USB_PA11_PA12_REMAP",
        "PB14/PB15": "STM32_USB_PB14_PB15"}
UART = {"USART1 PA10/PA9": "STM32_SERIAL_USART1", "USART2 PA3/PA2": "STM32_SERIAL_USART2",
        "USART3 PB11/PB10": "STM32_SERIAL_USART3"}
SAM = {"sam3x8e": 0x80000, "sam3x8c": 0x80000, "sam4s8c": 0x400000,
       "sam4e8e": 0x400000, "same70q20b": 0}
SAMD = ("samd21g18", "samd21e18", "samd21j18", "samd21e15", "samd51g19", "samd51j19",
        "samd51n19", "samd51p20", "same51j19", "same51n19", "same54p20")
SAM_CLOCK = {.032768: "X32K", 25: "X25M", "internal": "INTERNAL"}
SPEEDS = (1000000, 500000, 250000)
GPIO = list(range(30))
# Where Katapult starts Klipper, KiB. Its own src/stm32/Kconfig offers fewer offsets.
KATAPULT = {"f042": 8, "f072": 8, "f103": 8, "f207": 32, "f401": 32, "f405": 32, "f407": 32, "f429": 32,
            "f446": 32, "g0b1": 8, "g431": 8, "h723": 128, "h743": 128, "h750": 32}
AVR = ("at90usb1286", "at90usb646", "atmega32u4")
CHIPS = {}


def can_pins(part):
    """(CAN bus, USB to CAN bridge) pins of an STM32, as in src/stm32/Kconfig."""
    family = part[:2]
    fd = part == "g0b1" or family in ("h7", "g4")
    f4 = part in ("f405", "f407", "f429", "f446")
    if not (fd or f4 or part in ("f042", "f072", "f103", "f207")):
        return [], []
    pins = ["PB8/PB9", "PD0/PD1"]
    if fd:
        pins += ["PB0/PB1", "PB12/PB13", "PD12/PD13", "PC2/PC3"]
    if part == "h743":
        pins.append("PH13/PH14")
    if f4:
        pins += ["PB12/PB13", "PI9/PH13"]
    if f4 or family == "h7":
        pins.append("PB5/PB6")
    bridge = [] if part == "f103" else pins + (["PB5/PB6"] if part == "g0b1" else [])
    return pins + ["PA11/PA12", "PA11/PB9"], bridge


for part, sizes in STM32.items():
    pins = [] if part in ("f031", "g070", "g071") else ["PA11/PA12"]
    if part in ("f042", "f070"):
        pins.append("PA9/PA10")
    if part in ("h743", "h750"):
        pins.append("PB14/PB15")
    clocks = list(CLOCK)
    if part in ("f103", "f070"):
        clocks.remove("internal")
    ports = list(UART)[:2] if part.startswith("f0") or part == "f401" else list(UART)
    can, bridge = can_pins(part)
    CHIPS["stm32" + part] = dict(arch="STM32", bootloader=sizes, crystal=clocks, usb=pins, serial=ports,
                                 can=can, bridge=bridge, katapult=KATAPULT.get(part))
for chip in ("lpc1768", "lpc1769"):
    CHIPS[chip] = dict(arch="LPC176X", bootloader=(0, 16))
for chip in ("rp2040", "rp2350"):
    CHIPS[chip] = dict(arch="RPXXXX", bootloader=(0, 16), can="gpio", bridge="gpio", katapult=16)
for chip in SAM:
    CHIPS[chip] = dict(arch="ATSAM")
for chip in SAMD:
    small = chip.startswith("samd21")
    CHIPS[chip] = dict(arch="ATSAMD", bootloader=(0, 8, 16) if small else (0, 16),
                       crystal=(.032768, "internal") if small else list(SAM_CLOCK))
for chip in AVR:
    CHIPS[chip] = dict(arch="AVR", crystal=(8, 16))


def flash_start(mcu, arch, offset):
    prefix = {"LPC176X": "LPC", "ATSAMD": "SAMD"}.get(arch, arch)
    start = "0100" if mcu == "rp2040" and not offset else START[offset]
    return prefix + "_FLASH_START_" + start, int(start, 16)


def defaults(chip, spec, symbols):
    # These Kconfig choices default to the first visible entry. CHIPS
    # already restricts each menu to values available on this model.
    arch = spec["arch"]
    menus = {}
    if "bootloader" in spec:
        menus["bootloader"] = {flash_start(chip, arch, n)[0]: n for n in spec["bootloader"]}
    if arch == "STM32":
        menus["crystal"] = {"STM32_CLOCK_REF_" + CLOCK[n]: n for n in spec["crystal"]}
        key, pins = ("usb", PINS) if spec["usb"] else ("serial", UART)
        menus[key] = {pins[v]: v for v in spec[key]}
    elif arch == "ATSAMD":
        menus["crystal"] = {"CLOCK_REF_" + SAM_CLOCK[n]: n for n in spec["crystal"]}
    elif arch == "AVR":
        menus["crystal"] = {"AVR_FREQ_%d000000" % n: n for n in spec["crystal"]}
    result = {}
    for key, menu in menus.items():
        for symbol in symbols:
            if symbol in menu:
                result[key] = menu[symbol]
                break
    return result


def choices(klipper):
    # Older checkouts may have fewer USB flash targets. Read the dispatch
    # table as text, without importing or executing the printer's script.
    try:
        script = (klipper / "scripts/flash_usb.py").read_text(errors="replace")
    except OSError:
        script = ""
    table = re.search(r"MCUTYPES\s*=\s*\{([^}]*)\}", script)
    prefixes = tuple(re.findall(r"""['"]([a-z0-9]+)['"]\s*:\s*flash_""", table[1])) if table else ()
    result = {}
    tables = {}
    for chip, spec in CHIPS.items():
        arch = spec["arch"]
        if arch not in tables:
            folder = "rp2040" if arch == "RPXXXX" else arch.lower()
            try:
                text = (klipper / "src" / folder / "Kconfig").read_text(errors="replace")
            except OSError:
                text = ""
            tables[arch] = re.findall(r"^\s*config\s+(\w+)", text, re.M)
        offsets = []
        if chip.startswith(prefixes) and chip not in AVR and spec.get("usb") != []:
            offsets = spec.get("bootloader", [None])
            if chip in SAMD:  # The ATSAMD Makefile passes a fixed bossac offset.
                offsets = [8 if chip.startswith("samd21") else 16]
        result[chip] = dict(spec, update=offsets, defaults=defaults(chip, spec, tables[arch]))
    return result


def can_lines(mcu, spec, profile, answers, connection):
    """The symbols that replace the USB or serial choice."""
    speed, pins = answers.get("speed", SPEEDS[0]), profile.get("can")
    if speed not in SPEEDS or isinstance(speed, bool) or not spec.get(connection):
        raise UserError("board_settings")
    bridge = connection == "bridge"
    lines = ["CANBUS_FREQUENCY=%d" % speed]
    if spec["can"] == "gpio":
        if pins:
            rx, tx = (int(p.removeprefix("gpio")) for p in pins.split("/"))
        else:
            rx, tx = answers.get("can_rx"), answers.get("can_tx")
        if type(rx) is not int or type(tx) is not int or rx == tx or rx not in GPIO or tx not in GPIO:
            raise UserError("board_settings")
        lines += ["RPXXXX_USBCANBUS=y" if bridge else "RPXXXX_CANBUS=y",
                  "RPXXXX_CANBUS_GPIO_RX=%d" % rx, "RPXXXX_CANBUS_GPIO_TX=%d" % tx]
    else:
        pins = pins or answers.get("can")
        if pins not in spec[connection]:
            raise UserError("board_settings")
        if bridge:
            lines.append("STM32_USBCANBUS_PA11_PA12=y")
        menu = "" if pins.startswith("PA11") else "CMENU_" if bridge else "MMENU_"
        lines.append("STM32_%sCANBUS_%s=y" % (menu, pins.replace("/", "_")))
    if profile.get("startup"):      # a pin that switches the board to CAN
        lines.append('INITIAL_PINS="%s"' % profile["startup"])
    return lines


def settings(mcu, profile, answers):
    if (not isinstance(mcu, str) or mcu not in CHIPS or not isinstance(answers, dict)
            or profile.get("manual")):
        raise UserError("board_settings")
    spec = CHIPS[mcu]
    arch = spec["arch"]
    model = mcu if arch == "AVR" else mcu.upper()
    lines = ["MACH_" + arch, "MACH_" + model, "LOW_LEVEL_OPTIONS"]

    def value(key):
        wanted = profile.get(key)
        if wanted is None:
            wanted = answers.get(key)
        elif key in answers and answers[key] != wanted:
            raise UserError("board_settings")
        for option in spec[key]:
            if not isinstance(wanted, bool) and wanted == option:
                return option
        raise UserError("board_settings")

    offset = value("bootloader") if "bootloader" in spec else None
    clock = value("crystal") if "crystal" in spec else None
    address = SAM.get(mcu)
    connection = answers.get("connection", "usb")
    if connection not in ("usb", "can", "bridge"):
        raise UserError("board_settings")
    serial = profile.get("serial") or (spec.get("serial") if spec.get("usb") == [] else None)
    can = []
    if connection != "usb":
        serial = None
        can = can_lines(mcu, spec, profile, answers, connection)
    if offset is not None:
        symbol, start = flash_start(mcu, arch, offset)
        lines.append(symbol)
        address = {"STM32": 0x8000000, "RPXXXX": 0x10000000}.get(arch, 0) + start
        if symbol.endswith("_0100") and profile.get("flash_chip"):
            lines.append("RP2040_FLASH_" + profile["flash_chip"])
    if arch == "STM32":
        lines.append("STM32_CLOCK_REF_" + CLOCK[clock])
        if can:
            pass
        elif serial:
            port = answers.get("serial")
            if port not in serial or port not in spec["serial"]:
                raise UserError("board_settings")
            lines.append(UART[port])
        else:
            pins = value("usb")
            if mcu == "stm32f070" and pins == "PA9/PA10":
                lines.append("MACH_STM32F070x6")
            lines.append(PINS[pins])
    elif not can:
        lines.append("LPC_USB" if arch == "LPC176X" else arch + "_USB")
        if arch == "ATSAMD":
            lines.append("CLOCK_REF_" + SAM_CLOCK[clock])
        if arch == "AVR":
            lines.append("AVR_FREQ_%d000000" % clock)
    return dict(kconfig=["CONFIG_%s=y" % line for line in lines] + ["CONFIG_" + line for line in can],
                address=address, offset=offset, uart=bool(serial), connection=connection,
                speed=answers.get("speed", SPEEDS[0]) if can else None)


def katapult(mcu, profile, answers):
    """Katapult for the same chip, pins and speed, and the place it starts Klipper from."""
    offset = profile.get("katapult") or CHIPS.get(mcu, {}).get("katapult")
    if not offset or not isinstance(answers, dict):
        raise UserError("board_settings")
    answers = {k: v for k, v in answers.items() if k != "bootloader"}
    if answers.get("connection") == "bridge":       # as the guides do: a bridge is flashed over USB
        answers = {k: v for k, v in answers.items() if k == "crystal"}
        if CHIPS[mcu]["arch"] == "STM32":
            answers["usb"] = "PA11/PA12"
    built = settings(mcu, dict(profile, bootloader=offset), answers)
    pins = profile.get("can") or answers.get("can")
    if built["uart"] or built["connection"] == "can" and pins == "PB5/PB6" and mcu.startswith("stm32h7"):
        raise UserError("board_settings")
    start = flash_start(mcu, CHIPS[mcu]["arch"], offset)[0]
    extra = []
    if mcu == "rp2040" and profile.get("flash_chip"):
        extra = ["CONFIG_RP2040_FLASH_%s=y" % profile["flash_chip"]]
    if mcu.startswith("rp"):
        own = "RPXXXX_FLASH_START_" + ("0100" if mcu == "rp2040" else "0000")
    else:
        own = start.replace("FLASH_START", "APP_START")
    return dict(built, launch=built["address"], address=0x8000000 if mcu.startswith("stm32") else 0x10000000,
                kconfig=[line.replace(start, own) for line in built["kconfig"]] + extra)
