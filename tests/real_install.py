"""install.sh and uninstall.sh for real: nginx, systemd and sudo, nothing pretended but the printer.

    KLIPPANTRY_THROWAWAY=yes python3 tests/real_install.py

Only for a computer that is thrown away afterwards, such as a GitHub machine or a virtual one.
It installs packages, changes nginx and writes to the home folder.
"""
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
DATA = HOME / ".local/share/klippantry"
PRINTER = HOME / "printer_data"
SITE = Path("/etc/nginx/sites-available/mainsail")
MAINSAIL = """server {
    listen 80 default_server;
    listen [::]:80 default_server;
    root /var/www/html;
    location / { try_files $uri $uri/ =404; }
    location /websocket { return 503; }
}
"""
CONF = "[server]\nhost: 127.0.0.1\nport: 7125\n"
PASSWORD = "throwaway-1234"


def step(text):
    print("\n--- " + text, flush=True)


def run(*command, check=True):
    result = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if check and result.returncode:
        print(result.stdout)
        raise AssertionError("%s ended with %d" % (" ".join(command), result.returncode))
    return result.stdout


def files():
    """What must be the same again in the end."""
    return {str(p): p.read_text() for folder in (PRINTER, Path("/etc/nginx/sites-available"), Path("/etc/nginx/sites-enabled"))
            for p in sorted(folder.rglob("*")) if p.is_file()}


def closed(port, host="127.0.0.1"):
    with socket.socket() as sock:
        sock.settimeout(3)
        return sock.connect_ex((host, port)) != 0


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(address, body=None, cookie=None, cert=None):
    context = ssl.create_default_context(cafile=cert) if cert else None
    opener = urllib.request.build_opener(Stay, urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    request = urllib.request.Request(address, headers={"X-Klippantry": "1", **({"Cookie": cookie} if cookie else {})},
                                     data=None if body is None else json.dumps(body).encode())
    for _ in range(20):
        try:
            with opener.open(request, timeout=10) as reply:
                return reply.status, reply.read().decode(), reply.headers
        except urllib.error.HTTPError as reply:
            if reply.code != 502:           # nginx is there before the service is
                return reply.code, reply.read().decode(), reply.headers
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError):
            pass
        time.sleep(.5)
    raise AssertionError("No answer from " + address)


def works(base, cert=None):
    status, page, _ = get(base + "/", cert=cert)
    assert status == 200 and "<title>Klippantry</title>" in page, (status, page[:300])
    assert get(base + "/store", cert=cert)[1] == page, "a page of the interface has to open by its address"
    script = re.search(r'src="\.?(/assets/[^"]+\.js)"', page)[1]
    assert get(base + script, cert=cert)[0] == 200, script
    assert "instancesDB" in json.loads(get(base + "/config.json", cert=cert)[1])
    assert get(base + "/klippantry/api/printers", cert=cert)[0] == 401, "nothing without the password"


