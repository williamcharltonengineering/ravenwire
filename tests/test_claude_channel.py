import unittest
import uuid

from ravenwire.claude_channel import CLAUDE_CHANNEL_CAPABILITIES, notify


class ClaudeChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_notice_only_passes_validated_inbox_id_to_claude(self):
        identifier = str(uuid.uuid4())
        notifications = []

        await notify(notifications.append, identifier)

        self.assertEqual(CLAUDE_CHANNEL_CAPABILITIES, {"claude/channel": {}})
        self.assertEqual(notifications, [{
            "jsonrpc": "2.0",
            "method": "notifications/claude/channel",
            "params": {
                "content": "A Ravenwire peer request is ready in the inbox.",
                "meta": {"message_id": identifier},
            },
        }])

    async def test_write_failure_stays_visible_to_the_dispatcher(self):
        def disconnected(_notification):
            raise BrokenPipeError("client disconnected")

        with self.assertRaises(BrokenPipeError):
            await notify(disconnected, str(uuid.uuid4()))
