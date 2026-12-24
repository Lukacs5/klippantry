"""Password login.

The page offers a shell, so nothing works before a password is set, and setting
the first password needs the one-time code from the installer (or the log).
"""
import hashlib
import hmac
import secrets
import time

from .util import UserError, read_json, write_json

MIN_LENGTH = 8
MAX_FAILS = 5
LOCK_SECONDS = 60


# Some Python builds come without scrypt.
METHOD = "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2"


def _hash(password, salt, method):
    raw = bytes.fromhex(salt)
    if method == "scrypt":
        return hashlib.scrypt(password.encode(), salt=raw,
                              n=2 ** 14, r=8, p=1).hex()
    return hashlib.pbkdf2_hmac("sha256", password.encode(), raw,
                               400_000).hex()


class Auth:
    def __init__(self, path):
        self.path = path
        self.data = read_json(path, {})
        self.fails = {}
        if "cookie_secret" not in self.data:
            self.data["cookie_secret"] = secrets.token_hex(32)
            self.data["setup_code"] = "-".join(
                secrets.token_hex(2) for _ in range(3))
            self._save()

    @property
    def cookie(self):
        """Browsers share cookies between ports, and one address may lead to
        several Klippantrys, so each has its own name."""
        secret = self.data["cookie_secret"].encode()
        return "klippantry-" + hashlib.sha256(b"name" + secret).hexdigest()[:8]

    def _save(self):
        write_json(self.path, self.data, 0o600)

    @property
    def is_set_up(self):
        return "hash" in self.data

    @property
    def generation(self):
        """Changes with the password, which ends all older sessions."""
        return self.data.get("generation", "")

    def new_session(self):
        return "%s.%s" % (self.generation, secrets.token_hex(8))

    def valid(self, session):
        return (self.is_set_up and session.split(".")[0] == self.generation
                and session not in self.data.get("ended", {}))

    def end(self, session, keep_days):
        """A copied cookie must not outlive a logout."""
        ended = {s: t for s, t in self.data.get("ended", {}).items()
                 if t > time.time() - keep_days * 86400}
        self.data["ended"] = {**ended, session: time.time()}
        self._save()

    def _guard(self, ip):
        count, since = self.fails.get(ip, (0, 0))
        if count >= MAX_FAILS:
            left = int(since + LOCK_SECONDS - time.time())
            if left > 0:
                raise UserError("too_many_attempts", 429, seconds=left)
            self.fails.pop(ip, None)

    def _failed(self, ip, code):
        count, _ = self.fails.get(ip, (0, 0))
        if len(self.fails) > 1000:
            self.fails.clear()
        self.fails[ip] = (count + 1, time.time())
        raise UserError(code, 403)

    def _set(self, password):
        if len(password) < MIN_LENGTH:
            raise UserError("password_too_short", length=MIN_LENGTH)
        salt = secrets.token_hex(16)
        self.data.update(salt=salt, method=METHOD,
                         hash=_hash(password, salt, METHOD),
                         generation=secrets.token_hex(8), ended={})
        self.data.pop("setup_code", None)
        self._save()

    def setup(self, ip, code, password):
        if self.is_set_up:
            raise UserError("already_set_up", 409)
        self._guard(ip)
        wanted = self.data.get("setup_code", "")
        if not wanted or not hmac.compare_digest(
                code.strip().lower().encode(), wanted.encode()):
            self._failed(ip, "wrong_code")
        self._set(password)

    def login(self, ip, password):
        self._guard(ip)
        if not self.is_set_up or not self._matches(password):
            self._failed(ip, "wrong_password")
        self.fails.pop(ip, None)

    def _matches(self, password):
        return hmac.compare_digest(_hash(password, self.data["salt"],
                                         self.data["method"]),
                                   self.data["hash"])

    def change(self, ip, old, new):
        self.login(ip, old)
        self._set(new)