def main():
    if os.environ.get("KLIPPANTRY_THROWAWAY") != "yes":
        sys.exit(__doc__)
    if DATA.exists() or PRINTER.exists():
        sys.exit("There is a printer or a Klippantry on this computer already. Nothing was done.")

    step("Given a computer with nginx, Mainsail's site on port 80 and one printer")
    run("sudo", "apt-get", "update", "-q")
    run("sudo", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-yq", "nginx", "python3-venv", "openssl")
    (PRINTER / "config").mkdir(parents=True)
    (PRINTER / "config/moonraker.conf").write_text(CONF)
    (PRINTER / "config/printer.cfg").write_text("[printer]\n")
    (PRINTER / "moonraker.asvc").write_text("klipper\nmoonraker\n")
    run("sudo", "rm", "-f", "/etc/nginx/sites-enabled/default")
    subprocess.run(["sudo", "tee", str(SITE)], input=MAINSAIL, text=True, stdout=subprocess.DEVNULL, check=True)
    run("sudo", "ln", "-s", str(SITE), "/etc/nginx/sites-enabled/mainsail")
    run("sudo", "systemctl", "restart", "nginx")
    before = files()

    step("When I run install.sh (I1)")
    said = run("./install.sh", "--yes")
    print(said)
    step("Then the pages answer through nginx")
    works("http://127.0.0.1:7177")
    step("And the service runs, starts with the computer and listens only inside it")
    assert run("systemctl", "is-active", "klippantry").strip() == "active"
    assert run("systemctl", "is-enabled", "klippantry").strip() == "enabled"
    assert re.findall(r"(\S+):7178 ", run("ss", "-Hltn")) == ["127.0.0.1"]
    step("And /klippantry on Mainsail's address leads there (I4)")
    status, _, headers = get("http://127.0.0.1/klippantry")
    assert (status, headers["Location"]) == (302, "http://127.0.0.1:7177/"), (status, headers["Location"])
    step("And Mainsail has a menu entry and Moonraker may restart the service")
    entry, = json.loads((PRINTER / "config/.theme/navi.json").read_text())
    assert entry["title"] == "Klippantry" and entry["href"].endswith(":7177"), entry
    assert (PRINTER / "moonraker.asvc").read_text().splitlines()[-1] == "klippantry"
    step("And the setup code it printed sets the first password")
    code = re.search(r"Setup code for the first visit: (\S+)", said)[1]
    status, text, headers = get("http://127.0.0.1:7177/klippantry/api/session", dict(action="setup", code=code, password=PASSWORD))
    assert status == 200, text
    cookie = headers["Set-Cookie"].split(";")[0]
    assert get("http://127.0.0.1:7177/klippantry/api/printers", cookie=cookie)[0] == 200

    step("When I run it again with another port and without the terminal")
    said = run("./install.sh", "--yes", "--port", "8181", "--no-terminal")
    step("Then the pages moved, the password stayed and the terminal is off")
    works("http://127.0.0.1:8181")
    assert closed(7177)
    assert "Setup code" not in said
    state = get("http://127.0.0.1:8181/klippantry/api/p/printer/state", cookie=cookie)
    assert state[0] == 200 and json.loads(state[1])["terminal"] is False, state[:1]
    assert get("http://127.0.0.1/klippantry")[2]["Location"] == "http://127.0.0.1:8181/"

    step("When I run it again with --https (I3)")
    run("./install.sh", "--yes", "--https")
    step("Then the port and the terminal setting stay, and the certificate fits this computer's name")
    name = socket.gethostname()
    works("https://%s:8181" % name, cert=str(DATA / "cert.pem"))
    assert "--no-terminal" in Path("/etc/systemd/system/klippantry.service").read_text()
    assert (DATA / "key.pem").stat().st_mode & 0o077 == 0, "only the owner may read the key"

    step("When I run uninstall.sh (I2)")
    print(run("./uninstall.sh"))
    step("Then nothing listens any more and the service is gone")
    assert closed(8181) and closed(7178)
    assert run("systemctl", "is-active", "klippantry", check=False).strip() == "inactive"
    assert not Path("/var/lib/klippantry").exists()
    step("And the files of nginx, Mainsail and Moonraker are as they were")
    after = files()
    for name in sorted(set(before) | set(after)):
        if not name.endswith(".before-klippantry"):     # the copy it made of moonraker.conf
            assert before.get(name) == after.get(name), "%s:\n%s\nwas:\n%s" % (name, after.get(name), before.get(name))
    assert get("http://127.0.0.1/websocket")[0] == 503, "Mainsail's site still works"
    step("And my settings are kept")
    assert (DATA / "auth.json").is_file() and (DATA / "printers.json").is_file()
    print("\nInstaller: ok")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        for command in (["systemctl", "status", "--no-pager", "klippantry", "nginx"],
                        ["sudo", "journalctl", "--no-pager", "-n", "50", "-u", "klippantry", "-u", "nginx"]):
            print(run(*command, check=False))
        raise
