"""Small helpers shared by all modules."""
import json
import os
import tempfile
from pathlib import Path


class UserError(Exception):
    """An error whose text may be shown to the user as it is.

    `code` is a stable key the web page translates; `info` fills its blanks.
    """

    def __init__(self, code, status=400, **info):
        super().__init__(code)
        self.code = code
        self.status = status
        self.info = info


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_text(path, text, mode=None, errors="strict"):
    """Replace a file in one step, so a power cut never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A symlinked config file must stay a symlink: write to its target.
    path = Path(os.path.realpath(path))
    if mode is None:
        mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".klippantry-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors=errors) as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(path, data, mode=None):
    write_text(path, json.dumps(data, indent=1, ensure_ascii=False), mode)


def expand(path):
    return Path(os.path.expanduser(str(path)))
