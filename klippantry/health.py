"""Stop history, link counters and checks for one printer."""
import asyncio
from collections import Counter, defaultdict, deque
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import re
import shutil
import time
import zipfile

from .catalog import git_info
from .moonraker import MoonrakerError
from .util import expand

ROOT = Path(__file__).resolve().parent.parent
REASONS = json.loads((ROOT / "catalog/data/reasons.json").read_text(encoding="utf-8"))
REASON = re.compile("|".join("(?P<%s>%s)" % (r["id"], r["pattern"])
                             for r in REASONS), re.I)
BY_ID = {r["id"]: r for r in REASONS}
TAIL = 8 << 20
CLOCK = re.compile(r"\((\d{1,15}(?:\.\d+)?) (\d{1,15}(?:\.\d+)?)\)$")
STATS = re.compile(r"Stats (\d{1,15}(?:\.\d+)?): ")
BOARD = re.compile(r"\bmcu '([^']+)'", re.I)
EXTRA = re.compile(r'  File ".*?/(?:extras|plugins)/([^"]+\.py)"')
TRANSITION = "Transition to shutdown state: "
MCU_STOP = re.compile(r"^MCU '[^']+' shutdown: ")
PREFIX = re.compile(r"^(?:(?:\w+\.)*(?:error|\w+Error): |!! |mcu '[^']+': )+", re.I)
FLAGS = re.compile(r"\b(ot|otpw|s2ga|s2gb|s2vsa|s2vsb|uv_cp|drv_err|reset|ola|olb)=1\b")


def tail(file, size):
    start = max(0, size - TAIL)
    file.seek(start)
    data = file.read(min(size, TAIL))
    if start:  # Never interpret a partial line as a new log entry.
        data = data.partition(b"\n")[2]
    return data.decode("utf-8", "replace")


@lru_cache(maxsize=8)
def cached_log(path, inode, size, mtime):
    with path.open("rb") as file:
        return parse_log(tail(file, size))


def read_log(path):
    try:
        s = path.stat()
        return cached_log(path, s.st_ino, s.st_size, s.st_mtime_ns)
    except OSError:
        return [], {}


def reason(line):
    message = PREFIX.sub("", line.removeprefix(TRANSITION))
    message = MCU_STOP.sub("", message)
    match = REASON.match(message) or REASON.match(line)
    return match.lastgroup if match else None


def parse_log(text):
    stops = deque(maxlen=10)
    bus_errors = Counter()
    samples = []
    offset = stamp = last = printing = None
    for line in text.splitlines():
        if line.startswith("Start printer at "):
            samples.clear()
            bus_errors.clear()
            last = stamp = offset = None
            printing = False
            clock = CLOCK.search(line)
            if clock:
                offset = float(clock[1]) - float(clock[2])
            continue
        stats = STATS.match(line)
        if stats:
            tick = float(stats[1])
            samples.append((tick, line))
            stamp = round(offset + tick, 3) if offset is not None else None
            if " sd_pos=" in line:
                printing = True
            continue
        if line.startswith("Starting SD card print"):
            printing = True
        elif line.startswith(("Finished SD card print", "Exiting SD card print")):
            printing = False
        elif last and last["id"] in ("serial", "can") and line.startswith("Loaded MCU '"):
            # Klippy retries opening the port for up to 90 seconds.
            board = BOARD.search(line)
            if board and board[1] == last["mcu"]:
                stops.popleft()
                last = None
            continue
        if last and last["id"] == "internal" and line.startswith('  File "'):
            frame = EXTRA.match(line)
            if frame:
                last["extra"] = frame[1]
        if not line or line[0].isspace() or len(line) > 4096:
            continue
        code = reason(line)
        if code in ("spi", "i2c") and not (line.startswith(TRANSITION) or MCU_STOP.match(line)):
            # A bad sensor read alone need not stop Klipper.
            bus_errors[code] += 1
            continue
        # One shutdown can produce a transition, a board dump and echoes
        # of "Command request" from every other board.
        if last:
            stop = MCU_STOP.match(line)
            if stop and line[stop.end():].strip() in ("", "Command request"):
                continue
            prior = last["id"]
            if prior in ("can", "serial") and code == "connect":
                continue
            # Klippy logs the category before the traceback gives the cause.
            if (prior in ("config", "protocol", "connect")
                    and line.startswith(("configparser.", "pins.error:", "msgproto.error:",
                                         "serialhdl.error:", "mcu.error:"))):
                code = code or prior
                stops.popleft()
            elif prior == "shutdown" and MCU_STOP.match(line):
                stops.popleft()
            elif code == prior and (line.startswith(TRANSITION)
                                    or last["line"].startswith(TRANSITION)
                                    or line == last["line"] and stamp == last["time"]):
                continue
        if not code:
            continue
        board = BOARD.search(line)
        last = dict(id=code, line=line, time=stamp, printing=printing,
                    mcu=board[1] if board else None, fault=code not in ("emergency", "requested"),
                    reason=BY_ID[code])
        if code == "tmc":
            last["flags"] = FLAGS.findall(line)
        stops.appendleft(last)
    stats = statistics(samples)
    if bus_errors:
        stats["bus_errors"] = dict(bus_errors)
    return list(stops), stats


