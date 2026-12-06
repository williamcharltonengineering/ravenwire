import asyncio
import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

from ravenwire.config import Settings, make_local, private_directory, save_json
from ravenwire.install import install
from ravenwire.link import MAX_FRAME, Session
from ravenwire.mcp import MCP
from ravenwire.runtime import Runtime
from ravenwire.store import Store, message_fields

ROOT = Path(__file__).resolve().parent.parent


def port():
    if os.environ.get("RAVENWIRE_TEST_NO_TCP") == "1":
        port.counter += 1
        return 19000 + port.counter
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


port.counter = 0


class MemoryWriter:
    """Exercise the unchanged wire code without requiring a network listener."""
    def __init__(self, destination):
        self.destination = destination
        self.closed = False

    def write(self, raw):
        if self.closed:
            raise ConnectionError("Stream closed")
        self.destination.feed_data(raw)

    async def drain(self):
        await asyncio.sleep(0)

    def close(self):
        if not self.closed:
            self.closed = True
            self.destination.feed_eof()

    async def wait_closed(self):
        await asyncio.sleep(0)


def settings(root, name, address, peer=None, diode="/nonexistent"):
    private_directory(root)
    value = {"version": 1, "local": make_local(name, address), "peer": peer,
             "diode": str(diode), "listen_port": port(), "bind_port": port()}
    save_json(root / "config.json", value)
    return Settings(root / "config.json")


def fake_diode(directory):
    executable = directory / "fake-diode"
    executable.write_text(f'''#!{sys.executable}
import os, pathlib, signal, sys, time
if "version" in sys.argv:
    print("Diode fake-test-build")
    raise SystemExit(0)
database = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("-dbpath="))
path = pathlib.Path(database)
path.parent.mkdir(parents=True, exist_ok=True)
path.touch()
if "time" in sys.argv:
    print("Client address: 0x1111111111111111111111111111111111111111")
    raise SystemExit(0)
(path.parent / "child.pid").write_text(str(os.getpid()))
(path.parent / "argv.json").write_text(__import__('json').dumps(sys.argv))
print("Child log output must not reach MCP stdout.", flush=True)
while True: time.sleep(1)
''')
    executable.chmod(0o700)
    return executable


