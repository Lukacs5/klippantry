"""Read the board descriptions shipped with the selected Klipper checkout."""
import re
from functools import lru_cache
from pathlib import Path

PATTERNS = ("generic-*.cfg", "printer-*.cfg", "sample-*-canbus*.cfg")
CHIP = re.compile(
    r"\b(?:STM32[A-Z]\d[A-Z0-9]{2}(?:x[0-9a-z])?|(?:GD|HC)32[A-Z]\d{3}|N32G45[25]|"
    r"LPC176[89]|RP2\d{3}|(?:AT)?SAM(?:[DE]\d\d[A-Z]\d\d[AB]?|[34][A-Z]\d[A-Z])|"
    r"ATmega\d+(?:P|U4)?|AT90USB\d+)\b", re.I)


def chip_name(value):
    """Strip the device suffix used in CONFIG_MCU and USB product strings."""
    value = value.upper()
    if value.startswith("STM32"):
        return value[:9]
    value = value.removeprefix("AT") if value.startswith("ATSAM") else value
    if value.startswith(("SAMD", "SAME5")):
        return value.removesuffix("A")
    return value


def single(values):
    values = set(values)
    return values.pop() if len(values) == 1 else None


def board_name(file, head):
    match = re.search(r"(?i)^(?:this file contains .*?\bfor|for) (?:the |an? )?"
                      r"(.{2,85}?)(?: boards?)?(?:\.(?= |$)| to use this config|$)", head)
    if match and not re.search(r"(?i)\b(?:firmware|compiled|select|controller attached)\b", match[1]):
        return match[1]
    return re.sub(r"^(generic|printer|sample)-", "", Path(file).stem).replace("-", " ")


def bootloader(head):
    sizes = {int(n) for n in re.findall(
        r'(?i)(?<![.\w])(\d{1,3})\s*Ki?B\s+(?:HID )?bootloader\b', head)}
    sizes.update(int(n) for n in re.findall(
        r'(?i)bootloader offset(?: of|:)?\s+"?(\d{1,3})\s*Ki?B\b', head))
    if re.search(r"(?i)\bno bootloader\b", head):
        sizes.add(0)
    if re.search(r"(?i)128KiB \+ 512 byte offset", head):
        sizes.add(128.5)
    for address in re.findall(r"(?i)(?:memory location|bootloader offset at) (0x0?80[0-9a-f]{5})\b", head):
        size = (int(address, 16) - 0x8000000) / 1024
        sizes.add(int(size) if size.is_integer() else size)
    return single(sizes)


def flashing(head, no_make):
    dfu = re.search(r'(?i)\b(?:DFU(?: mode|-util)|(?:via|using|with) DFU)\b', head)
    if re.search(r"(?i)\bSD[ -]?card\b", head) and re.search(r"(?i)\b(?:copy|copying|put|rename|flash)\b", head):
        if dfu or "cp out/klipper.bin" in head and "update_mks_robin.py" in head:
            return None, None
        names = set(re.findall(r"(?ai)\b([a-z0-9_][a-z0-9_.-]*\.(?:bin|cbd))\b", head))
        if len(names) > 1:
            names.discard("klipper.bin")
        name = single(names)
        if name and "xxxx" in name.lower():
            name = None
        return "sd", name
    if re.search(r"(?i)\bklipper\.uf2\b", head):
        return "uf2", None
    if dfu:
        return "dfu", None
    if no_make:
        return None, None
    if re.search(r'(?i)\b(?:run(?: the command)?:? |use "?|sudo )make flash\b', head):
        return "make", None
    return None, None


def parse(file, content):
    lines = []
    for line in content.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            break
        lines.append(line)
    text = "\n".join(lines).strip()
    head = " ".join(" ".join(line.lstrip(" #") for line in lines).split())
    chips = sorted({chip_name(c) for c in CHIP.findall(head)})
    crystals = {int(n) for n in re.findall(r"(?i)(?<![.\w])(\d{1,3})\s*MHz (?:crystal|clock)\b", head)}
    if re.search(r"(?i)32\.768\s*kHz crystal", head):
        crystals.add(.032768)
    pins = re.findall(r"(?i)\bUSB\s*\(?\s*(?:on )?(P[A-Z]\d+/P[A-Z]\d+)\b", head)
    pins += re.findall(r"(?i)\b(P[A-Z]\d+/P[A-Z]\d+) for serial over USB", head)
    serial = re.findall(r"(?i)\bserial\s*\(?\s*(?:on )?(?:# )?(USART\d P[A-Z]\d+/P[A-Z]\d+)", head)
    can = re.findall(r"(?i)\bCAN bus\s*\(?\s*on (P[A-Z]\d+/P[A-Z]\d+|gpio\d+/gpio\d+)\b", head)
    # These require additional menuconfig settings outside our tables.
    manual = bool(re.search(r"(?i)GPIO pins to set|Disable SWD at startup|set a couple of GPIOs|"
                            r"uncheck USB|serial PA\d+|change to make menuconfig Kconfig", head))
    no_make = bool(re.search(r'(?i)make flash"? (?:command )?(?:does|will) not work', head))
    flash, filename = flashing(head, no_make)
    converter = None
    if filename:
        for script in ("update_mks_robin.py", "update_chitu.py"):
            if "scripts/" + script + " " in head:
                converter = script
        if "arm-none-eabi-objcopy -O srec" in head:
            converter = "srec"
    return dict(file=file, name=board_name(file, head), chip=single(chips), chips=chips,
                bootloader=bootloader(head), crystal=single(crystals),
                usb=single(p.upper() for p in pins),
                can=single(p.lower() if p.lower().startswith("gpio") else p.upper() for p in can),
                serial=sorted(set(p.upper() for p in serial)) if not pins else [],
                flash=flash, filename=filename, text=text, converter=converter,
                manual=manual, no_make=no_make)


def read(folder):
    try:
        return _read(folder, folder.stat().st_mtime_ns)
    except OSError:
        return {}, {}


@lru_cache(maxsize=8)
def _read(folder, stamp):
    profiles, examples = {}, {}
    for pattern in PATTERNS:
        for path in sorted(folder.glob(pattern)):
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > 512 * 1024:
                    continue
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            profiles[path.name] = parse(path.name, content)
            examples[path.name] = content
    return profiles, examples