def statistics(samples):
    if not samples:
        return {}
    end = samples[-1][0]
    boards, host, previous = {}, {}, {}
    stalls = None
    start = end
    for tick, line in reversed(samples):
        if end - tick > 3600:
            break
        start = tick
        name = None
        values = {}
        for word in line.split()[2:]:
            if word.endswith(":"):
                name = word[:-1]
                continue
            key, _, raw = word.partition("=")
            if not re.fullmatch(r"\d{1,20}(?:\.\d+)?", raw):
                continue
            value = float(raw)
            if key == "sysload":
                host[key] = max(host.get(key, 0), value)
            elif key == "memavail":
                host[key] = min(host.get(key, value), value)
            elif key == "print_stall":
                if stalls is not None:
                    host[key] = host.get(key, 0) + max(0, int(stalls - value))
                stalls = value
            elif name and key.startswith(("mcu_", "bytes_")):
                values.setdefault(name, {})[key] = value
        for name, row in values.items():
            board = boards.setdefault(name, {})
            # graphstats.py: 5 s reporting interval, 2.5 ms task budget.
            if "mcu_awake" in row:
                board["awake"] = max(board.get("awake", 0), row["mcu_awake"] * 20)
            if (tick - samples[0][0] >= 15 and "mcu_task_avg" in row
                    and "mcu_task_stddev" in row):
                load = row["mcu_task_avg"] + 3 * row["mcu_task_stddev"]
                board["load"] = max(board.get("load", 0), 100 * load / .0025)
            newer = previous.get(name, {})
            previous[name] = row
            for key in ("bytes_write", "bytes_retransmit", "bytes_invalid"):
                if key in row and key in newer:
                    delta = max(0, int(newer[key] - row[key]))
                    board[key] = board.get(key, 0) + delta
                    if key == "bytes_invalid" and delta:
                        board["invalid_samples"] = board.get("invalid_samples", 0) + 1
    for board in boards.values():
        for key in ("retransmit", "invalid"):
            if board.get("bytes_write") and "bytes_" + key in board:
                board[key] = 100 * board["bytes_" + key] / board["bytes_write"]
    return dict(boards=boards, host=host, seconds=round(end - start))


def host_stats(proc, info, free):
    host = dict(cpu_count=(info.get("cpu_info") or {}).get("cpu_count"),
                temperature=proc.get("cpu_temp"), free=free,
                memory=(proc.get("system_memory") or {}).get("available"),
                throttled=(proc.get("throttled_state") or {}).get("bits"))
    for name, net in (info.get("network") or {}).items():
        if net.get("is_wifi") or net.get("ssid") or name.startswith("wl"):
            host["wifi"] = name
            host["signal"] = net.get("signal_dbm")
    return {k: v for k, v in host.items() if v is not None}


