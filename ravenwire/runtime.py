import asyncio
import fcntl
import os
import signal
import time

from .config import Settings
from .link import MAX_FRAME, Session
from .store import Store


class Runtime:
    """One MCP process owns one Diode child and one peer connection."""

    def __init__(self, config):
        self.settings = Settings(config)
        self.lock = open(self.settings.root / "runtime.lock", "a+")
        os.chmod(self.lock.name, 0o600)
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise RuntimeError("This installation already has an active messaging runtime.") from None
        self.store = Store(self.settings.root / "messages.sqlite3")
        self.store.recover_wakes()
        self.status = {"connected": False, "diode_running": False,
                       "last_error": None, "connected_at": None}
        self.child = None
        self.task = None
        self.wake_task = None
        self.wake_mode = "inbox"

    def snapshot(self):
        return {"name": self.settings.local["name"],
                "diode_address": self.settings.local["diode_address"],
                "peer": self.settings.peer["name"] if self.settings.peer else None,
                "lifecycle": "MCP-owned; stops when this client disconnects",
                "receiving_mode": self.wake_mode, "thread_wakes": self.store.wake_counts(),
                **self.status, **self.store.counts()}

    def start(self):
        self.task = asyncio.create_task(self.manage())

    def start_wakes(self, claude_notify=None):
        if self.wake_task is None:
            self.wake_task = asyncio.create_task(self.deliver_wakes(claude_notify))

    async def close(self):
        if self.wake_task:
            self.wake_task.cancel()
            await asyncio.gather(self.wake_task, return_exceptions=True)
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.stop_child()
        self.store.close()
        self.lock.close()

    async def deliver_wakes(self, claude_notify):
        from .codex_wake import CodexWake

        while True:
            identifier = None
            try:
                settings = Settings(self.settings.path)
                binding = settings.value.get("codex_thread")
                self.wake_mode = ("claude_channel" if claude_notify else
                                  "codex_thread" if binding else "inbox")
                if settings.peer and (claude_notify or binding):
                    deliver = claude_notify
                    if not claude_notify:
                        deliver = CodexWake(binding["socket"], binding["thread_id"],
                                            settings.root.parent, codex_path=binding["codex"]).deliver
                    identifier = self.store.claim_wake(settings.peer_key)
                    if identifier is not None:
                        result = await deliver(identifier)
                        self.store.finish_wake(identifier, result)
            except asyncio.CancelledError:
                if identifier is not None:
                    self.store.finish_wake(identifier, "uncertain")
                raise
            except (ValueError, OSError, RuntimeError, KeyError, TypeError) as error:
                if identifier is not None:
                    self.store.finish_wake(identifier, "uncertain")
                self.status["last_error"] = type(error).__name__
            await asyncio.sleep(0.5)

    async def stop_child(self):
        child, self.child = self.child, None
        if child and child.returncode is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(child.wait(), 2)
            except asyncio.TimeoutError:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await child.wait()
        self.status["diode_running"] = False

    async def manage(self):
        delay = 1
        while True:
            try:
                self.settings.reload()
                if not self.settings.peer:
                    await asyncio.sleep(1)
                    continue
                await self.paired_run()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                # Do not expose Diode log lines, invitations, or message content.
                self.status["last_error"] = type(error).__name__
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)

    async def paired_run(self):
        settings = self.settings
        tasks = set()
        busy = False

        async def connected(reader, writer):
            nonlocal busy
            if busy:
                writer.close()
                await writer.wait_closed()
                return
            busy = True
            try:
                await Session(settings, self.store, self.status).run(reader, writer)
            except (OSError, ValueError, asyncio.TimeoutError):
                self.status["last_error"] = "PeerConnectionError"
            finally:
                busy = False

        def accept(reader, writer):
            task = asyncio.create_task(connected(reader, writer))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        server = await asyncio.start_server(accept, "127.0.0.1", settings.listen_port,
                                            limit=MAX_FRAME + 1)
        try:
            log_path = settings.root / "diode.log"
            if log_path.exists() and log_path.stat().st_size > 4_000_000:
                log_path.replace(settings.root / "diode.previous.log")
            log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(log_fd, "ab", buffering=0) as log:
                self.child = await asyncio.create_subprocess_exec(
                    settings.diode, "-update=false",
                    f"-dbpath={settings.root / 'diode' / 'private.db'}",
                    f"-bind={settings.bind_port}:{settings.peer['diode_address']}:18770:tcp",
                    "publish", "-private",
                    f"127.0.0.1:{settings.listen_port}:18770:tcp,{settings.peer['diode_address']}",
                    stdout=log, stderr=log, start_new_session=True)
            self.status["diode_running"] = True
            if settings.dialer:
                tasks.add(asyncio.create_task(self.dial(settings, connected)))
            await self.monitor(settings)
        finally:
            server.close()
            active = tuple(tasks)
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)
            await server.wait_closed()
            await self.stop_child()

    async def monitor(self, settings):
        while True:
            if self.child.returncode is not None:
                raise RuntimeError("Diode process exited.")
            latest = Settings(settings.path)
            if latest.value != settings.value:
                return
            await asyncio.sleep(1)

    async def dial(self, settings, callback):
        delay = 1
        while True:
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(
                    "127.0.0.1", settings.bind_port, limit=MAX_FRAME + 1), 10)
                await callback(reader, writer)
                delay = 1
            except (OSError, asyncio.TimeoutError):
                self.status["last_error"] = "PeerUnavailable"
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)

    async def wait_inbox(self, timeout=30, conversation=None, reply_to=None):
        if type(timeout) not in (int, float) or not 0 <= timeout <= 30:
            raise ValueError("Timeout must be between 0 and 30 seconds.")
        deadline = time.monotonic() + timeout
        while True:
            rows = self.store.inbox(conversation=conversation, reply_to=reply_to)
            if rows or time.monotonic() >= deadline:
                return rows
            await asyncio.sleep(min(0.2, max(0, deadline - time.monotonic())))
