import json
import os
import re
import secrets
import tempfile
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}\Z")
ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}\Z")
SECRET = re.compile(r"[0-9a-f]{64}\Z")


def private_directory(path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise ValueError("State directory must be owned by the current user.")
    path.chmod(0o700)
    return path


def save_json(path, value):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_offer(value):
    if not isinstance(value, dict) or set(value) != {
        "v", "name", "diode_address", "invitation_secret"
    }:
        raise ValueError("Invalid invitation fields.")
    if type(value["v"]) is not int or value["v"] != 1:
        raise ValueError("Unsupported invitation version.")
    for key, pattern in (("name", NAME), ("diode_address", ADDRESS),
                         ("invitation_secret", SECRET)):
        if not isinstance(value[key], str) or not pattern.fullmatch(value[key]):
            raise ValueError(f"Invalid invitation {key}.")
    return value


class Settings:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.root = self.path.parent
        self.reload()

    def reload(self):
        info = self.path.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Configuration must belong to this user and have mode 600.")
        value = json.loads(self.path.read_text())
        if value.get("version") != 1:
            raise ValueError("Unsupported configuration version.")
        self.local = validate_offer(value["local"])
        self.peer = validate_offer(value["peer"]) if value.get("peer") else None
        if self.peer and (self.peer["name"] == self.local["name"] or
                          self.peer["diode_address"].lower() == self.local["diode_address"].lower()):
            raise ValueError("Local and peer identities must differ.")
        self.diode = str(Path(value["diode"]).resolve())
        self.listen_port = value.get("listen_port", 18770)
        self.bind_port = value.get("bind_port", 18771)
        for port in (self.listen_port, self.bind_port):
            if type(port) is not int or not 1024 <= port <= 65535:
                raise ValueError("Use an unprivileged TCP port between 1024 and 65535.")
        if self.listen_port == self.bind_port:
            raise ValueError("Listener and forwarding ports must differ.")
        self.value = value

    @property
    def dialer(self):
        return bool(self.peer and self.local["diode_address"].lower() <
                    self.peer["diode_address"].lower())

    @property
    def peer_key(self):
        return self.peer["diode_address"].lower() if self.peer else None

    def pair(self, invitation):
        peer = validate_offer(json.loads(Path(invitation).read_text()))
        if self.peer:
            if peer != self.peer:
                raise ValueError("Already paired. Explicitly unpair before changing the peer.")
            return
        if peer["name"] == self.local["name"] or peer["diode_address"].lower() == self.local["diode_address"].lower():
            raise ValueError("Cannot pair with this installation's own identity.")
        self.value["peer"] = peer
        save_json(self.path, self.value)
        self.reload()


def make_local(name, address):
    return validate_offer({"v": 1, "name": name, "diode_address": address,
                           "invitation_secret": secrets.token_hex(32)})