def findings(stats):
    for key, count in stats.get("bus_errors", {}).items():
        if count >= 2:
            yield dict(id=key, level="warn", count=count)
    for name, board in stats.get("boards", {}).items():
        # A single retry on an idle serial link can look like a high rate.
        if board.get("retransmit", 0) >= 1 and board["bytes_retransmit"] >= 256:
            yield dict(id="retransmit", level="warn", mcu=name, rate=round(board["retransmit"], 2))
        # CANBUS_Troubleshooting: even small repeated increases matter on CAN.
        if board.get("invalid_samples", 0) >= 2 or board.get("bytes_invalid", 0) >= 256:
            yield dict(id="invalid", level="warn", mcu=name, count=board["bytes_invalid"])
        for key in ("awake", "load"):
            # Leave a fifth of the interval for bursts.
            if board.get(key, 0) >= 80:
                yield dict(id=key, level="warn", mcu=name, rate=round(board[key]))
    host = stats.get("host", {})
    count = host.get("cpu_count")
    # Allow short load spikes and isolated buffer underruns.
    if count and host.get("sysload", 0) > count * 1.25:
        yield dict(id="sysload", level="warn", load=host["sysload"], cores=count)
    if host.get("print_stall", 0) >= 3:
        yield dict(id="stalls", level="warn", count=host["print_stall"])
    bits = host.get("throttled", 0)
    for mask, key in ((1, "voltage"), (14, "throttle")):
        if bits & mask:
            yield dict(id=key, level="bad")
        elif bits & (mask << 16):
            yield dict(id=key + "_past", level="warn")
    if host.get("temperature", 0) >= 80:
        yield dict(id="hot", level="warn", temp=round(host["temperature"], 1))
    # Headroom for another log rotation, and for host processes without swap.
    if host.get("free", 1 << 30) < 512 << 20:
        yield dict(id="disk", level="warn", mib=host["free"] >> 20)
    if host.get("memory", 65536) < 65536:
        yield dict(id="memory", level="warn", mib=host["memory"] // 1024)
    elif host.get("memavail", 65536) < 65536:
        yield dict(id="memory_past", level="warn", mib=int(host["memavail"] / 1024))
    if host.get("signal", 0) < -75:
        yield dict(id="wifi", level="warn", signal=host["signal"])


def lint(configs, files):
    options = defaultdict(list)
    section = current = None

    def option(path, number, name, line):
        nonlocal section, current
        if number == 1 or name:
            section, current = name, None
        if not section or section.startswith("include ") or line.startswith("#*#"):
            return
        text = re.split(r"\s+;|#", line, maxsplit=1)[0].strip()
        if not text or text.startswith((";", "[")):
            return
        indent = len(line) - len(line.lstrip())
        if current and indent > current[2]:
            current[3].append(text)
        else:
            match = re.match(r"([^:=]+?)\s*[:=]\s*(.*)", text)
            if match:
                current = (path, number, indent, [match[2]])
                options[section, match[1].lower()].append(current)

    active = configs.active("printer.cfg", option, files)
    issues = []
    if not files:
        return issues, active
    for (name, key), entries in options.items():
        winner, line, _, value = entries[-1]
        for path, number, _, old in entries[:-1]:
            if path.resolve() != winner.resolve() and old != value:
                issues.append(dict(id="override", level="warn", section=name, option=key,
                                   winner="%s:%d" % (os.path.relpath(winner, configs.dir), line),
                                   loser="%s:%d" % (os.path.relpath(path, configs.dir), number)))
    for name in ("virtual_sdcard", "display_status", "pause_resume", "exclude_object"):
        if name == "display_status" and any(s.split(" ")[0] == "display" for s in active):
            continue  # display loads display_status itself
        if name not in active:
            issues.append(dict(id=name, level="hint" if name == "exclude_object" else "warn"))
    used = {p.resolve() for p in files}
    for path in sorted(configs.dir.glob("*.cfg")):
        if (path.is_file() and path.resolve() not in used
                and not re.fullmatch(r"printer-\d{8}_\d{6}\.cfg", path.name)):
            issues.append(dict(id="unused", level="hint", file=path.name))
    return issues, active


# Logs contain INI, JSON, Python reprs, URLs and commented-out old settings.
# Drop everything after a sensitive key, including quoted values with spaces.
SECRET = re.compile(
    r"""(?ix)(?:password|passwd|passphrase|token|api[-_ ]?key|secret|client[-_ ]?id|
        psk|ssid|wi-?fi(?:[-_ ]?name)?|webhook|authorization|username|chat[-_ ]?id|
        private[-_ ]?key|access[-_ ]?key|cookie|credential)[\w.-]*["']?\s*[:=]|
        \b(?:e?ssid|wi-?fi(?:\s+name)?)\s+""")
WEBHOOK = re.compile(
    r"(?i)(?:(?:tgram|telegram|discord|discordapp|discordwebhook)://"
    r"|(?:api\.telegram\.org/bot|discord(?:app)?\.com/api/(?:v\d+/)?webhooks/)"
    r"|\b\d{6,}:[\w-]{25,})\S*")
# Notifier addresses carry their key in the path; so do Slack's.
SERVICE = re.compile(r"(?i)\b(?!(?:https?|wss?|file|git|ssh|socket|ipc|usb)\b)[a-z][a-z0-9+.-]*://\S+|\bhooks\.slack\.com/\S+")
PARAMETER = re.compile(r"(?i)([?&][\w.-]*(?:key|token|sig|auth|pass|secret|session|code)[\w.-]*=)[^&\s\"']+")
CREDENTIALS = re.compile(r"""//[^/\s"<>]+@|[^/\s"':=@]+:[^/\s"']+@""")
EMAIL = re.compile(r"""[^\s<>()\[\],;:'"/=@]+@[^\s<>()\[\],;:'"/=@]+""")
HOME = re.compile(r"""/home/[^/"']+(?=/)|/home/[^/\s"']+""")
IP = re.compile(r"(?<![\da-fA-F])(?:[\da-fA-F]{0,4}:){2,}[\da-fA-F:.]*"
                r"|(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)")


def mask_address(match):
    value = match[0]
    # Moonraker timestamps also contain two colons.
    if value.count(":") == 2 and "::" not in value:
        return value
    return "[redacted]"


def redact(text):
    lines = []
    hidden = None
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip(" \t#"))
        if hidden is not None and (indent > hidden or not line.strip(" \t#")):
            continue
        hidden = None
        if len(line) > 1000 and "@" in line:        # these patterns are slow on long lines
            line = line[:1000].rpartition(" ")[0] + " [cut]"
        if "@" in line:
            line = CREDENTIALS.sub("[redacted]@", line)
            line = EMAIL.sub("[redacted]", line)
        key = SECRET.search(line)
        if key:
            hidden = indent
            line = line[:key.end()] + " [redacted]"
        line = SERVICE.sub("[redacted]", WEBHOOK.sub("[redacted]", line))
        line = PARAMETER.sub(r"\1[redacted]", line)
        line = HOME.sub("/home/[redacted]", line)
        lines.append(IP.sub(mask_address, line))
    return "\n".join(lines)