async def eventually(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("Condition did not become true.")
        await asyncio.sleep(0.02)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "messages.db"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_outbox_survives_restart_and_receipt(self):
        result = self.store.send("tony", "Hello")
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.pending("tony")[0]["id"], result["id"])
        self.assertEqual(self.store.outgoing_status(result["id"])["status"], "queued_locally")
        self.store.delivered("other", result["id"])
        self.assertEqual(len(self.store.pending("tony")), 1)
        self.store.delivered("tony", result["id"])
        self.assertEqual(self.store.pending("tony"), [])
        self.assertEqual(self.store.outgoing_status(result["id"])["status"], "received_by_peer")

    def test_duplicate_is_one_inbox_entry_and_collision_is_rejected(self):
        self.store.send("tony", "body", "design")
        frame = self.store.pending("tony")[0]
        self.assertTrue(self.store.receive("will", frame))
        self.assertFalse(self.store.receive("will", frame))
        self.assertEqual(len(self.store.inbox()), 1)
        frame["body"] = "changed"
        with self.assertRaises(ValueError):
            self.store.receive("will", frame)

    def test_read_is_explicit_and_persistent(self):
        self.store.send("tony", "body")
        frame = self.store.pending("tony")[0]
        self.store.receive("will", frame)
        self.assertEqual(len(self.store.inbox()), 1)
        self.assertEqual(len(self.store.inbox()), 1)
        self.store.mark_read(frame["id"])
        self.assertEqual(self.store.inbox(), [])
        self.assertIsNotNone(self.store.inbox(unread_only=False)[0]["read_at"])

    def test_validation_and_unicode_frame_size(self):
        for value in ("", "\x00", "a" * 16001, 3):
            with self.assertRaises(ValueError):
                message_fields(value)
        with self.assertRaises(ValueError):
            self.store.inbox(limit=True)
        result = self.store.send("tony", "🦅" * 16000)
        self.assertLess(len(json.dumps(self.store.pending("tony")[0]).encode()), MAX_FRAME)
        self.assertTrue(result["id"])

    def test_inbox_filters_replies_by_project_and_request(self):
        request = str(uuid.uuid4())
        other = str(uuid.uuid4())
        for project, reply_to, text in (("healingspider", request, "Need the mounting dimensions"),
                                        ("chessboard", request, "Unrelated project"),
                                        ("healingspider", other, "Old response")):
            self.store.send("peer", text, project, reply_to)
            frame = self.store.pending("peer")[-1]
            self.store.receive("peer", frame)
        rows = self.store.inbox(conversation="healingspider", reply_to=request)
        self.assertEqual([row["body"] for row in rows], ["Need the mounting dimensions"])
        self.assertEqual(len(self.store.inbox()), 3)

    def test_wake_claim_filters_peer_and_recovers_interrupted_submission(self):
        plain = self.store.send("tony", "Plain reply")
        wake = self.store.send("tony", "Status request", wake=True)
        for frame in self.store.pending("tony"):
            self.assertTrue(self.store.receive("will", frame))
            self.assertFalse(self.store.receive("will", frame))
        self.assertIsNone(self.store.claim_wake("replacement"))
        self.assertEqual(self.store.claim_wake("will"), wake["id"])
        self.store.close()
        self.store = Store(self.path)
        self.store.recover_wakes()
        self.assertEqual(self.store.wake_counts(), {"uncertain": 1})
        self.assertIsNone(self.store.claim_wake("will"))
        self.assertEqual({row["id"] for row in self.store.inbox()}, {plain["id"], wake["id"]})


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.a = settings(root / "a", "will", "0x" + "1" * 40)
        self.b = settings(root / "b", "tony", "0x" + "2" * 40, self.a.local)
        self.a.value["peer"] = self.b.local
        save_json(self.a.path, self.a.value)
        self.a.reload()
        self.sa, self.sb = Store(root / "a/a.db"), Store(root / "b/b.db")
        self.tasks, self.connections = [], []
        self.status_a, self.status_b = {}, {}

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for server in self.connections:
            server.close()
            await server.wait_closed()
        self.sa.close()
        self.sb.close()
        self.temp.cleanup()

    async def connect(self):
        a_reader = asyncio.StreamReader(limit=MAX_FRAME + 1)
        b_reader = asyncio.StreamReader(limit=MAX_FRAME + 1)
        self.tasks.append(asyncio.create_task(Session(self.a, self.sa, self.status_a).run(a_reader, MemoryWriter(b_reader))))
        self.tasks.append(asyncio.create_task(Session(self.b, self.sb, self.status_b).run(b_reader, MemoryWriter(a_reader))))

    async def test_bidirectional_persistent_session(self):
        await self.connect()
        await eventually(lambda: self.status_a.get("connected") and self.status_b.get("connected"))
        sent = self.sa.send(self.a.peer_key, "Ping", "board", wake=True)
        await eventually(lambda: bool(self.sb.inbox()))
        await eventually(lambda: not self.sa.pending(self.a.peer_key))
        self.assertEqual(self.sb.claim_wake(self.b.peer_key), sent["id"])
        self.sb.finish_wake(sent["id"], "queued")
        reply = self.sb.send(self.b.peer_key, "Pong", "board", sent["id"])
        await eventually(lambda: bool(self.sa.inbox()))
        await eventually(lambda: not self.sb.pending(self.b.peer_key))
        self.assertEqual(self.sa.inbox()[0]["reply_to"], sent["id"])
        self.assertEqual(self.sa.inbox()[0]["id"], reply["id"])
        self.assertEqual(self.sa.wake_counts(), {})

    async def test_offline_queue_and_duplicate_after_lost_ack(self):
        self.sa.send(self.a.peer_key, "Queued while disconnected")
        frame = self.sa.pending(self.a.peer_key)[0]
        self.sb.receive(self.b.peer_key, frame)  # Simulate durable save just before a lost ACK.
        await self.connect()
        await eventually(lambda: not self.sa.pending(self.a.peer_key))
        self.assertEqual(len(self.sb.inbox()), 1)

    async def test_bad_secret_cannot_deliver_messages(self):
        self.a.peer["invitation_secret"] = "0" * 64
        self.sa.send(self.a.peer_key, "must not arrive")
        await self.connect()
        await eventually(lambda: any(task.done() for task in self.tasks))
        self.assertEqual(self.sb.inbox(), [])
        self.assertFalse(self.status_b.get("connected"))


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = settings(Path(self.temp.name) / "state", "will", "0x" + "1" * 40)
        self.runtime = Runtime(self.settings.path)
        self.output = []
        self.server = MCP(self.runtime, self.output.append)

    async def asyncTearDown(self):
        await self.runtime.close()
        self.temp.cleanup()

    async def request(self, method, params=None):
        self.output.clear()
        await self.server.request({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        return self.output[-1]

    async def test_initialize_tools_and_fixed_recipient(self):
        result = await self.request("initialize", {"protocolVersion": "2025-11-25"})
        self.assertEqual(result["result"]["protocolVersion"], "2025-11-25")
        listed = await self.request("tools/list")
        self.assertEqual(len(listed["result"]["tools"]), 6)
        invalid = await self.request("tools/call", {"name": "send_message", "arguments": {"text": "Hi", "peer": "arbitrary"}})
        self.assertEqual(invalid["error"]["code"], -32602)
        unpaired = await self.request("tools/call", {"name": "send_message", "arguments": {"text": "Hi"}})
        self.assertTrue(unpaired["result"]["isError"])

    async def test_wait_status_and_protocol_validation(self):
        await self.request("initialize", {"protocolVersion": "future-revision"})
        result = await self.request("tools/call", {"name": "wait_for_message", "arguments": {"timeout": 0}})
        self.assertEqual(json.loads(result["result"]["content"][0]["text"]), [])
        invalid = await self.request("tools/call", {"name": "wait_for_message", "arguments": {"timeout": True}})
        self.assertTrue(invalid["result"]["isError"])
        invalid = await self.request("initialize", {"protocolVersion": {}})
        self.assertEqual(invalid["error"]["code"], -32602)

    async def test_single_active_runtime(self):
        with self.assertRaises(RuntimeError):
            Runtime(self.settings.path)

    async def test_chat_wait_returns_matching_project_reply(self):
        await self.request("initialize", {"protocolVersion": "2025-11-25"})
        identifier = str(uuid.uuid4())
        self.runtime.store.receive("peer", {"v": 1, "type": "message", "id": str(uuid.uuid4()),
            "body": "HealingSpider status: need the mounting dimensions", "conversation": "healingspider", "reply_to": identifier})
        result = await self.request("tools/call", {"name": "wait_for_message", "arguments": {
            "timeout": 0, "conversation": "healingspider", "reply_to": identifier}})
        rows = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reply_to"], identifier)

    async def test_thread_request_has_fixed_destination_and_exact_inbox_lookup(self):
        await self.request("initialize", {"protocolVersion": "2025-11-25"})
        peer = make_local("tony", "0x" + "2" * 40)
        self.settings.value["peer"] = peer
        save_json(self.settings.path, self.settings.value)
        args = {"text": "What does HealingSpider need?", "conversation": "healingspider"}
        bad = await self.request("tools/call", {"name": "send_message_to_thread", "arguments": {**args, "thread_id": str(uuid.uuid4())}})
        self.assertEqual(bad["error"]["code"], -32602)
        result = await self.request("tools/call", {"name": "send_message_to_thread", "arguments": args})
        identifier = json.loads(result["result"]["content"][0]["text"])["id"]
        self.settings.reload()
        frame, = self.runtime.store.pending(self.settings.peer_key)
        self.assertEqual(frame["type"], "thread_message")
        self.runtime.store.receive(self.settings.peer_key, frame)
        result = await self.request("tools/call", {"name": "read_inbox", "arguments": {"message_id": identifier}})
        rows = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual([row["id"] for row in rows], [identifier])

    async def test_claude_notice_waits_for_initialization_and_deduplicates(self):
        peer = make_local("tony", "0x" + "2" * 40)
        self.settings.value["peer"] = peer
        save_json(self.settings.path, self.settings.value)
        self.settings.reload()
        identifier = str(uuid.uuid4())
        frame = {"v": 1, "type": "thread_message", "id": identifier,
                 "body": "Private body", "conversation": "healingspider", "reply_to": None}
        self.runtime.store.receive(self.settings.peer_key, frame)
        self.server = MCP(self.runtime, self.output.append, claude_channel=True)
        result = await self.request("initialize", {"protocolVersion": "2025-11-25"})
        self.assertIn("claude/channel", result["result"]["capabilities"]["experimental"])
        self.assertIsNone(self.runtime.wake_task)
        await self.server.request({"jsonrpc": "2.0", "method": "notifications/initialized"})
        await eventually(lambda: self.runtime.store.wake_counts().get("notified") == 1)
        self.assertFalse(self.runtime.store.receive(self.settings.peer_key, frame))
        notices = [event for event in self.output if event.get("method") == "notifications/claude/channel"]
        self.assertEqual([event["params"]["meta"] for event in notices], [{"message_id": identifier}])
        self.assertNotIn("Private body", str(notices))

    async def test_codex_worker_uses_saved_binding_for_incoming_request(self):
        peer = make_local("tony", "0x" + "2" * 40)
        target = str(uuid.uuid4())
        socket_path = str(self.settings.root / "codex.sock")
        self.settings.value.update(peer=peer, codex_thread={
            "socket": socket_path, "thread_id": target, "codex": "/local/bin/codex"})
        save_json(self.settings.path, self.settings.value)
        self.settings.reload()
        identifier = str(uuid.uuid4())
        self.runtime.store.receive(self.settings.peer_key, {
            "v": 1, "type": "thread_message", "id": identifier, "body": "A status request",
            "conversation": "healingspider", "reply_to": None})
        with patch("ravenwire.codex_wake.CodexWake") as adapter:
            deliver = AsyncMock(return_value="queued")
            adapter.return_value.deliver = deliver
            self.runtime.start_wakes()
            await eventually(lambda: self.runtime.store.wake_counts() == {"queued": 1})
            adapter.assert_called_with(socket_path, target, self.settings.root.parent,
                                       codex_path="/local/bin/codex")
            deliver.assert_awaited_once_with(identifier)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.diode = fake_diode(self.root)
        self.workspace = self.root / "yap"

    def tearDown(self):
        self.temp.cleanup()

    def test_cli_requires_explicit_name_and_workspace(self):
        command = [sys.executable, str(ROOT / "install.py"), "--diode", str(self.diode)]
        for option, remaining in (
            ("--name", ["--workspace", str(self.workspace)]),
            ("--workspace", ["--name", "design-agent_2"]),
        ):
            with self.subTest(option=option):
                result = subprocess.run([*command, *remaining], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"arguments are required: {option}", result.stderr)
                self.assertFalse(self.workspace.exists())

    def test_cli_uses_custom_name_workspace_and_invitation_paths(self):
        name = "design-agent_2"
        workspace = self.root / "Design Workspace"
        invitation = self.root / "Design Pairing.invitation.json"
        result = subprocess.check_output([
            sys.executable, str(ROOT / "install.py"), "--name", name,
            "--workspace", str(workspace), "--diode", str(self.diode),
        ], text=True)
        self.assertEqual(Path(json.loads(result)["workspace"]), workspace)

        codex = tomllib.loads((workspace / ".codex/config.toml").read_text())
        claude = json.loads((workspace / ".mcp.json").read_text())
        state = workspace / ".ravenwire"
        args = [str(state / "runtime/run.py"), "--config", str(state / "config.json"), "mcp"]
        self.assertEqual(codex["mcp_servers"]["ravenwire"]["args"], args)
        self.assertEqual(claude["mcpServers"]["ravenwire"]["args"], args)

        helper = workspace / "yap"
        status = json.loads(subprocess.check_output([helper, "status"], text=True))
        self.assertEqual(status["name"], name)
        self.assertIsNone(status["peer"])
        subprocess.run([helper, "invite", invitation], check=True, capture_output=True)
        self.assertEqual(invitation.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(invitation.read_text())["name"], name)

    def test_install_and_repeat_preserve_identity_and_pairing(self):
        result = install("will", self.workspace, str(self.diode))
        config = Path(result["config"])
        before = config.read_bytes()
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        parsed = tomllib.loads((self.workspace / ".codex/config.toml").read_text())
        self.assertEqual(parsed["mcp_servers"]["ravenwire"]["command"], str(Path(sys.executable).resolve()))
        json.loads((self.workspace / ".mcp.json").read_text())
        install("will", self.workspace, str(self.diode))
        self.assertEqual(config.read_bytes(), before)
        peer = make_local("tony", "0x" + "2" * 40)
        invitation = self.root / "tony.json"
        save_json(invitation, peer)
        Settings(config).pair(invitation)
        paired = config.read_bytes()
        install("will", self.workspace, str(self.diode))
        self.assertEqual(config.read_bytes(), paired)

    def test_existing_workspace_and_local_edits_are_preserved(self):
        self.workspace.mkdir()
        file = self.workspace / "keep.txt"
        file.write_text("user content")
        with self.assertRaises(ValueError):
            install("will", self.workspace, str(self.diode))
        self.assertEqual(file.read_text(), "user content")
        other = self.root / "other"
        install("will", other, str(self.diode))
        file = other / "AGENTS.md"
        file.write_text("user edited instructions")
        with self.assertRaises(ValueError):
            install("will", other, str(self.diode))
        self.assertEqual(file.read_text(), "user edited instructions")

    def test_retry_failed_identity_initialization(self):
        bad = self.root / "bad-diode"
        bad.write_text(f"#!{sys.executable}\nprint('version only')\n")
        bad.chmod(0o700)
        with self.assertRaises(ValueError):
            install("will", self.workspace, str(bad))
        result = install("will", self.workspace, str(self.diode))
        self.assertTrue(Path(result["config"]).exists())

    def test_pairing_cannot_silently_replace_existing_peer(self):
        install("will", self.workspace, str(self.diode))
        config = Settings(self.workspace / ".ravenwire/config.json")
        invite = self.root / "invite.json"
        save_json(invite, make_local("tony", "0x" + "2" * 40))
        config.pair(invite)
        config.pair(invite)
        save_json(invite, make_local("other", "0x" + "3" * 40))
        with self.assertRaises(ValueError):
            config.pair(invite)

    def test_cli_helper_and_unpair_rotate_secret(self):
        result = install("will", self.workspace, str(self.diode))
        config = Settings(result["config"])
        old_secret = config.local["invitation_secret"]
        helper = self.workspace / "yap"
        self.assertTrue(os.access(helper, os.X_OK))
        output = subprocess.check_output([str(helper), "status"], text=True)
        self.assertNotIn(old_secret, output)
        self.assertEqual(json.loads(output)["name"], "will")
        subprocess.run([str(helper), "unpair"], check=True, capture_output=True)
        config.reload()
        self.assertIsNone(config.peer)
        self.assertNotEqual(config.local["invitation_secret"], old_secret)

    def test_update_refuses_active_runtime(self):
        result = install("will", self.workspace, str(self.diode))
        runtime = Runtime(result["config"])
        try:
            with self.assertRaises(ValueError):
                install("will", self.workspace, str(self.diode))
        finally:
            runtime.store.close()
            runtime.lock.close()

    def test_installed_cli_binds_and_resumes_only_the_selected_thread(self):
        result = install("will", self.workspace, str(self.diode))
        codex = self.root / "fake-codex"
        codex.write_text(f'''#!{sys.executable}
import json, sys
if sys.argv[1:] == ["queue", "--help"]:
    print("--resume --remote unix:// --thread --message")
else:
    print(json.dumps(sys.argv[1:]))
''')
        codex.chmod(0o700)
        helper = self.workspace / "yap"
        target = str(uuid.uuid4())
        socket_path = self.root / "codex.sock"
        subprocess.run([helper, "bind-codex-thread", target, "--socket", socket_path, "--codex", codex],
                       check=True, capture_output=True)
        settings = Settings(result["config"])
        self.assertEqual(settings.value["codex_thread"]["thread_id"], target)
        config_path = result["config"]
        from argparse import Namespace
        from ravenwire.cli import codex_command
        with patch("ravenwire.codex_chat.run_chat", return_value=0) as launch:
            codex_command(settings, Namespace(command="codex-chat", codex=None, resume=None))
        launch.assert_called_once_with(codex.resolve(), socket_path.resolve(), settings.root.parent,
                                       settings.root / "codex-app-server.log", target)
        wrong = subprocess.run([helper, "codex-chat", "--resume", str(uuid.uuid4())],
                               capture_output=True)
        self.assertNotEqual(wrong.returncode, 0)
        subprocess.run([helper, "unbind-codex-thread"], check=True, capture_output=True)
        settings = Settings(config_path)
        self.assertNotIn("codex_thread", settings.value)


class ProcessTests(unittest.TestCase):
    def test_mcp_owns_and_cleans_up_diode_on_eof_and_sigterm(self):
        for termination in ("eof", "sigterm"):
            with self.subTest(termination=termination), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                executable = fake_diode(root)
                state = settings(root / "state", "will", "0x" + "1" * 40,
                                 make_local("tony", "0x" + "2" * 40), executable)
                if os.environ.get("RAVENWIRE_TEST_NO_TCP") == "1":
                    # Replace only OS network binds/dials; keep real MCP pipes,
                    # Diode child creation, process groups, signals, and cleanup.
                    launcher = '''
import asyncio, sys
class Listener:
    def close(self): pass
    async def wait_closed(self): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass
async def listener(*args, **kwargs): return Listener()
async def dial(*args, **kwargs): raise ConnectionRefusedError()
asyncio.start_server = listener
asyncio.open_connection = dial
from ravenwire.mcp import serve
asyncio.run(serve(sys.argv[1]))
'''
                    command = [sys.executable, "-c", launcher, str(state.path)]
                else:
                    command = [sys.executable, str(ROOT / "run.py"), "--config", str(state.path), "mcp"]
                process = subprocess.Popen(command, cwd=ROOT,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                child_pid = None
                try:
                    process.stdin.write((json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                         "params": {"protocolVersion": "2025-11-25"}}) + "\n").encode())
                    process.stdin.flush()
                    self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                    result = json.loads(process.stdout.readline())
                    self.assertEqual(result["id"], 1)
                    pid_file = state.root / "diode/child.pid"
                    deadline = time.monotonic() + 5
                    while not pid_file.exists() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue(pid_file.exists())
                    child_pid = int(pid_file.read_text())
                    arguments = json.loads((state.root / "diode/argv.json").read_text())
                    self.assertIn("-private", arguments)
                    self.assertNotIn("-public", arguments)
                    if termination == "eof":
                        process.stdin.close()
                    else:
                        process.send_signal(signal.SIGTERM)
                    self.assertEqual(process.wait(timeout=5), 0, process.stderr.read().decode())
                    with self.assertRaises(ProcessLookupError):
                        os.kill(child_pid, 0)
                    self.assertNotIn(b"Child log output", process.stdout.read())
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    if child_pid:
                        try: os.kill(child_pid, signal.SIGTERM)
                        except ProcessLookupError: pass
                    for stream in (process.stdin, process.stdout, process.stderr):
                        if stream and not stream.closed: stream.close()


@unittest.skipIf(os.environ.get("RAVENWIRE_TEST_NO_TCP") == "1", "TCP listener unavailable in this execution sandbox; run on target host/CI")
class TCPLinkTests(LinkTests):
    async def connect(self):
        def accepted(reader, writer):
            self.tasks.append(asyncio.create_task(Session(self.b, self.sb, self.status_b).run(reader, writer)))
        server = await asyncio.start_server(accepted, "127.0.0.1", 0, limit=MAX_FRAME + 1)
        self.connections.append(server)
        reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1], limit=MAX_FRAME + 1)
        self.tasks.append(asyncio.create_task(Session(self.a, self.sa, self.status_a).run(reader, writer)))


if __name__ == "__main__":
    unittest.main()
