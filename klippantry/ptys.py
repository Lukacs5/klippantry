"""Programs in a pseudo terminal, streamed to the browser."""
import asyncio
import fcntl
import os
import pty
import re
import signal
import struct
import termios
from pathlib import Path

BUFFER = 400_000
ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\].*?(?:\x07|\x1b\\)|[@-_])")


def question(output, reading):
    line = ANSI.sub(b"", output[-4096:]).replace(b"\r", b"\n").split(b"\n")[-1]
    text = "".join(c for c in line.decode(errors="replace") if c.isprintable()).strip()
    if not text or text.startswith("=="):
        return None
    blocked = reading()
    if blocked or blocked is None and re.search(r"[?:\])>]$|y\s*/\s*n", text, re.I):
        return text[-200:]


def reading_tty(proc):
    """Linux may hide both files, in particular for sudo."""
    try:
        where = (proc / "wchan").read_text().strip()
    except OSError:
        where = ""
    if "tty_read" in where:
        return True
    try:
        call = (proc / "syscall").read_text().split()
        # read(2) on ARM/x86, AArch64/RISC-V and x86-64.
        machine = os.uname().machine
        read = "0" if machine == "x86_64" else "63" if machine in ("aarch64", "riscv64") else "3"
        if call[0] != read:
            return False
        fd = proc / "fd" / str(int(call[1], 0))
        target = os.readlink(fd)
        return target == "/dev/tty" or target.startswith("/dev/pts/")
    except (OSError, IndexError, ValueError):
        if where not in ("", "0", "wait_woken"):
            return False


def foreground_read(fd):
    try:
        group = os.tcgetpgrp(fd)
        leader = reading_tty(Path("/proc") / str(group))
        if leader:
            return True
        # The foreground shell may be waiting for a child in the same group.
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit() or int(proc.name) == group:
                continue
            try:
                if os.getpgid(int(proc.name)) != group:
                    continue
            except OSError:
                continue
            reading = reading_tty(proc)
            if reading:
                return True
            if reading is None:
                leader = None
        return leader
    except OSError:
        return None


class Stream:
    """Output with a memory, so a page that opens later sees it all."""

    def __init__(self):
        self.buffer = bytearray()
        self.watchers = set()       # callables: fn(bytes)

    def feed(self, data):
        self.buffer += data
        if len(self.buffer) > BUFFER:
            del self.buffer[:len(self.buffer) - BUFFER]
        for fn in list(self.watchers):
            fn(data)


class Pty:
    def __init__(self, argv, stream, cwd=None, env=None, size=(24, 100)):
        self.stream = stream
        self.exited = asyncio.get_event_loop().create_future()
        self.pid, self.fd = pty.fork()
        if self.pid == 0:           # child
            try:
                signal.signal(signal.SIGHUP, signal.SIG_DFL)
                if cwd:
                    os.chdir(cwd)
                os.execvpe(argv[0], argv, env or os.environ)
            except OSError as exc:
                os.write(2, ("%s: %s\r\n" % (argv[0], exc)).encode())
            os._exit(127)
        self.resize(*size)
        os.set_blocking(self.fd, False)
        asyncio.get_event_loop().add_reader(self.fd, self._readable)
        asyncio.ensure_future(self._reap())

    def _readable(self):
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError:             # EIO: the program closed the terminal
            data = b""
        if data:
            self.stream.feed(data)
        else:
            asyncio.get_event_loop().remove_reader(self.fd)

    async def _reap(self):
        # The program's end counts, not the end of its output: an installer
        # may leave a background process that keeps the terminal open.
        while True:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.1)    # let the last lines arrive
        asyncio.get_event_loop().remove_reader(self.fd)
        fd, self.fd = self.fd, None
        os.close(fd)
        if not self.exited.done():
            self.exited.set_result(
                os.WEXITSTATUS(status) if os.WIFEXITED(status)
                else 128 + os.WTERMSIG(status))

    def write(self, data, private=False):
        if self.fd is not None:
            try:
                # Keep the terminal driver from copying job input to the log.
                if private:
                    flags = termios.tcgetattr(self.fd)
                    if flags[3] & termios.ECHO:
                        flags[3] &= ~termios.ECHO
                        termios.tcsetattr(self.fd, termios.TCSANOW, flags)
                os.write(self.fd, data)
            except (OSError, termios.error):
                pass

    def resize(self, rows, cols):
        if self.fd is not None:
            rows, cols = max(2, min(rows, 500)), max(10, min(cols, 500))
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))

    def kill(self, sig=signal.SIGHUP):
        if not self.exited.done():
            self._signal(sig)
            asyncio.get_event_loop().call_later(
                5, lambda: self.exited.done() or self._signal(signal.SIGKILL))

    def _signal(self, sig):
        try:
            os.killpg(self.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