def versions(kp, active, moon, updates):
    folders = {"klipper": kp.host.klipper, "moonraker": kp.host.moonraker}
    for name, entry in kp.catalog.items.items():
        if kp.host.detect(entry, active, moon):
            install = entry.get("install") or {}
            shared = kp.host.shared.get(name, {})
            folders[name] = shared.get("checkout") or install.get("clone_dir")
    for name, folder in folders.items():
        version = (updates.get(name) or {}).get("version")
        if version in (None, "", "?") and folder and (expand(folder) / ".git").exists():
            version = git_info(expand(folder))
        yield "%s: %s" % (name, version or "?")


def report(kp, issues, active, files, updates):
    moon = kp.configs.active("moonraker.conf", files=files)
    words = json.loads((ROOT / "ui/public/klippantry-i18n/en.json").read_text(encoding="utf-8"))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        def add(name, text):
            archive.writestr(redact(name), redact(text))

        for name in ("klippy.log", "moonraker.log"):
            try:
                with (kp.printer_data / "logs" / name).open("rb") as file:
                    add(name, tail(file, os.fstat(file.fileno()).st_size))
            except OSError:
                continue
        for index, (path, text) in enumerate(files.items()):
            name = os.path.relpath(path, kp.configs.dir)
            if ".." in Path(name).parts:
                name = "external/%d/%s" % (index, path.name)
            add("config/" + name, text)
        lines = [words["health." + item["id"]].format(**item) for item in issues]
        add("findings.txt", "\n".join(lines) or words["health.clear"])
        add("versions.txt", "\n".join(versions(kp, active, moon, updates)))
    return output.getvalue()


def inspect(kp, proc, info, updates):
    files = {}
    issues, active = lint(kp.configs, files)
    stops, log = read_log(kp.printer_data / "logs/klippy.log")
    try:
        free = shutil.disk_usage(kp.printer_data).free
    except OSError:
        free = None
    host = host_stats(proc, info.get("system_info") or {}, free)
    stats = {**log, "host": {**log.get("host", {}), **host}}
    issues.extend(findings(stats))
    issues.sort(key=lambda item: ("bad", "warn", "hint").index(item["level"]))
    if updates is not None:
        return report(kp, issues, active, files, updates)
    return dict(findings=issues, stops=stops, stats=stats, checked=time.time())


async def check(kp, download=False):
    async def ask(method):
        try:
            return await kp.moonraker.call(method, timeout=5) or {}
        except MoonrakerError:
            return {}

    requests = [ask("machine.proc_stats"), ask("machine.system_info")]
    if download:
        requests.append(ask("machine.update.status"))
    proc, info, *status = await asyncio.gather(*requests)
    updates = (status[0].get("version_info") or {}) if download else None
    return await asyncio.to_thread(inspect, kp, proc, info, updates)
