"""Make http://printer/klippantry lead to Klippantry's own port.

Mainsail or Fluidd owns port 80, so their nginx site gets one line of ours. It only
redirects: the interface expects to be at the root of its address.
"""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

MARK = "# Added by Klippantry"
OURS = re.compile(r"^[^\n]*%s[^\n]*\n" % re.escape(MARK), re.M)
TOKEN = re.compile(r"""#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\$\{\w+\}|[{};]|[^\s{};"'$]+|\$""")
LISTEN_80 = re.compile(r"listen (?:\S+:)?80(?: |$)")


def servers(text):
    """Where the body of each server block starts, and the directives in it."""
    depth, words, opened, found = 0, [], None, []
    for match in TOKEN.finditer(text):
        token = match.group()
        if token.startswith("#"):
            continue
        if token not in "{};":
            words.append(token)
            continue
        if opened is not None and words:
            found[-1][1].append(" ".join(words))
        if token == "{":
            if words == ["server"] and opened is None:
                opened = depth
                found.append((match.end(), []))
            depth += 1
        elif token == "}":
            depth -= 1
            if depth == opened:
                opened = None
        words = []
    return found


def without(text):
    return OURS.sub("", text)


def linked(text, scheme, port):
    """The site with our line in every server on port 80 that serves a printer."""
    text = without(text)
    line = "\n    location ~ ^/klippantry/?$ { return 302 %s://$host:%d/; } %s" % (scheme, port, MARK)
    for start, body in reversed(servers(text)):
        if any(LISTEN_80.match(item) for item in body) and "location /websocket" in body:
            rest = text[start:]
            text = text[:start] + line + (rest if rest.startswith("\n") else "\n" + rest)
    return text


def write(path, text):
    # tee keeps the owner, the mode and a link to the file as they are.
    with tempfile.TemporaryFile() as file:
        file.write(text.encode())
        file.seek(0)
        subprocess.run(["sudo", "tee", str(path)], stdin=file, stdout=subprocess.DEVNULL, check=True)


def change(folder, edit):
    """Edit the sites; put them back if nginx refuses. Returns the sites that have our line."""
    before, after = {}, {}
    for path in sorted({item.resolve() for item in Path(folder).iterdir()}):
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if text.startswith("# Managed by Klippantry"):
            continue
        before[path], after[path] = text, edit(text)
    changed = [path for path in before if before[path] != after[path]]
    if changed:
        try:
            for path in changed:
                write(path, after[path])
            subprocess.run(["sudo", "nginx", "-t"], check=True, capture_output=True)
            subprocess.run(["sudo", "systemctl", "reload", "nginx"], check=True)
        except (OSError, subprocess.CalledProcessError):
            for path in changed:
                write(path, before[path])
            subprocess.run(["sudo", "systemctl", "reload", "nginx"])
            raise SystemExit("nginx refused the /klippantry address. Its sites are as before.")
    return [path for path in after if MARK in after[path]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sites", type=Path)
    parser.add_argument("--scheme", choices=("http", "https"), default="http")
    parser.add_argument("--port", type=int)
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    if args.remove:
        change(args.sites, without)
    elif not change(args.sites, lambda text: linked(text, args.scheme, args.port)):
        raise SystemExit("No Mainsail or Fluidd on port 80, so there is no /klippantry address.")


if __name__ == "__main__":
    main()
