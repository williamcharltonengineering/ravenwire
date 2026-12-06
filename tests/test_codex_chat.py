import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ravenwire.codex_chat import run_chat


class CodexChatTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="yap-", dir="/tmp")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.endpoint = self.root / "codex.sock"
        self.codex = self.root / "codex"
        self.log = self.root / "server.log"

    def test_launcher_waits_for_child_opens_chat_and_stops_child(self):
        fake_readiness = os.environ.get("RAVENWIRE_TEST_NO_TCP") == "1"
        self.codex.write_text(f'''#!{sys.executable}
import json
import os
import socket
import sys
import time
from pathlib import Path

if sys.argv[1] == "app-server":
    endpoint = sys.argv[-1].removeprefix("unix://")
    Path("server.pid").write_text(str(os.getpid()))
    if not {fake_readiness!r}:
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(endpoint)
        listener.listen()
    Path("server.ready").touch()
    print("App Server ready", flush=True)
    while True:
        time.sleep(1)
assert Path("server.ready").exists()
os.kill(int(Path("server.pid").read_text()), 0)
Path("chat.args").write_text(json.dumps(sys.argv[1:]))
raise SystemExit(23)
''')
        self.codex.chmod(0o700)
        thread = "12b60dad-45f5-4a2f-9e25-fa3ea975199a"
        if fake_readiness:
            with patch("ravenwire.codex_chat.socket_identity", return_value=(1, 1)), patch(
                "ravenwire.codex_chat.listener_ready", side_effect=lambda _: (self.root / "server.ready").exists()
            ):
                result = run_chat(self.codex, self.endpoint, self.root, self.log, thread)
        else:
            result = run_chat(self.codex, self.endpoint, self.root, self.log, thread)
        self.assertEqual(result, 23)
        self.assertEqual(json.loads((self.root / "chat.args").read_text()),
                         ["resume", "--remote", f"unix://{self.endpoint}", thread])
        self.assertIn("App Server ready", self.log.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.root / "server.pid").read_text()), 0)
        self.assertFalse(self.endpoint.exists())

    def test_startup_failure_does_not_run_chat(self):
        self.codex.write_text("#!/bin/sh\n[ \"$1\" = app-server ] || touch chat-started\nexit 3\n")
        self.codex.chmod(0o700)
        with self.assertRaisesRegex(RuntimeError, "exited before it was ready"):
            run_chat(self.codex, self.endpoint, self.root, self.log, None)
        self.assertFalse((self.root / "chat-started").exists())

    def test_preserves_file_in_socket_location(self):
        self.endpoint.write_text("keep me")
        with self.assertRaisesRegex(ValueError, "occupied"):
            run_chat(self.codex, self.endpoint, self.root, self.log, None)
        self.assertEqual(self.endpoint.read_text(), "keep me")

    def test_reuses_existing_server_without_taking_ownership(self):
        self.codex.write_text("#!/bin/sh\n[ \"$1\" = --remote ]\n")
        self.codex.chmod(0o700)
        with patch("ravenwire.codex_chat.listener_ready", return_value=True):
            self.assertEqual(run_chat(self.codex, self.endpoint, self.root, self.log, None), 0)
        self.assertFalse(self.log.exists())
