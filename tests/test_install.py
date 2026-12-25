import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from klippantry import weblink

MAINSAIL = """# server { listen 80; }
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    # location /none {
    location / { try_files $uri $uri/ /index.html; }
    location /websocket { proxy_pass http://apiserver/websocket; }
}
"""


class ShortAddress(unittest.TestCase):
    def test_only_printer_sites_on_port_80(self):
        text = weblink.linked(MAINSAIL, "http", 7177)
        self.assertEqual(text.count(weblink.MARK), 1)
        self.assertIn("server {\n    location ~ ^/klippantry/?$ {", text)
        self.assertEqual(weblink.linked(text, "http", 7177), text)
        self.assertIn("https://$host:8181/", weblink.linked(text, "https", 8181))
        self.assertEqual(weblink.without(text), MAINSAIL)
        for other in (MAINSAIL.replace(":80 ", ":8080 ").replace(" 80 ", " 81 "),
                      MAINSAIL.replace("/websocket {", "/blog {")):
            self.assertEqual(weblink.linked(other, "http", 7177), other)
        both = MAINSAIL.replace(" default_server", "") + MAINSAIL.replace("80", "81")
        self.assertEqual(weblink.linked(both, "http", 7177).count(weblink.MARK), 1)


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name).resolve()
        source = Path(__file__).resolve().parents[1]
        for folder in ("klippantry", "nginx"):
            shutil.copytree(source / folder, home / folder)
        for script in ("install.sh", "uninstall.sh"):
            text = (source / script).read_text()
            for prefix in ("/etc/nginx", "/etc/systemd", "/var/lib"):
                text = text.replace(prefix, str(home) + prefix)
            (home / script).write_text(text)
        self.site = home / "etc/nginx/sites-enabled/klippantry"
        self.unit = home / "etc/systemd/system/klippantry.service"
        self.data = home / ".local/share/klippantry"
        for folder in (self.site.parent, self.unit.parent, home / "web",
                       home / "bin", home / ".venv/bin", self.data):
            folder.mkdir(parents=True)
        (home / "web/index.html").write_text("Mainsail")
        (self.data / "auth.json").write_text('{"setup_code":"keep-me"}')
        (home / "bin/python3").symlink_to(sys.executable)
        self.fake(".venv/bin/pip", "exit 0")
        self.fake("bin/id", 'echo 1000')
        self.fake("bin/ip", 'echo "1.1.1.1 via 10.0.0.1 dev wlan0 src 10.0.0.${LAST:-7} uid 1000"')
        self.fake("bin/ss", 'case "$*" in *:7178) exit 0 ;; esac; echo "$LISTENER"')
        self.fake("bin/nginx", 'echo "nginx $*" >> "$HOME/log"; exit "${FAIL:-0}"')
        self.fake("bin/sudo", """
if [ "$1" = -u ]; then exit 1; fi
exec "$@"
""")
        self.fake("bin/systemctl", """
echo "systemctl $*" >> "$HOME/log"
case "$1" in
  list-unit-files) echo "klipper-v.service enabled"
                   echo "moonraker_v.service enabled"
                   echo "klipper-2.service enabled"
                   echo "moonraker-2.service enabled" ;;
  cat) case "$2" in
    *-2.service) folder=second_data ;;
    *) folder=voron_data ;;
    esac
    echo "EnvironmentFile=$HOME/$folder/systemd/env"
    echo "ExecStart=/bin/python $HOME/custom/klippy/klippy.py" ;;
esac
""")
        self.add_printer("voron", 7125)

    def fake(self, name, content):
        path = self.home / name
        path.write_text("#!/bin/sh\n" + content + "\n")
        path.chmod(0o755)

    def add_printer(self, name, port):
        folder = self.home / (name + "_data")
        (folder / "config").mkdir(parents=True)
        (folder / "config/moonraker.conf").write_text(
            "[server]\nport = %s # port\n[other]\nport: 8000\n" % port)
        (folder / "moonraker.asvc").write_text("custom\nklipper-v\n")

    def script(self, *args, fail=False, **env):
        env.update(HOME=str(self.home), PATH=str(self.home / "bin") + ":/usr/bin:/bin")
        result = subprocess.run(["bash", *args], cwd=self.home, env=env,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode == 0, not fail, result.stdout + result.stderr)
        return result.stdout

    def test_install_again_and_uninstall(self):
        mainsail = self.home / "etc/nginx/mainsail"
        mainsail.write_text(MAINSAIL)
        (self.site.parent / "mainsail").symlink_to(mainsail)
        other = self.site.parent / "blog"
        other.write_text("unchanged")
        self.assertIn("keep-me", self.script("install.sh", "--yes", "--port", "8181", "--no-terminal"))
        self.assertIn("listen 8181;", self.site.read_text())
        self.assertIn("/var/lib/klippantry/web", self.site.read_text())
        self.assertIn("--host 127.0.0.1 --port 7178", self.unit.read_text())
        path = self.data / "printers.json"
        first = json.loads(path.read_text())[0]
        self.assertEqual(first["klipper_service"], "klipper-v")
        self.assertEqual(first["moonraker_service"], "moonraker_v")
        self.assertEqual(first["klipper"], str(self.home / "custom"))
        self.add_printer("second", 7126)
        self.script("install.sh", "--yes",
                    LISTENER='LISTEN nginx ("nginx",pid=123,fd=8)', LAST="9")
        self.assertIn("listen 8181;", self.site.read_text())
        self.assertIn("--no-terminal", self.unit.read_text())
        printers = json.loads(path.read_text())
        self.assertEqual(printers[0], first)
        self.assertEqual(printers[1]["moonraker"], "http://127.0.0.1:7126")
        self.assertIn("location /printers/second/", self.site.read_text())
        menu = self.home / "voron_data/config/.theme/navi.json"
        entry, = json.loads(menu.read_text())
        self.assertEqual(entry["href"], "http://10.0.0.9:8181")
        self.assertIn("return 302 http://$host:8181/;", mainsail.read_text())
        self.script("uninstall.sh")
        self.assertEqual(mainsail.read_text(), MAINSAIL)
        self.assertTrue((self.site.parent / "mainsail").is_symlink())
        self.assertFalse(self.site.exists())
        self.assertFalse(self.unit.exists())
        self.assertFalse(menu.exists())
        self.assertTrue(path.exists())
        self.assertEqual(other.read_text(), "unchanged")
        self.assertEqual((self.home / "voron_data/moonraker.asvc").read_text(),
                         "custom\nklipper-v\n")

    def test_conflict_and_rejected_site(self):
        self.script("install.sh", "--no", LISTENER="LISTEN other", fail=True)
        self.assertFalse(self.site.exists())
        self.script("install.sh", "--no", FAIL="1", fail=True)
        self.assertFalse(self.site.exists())
        previous = "# Managed by Klippantry\nold config\n"
        self.site.write_text(previous)
        self.script("install.sh", "--no", FAIL="1", fail=True)
        self.assertEqual(self.site.read_text(), previous)
        log = (self.home / "log").read_text()
        self.assertIn("nginx -t", log)
        self.assertNotIn("enable nginx", log)
        self.assertNotIn("restart nginx", log)
