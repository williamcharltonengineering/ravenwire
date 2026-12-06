import asyncio
import os
import signal
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from ravenwire.codex_wake import CodexWake, _socket_available, validate_queue_support


THREAD = "12b60dad-45f5-4a2f-9e25-fa3ea975199a"
MESSAGE = "4d1d1201-37d5-4069-9371-35da3a105008"
RECEIPT = f"Queued message queue-id for thread {THREAD}.\n".encode()


class QueueSupportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.codex_path = self.workspace / "codex"
        self.codex_path.write_text("#!/bin/sh\n")
        self.codex_path.chmod(0o700)

    def test_validates_queue_resume_and_socket_support(self):
        with patch("ravenwire.codex_wake.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess(
                (), 0, "--resume --remote unix:// --thread --message", ""
            )
            self.assertEqual(validate_queue_support(self.codex_path), self.codex_path.resolve())
            self.assertEqual(run.call_args.args[0], [self.codex_path.resolve(), "queue", "--help"])
            run.return_value.stdout = "--remote unix:// --thread --message"
            with self.assertRaisesRegex(ValueError, "queue --resume"):
                validate_queue_support(self.codex_path)

    def test_binding_requires_uuid_and_short_absolute_path(self):
        with self.assertRaises(ValueError):
            CodexWake(self.workspace / "s", "some-thread", self.workspace, codex_path=self.codex_path)
        with self.assertRaisesRegex(ValueError, "shorter"):
            CodexWake(self.workspace / ("s" * 104), THREAD, self.workspace, codex_path=self.codex_path)
        with self.assertRaisesRegex(ValueError, "absolute"):
            CodexWake("ws://localhost:4000", THREAD, self.workspace, codex_path=self.codex_path)

    def test_socket_must_have_private_parent_and_same_user_owner(self):
        endpoint = SimpleNamespace(st_uid=os.getuid(), st_mode=stat.S_IFSOCK | 0o755)
        directory = SimpleNamespace(st_uid=os.getuid(), st_mode=stat.S_IFDIR | 0o700)
        path = Mock()
        path.parent.stat.return_value = directory
        path.lstat.return_value = endpoint
        self.assertTrue(_socket_available(path))
        directory.st_mode |= 0o050
        self.assertFalse(_socket_available(path))
        directory.st_mode &= ~0o050
        endpoint.st_uid += 1
        self.assertFalse(_socket_available(path))
        endpoint.st_uid = os.getuid()
        endpoint.st_mode = stat.S_IFLNK | 0o777
        self.assertFalse(_socket_available(path))


class CodexWakeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.codex_path = self.workspace / "codex"
        self.codex_path.write_text("#!/bin/sh\n")
        self.codex_path.chmod(0o700)
        self.wake = CodexWake(self.workspace / "s", THREAD, self.workspace, codex_path=self.codex_path)

    async def test_unavailable_socket_leaves_message_retryable(self):
        with patch("ravenwire.codex_wake.asyncio.create_subprocess_exec", new_callable=AsyncMock) as launch:
            self.assertEqual(await self.wake.deliver(MESSAGE), "retry")
            launch.assert_not_awaited()

    async def test_deliver_uses_local_thread_and_safe_lookup_prompt(self):
        process = self.mock_process(RECEIPT, b"")
        with patch("ravenwire.codex_wake._socket_available", return_value=True), patch(
            "ravenwire.codex_wake.asyncio.create_subprocess_exec", new_callable=AsyncMock,
            return_value=process,
        ) as launch:
            self.assertEqual(await self.wake.deliver(MESSAGE), "queued")
        args = launch.call_args.args
        self.assertEqual(args[:-1], (
            self.codex_path.resolve(), "queue", "--resume", "--remote", f"unix://{self.wake.socket_path}",
            "--thread", THREAD, "--message",
        ))
        self.assertIn(f'read_inbox(message_id="{MESSAGE}")', args[-1])
        self.assertIn(f'reply_to="{MESSAGE}"', args[-1])

    async def test_queue_warning_preserves_acceptance_without_claiming_resume(self):
        warning = f"Warning: message was queued, but could not resume thread {THREAD}: unavailable"
        process = self.mock_process(RECEIPT, warning.encode())
        self.assertEqual(await self.deliver_with(process), "queued_resume_failed")

    async def test_unexpected_receipt_and_nonzero_exit_are_uncertain(self):
        wrong_thread = RECEIPT.replace(THREAD.encode(), MESSAGE.encode())
        self.assertEqual(await self.deliver_with(self.mock_process(wrong_thread, b"")), "uncertain")
        failure = self.mock_process(RECEIPT, b"", returncode=1)
        self.assertEqual(await self.deliver_with(failure), "uncertain")

    async def test_timeout_kills_child_and_preserves_uncertainty(self):
        process = self.mock_process(b"", b"")

        async def expired():
            raise asyncio.TimeoutError

        process.communicate.side_effect = expired
        self.assertEqual(await self.deliver_with(process), "uncertain")
        process.kill.assert_called_once_with()
        process.wait.assert_awaited_once_with()

    @staticmethod
    def mock_process(stdout, stderr, returncode=0):
        return SimpleNamespace(
            returncode=returncode, communicate=AsyncMock(return_value=(stdout, stderr)),
            kill=Mock(), wait=AsyncMock(return_value=-signal.SIGKILL),
        )

    async def deliver_with(self, process):
        with patch("ravenwire.codex_wake._socket_available", return_value=True), patch(
            "ravenwire.codex_wake.asyncio.create_subprocess_exec", new_callable=AsyncMock,
            return_value=process,
        ):
            return await self.wake.deliver(MESSAGE)
