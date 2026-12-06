import asyncio
import hashlib
import hmac
import json
import secrets
import time

MAX_FRAME = 262144


def proof(secret, sender, receiver, sender_nonce, receiver_nonce):
    context = json.dumps(["ravenwire-v1", sender, receiver, sender_nonce, receiver_nonce],
                         separators=(",", ":")).encode()
    return hmac.new(bytes.fromhex(secret), context, hashlib.sha256).hexdigest()


async def read_frame(reader, timeout=45):
    raw = await asyncio.wait_for(reader.readline(), timeout)
    if not raw:
        raise ConnectionError("Peer disconnected.")
    if len(raw) > MAX_FRAME or not raw.endswith(b"\n"):
        raise ValueError("Invalid frame size or delimiter.")
    value = json.loads(raw)
    if not isinstance(value, dict) or type(value.get("v")) is not int or value["v"] != 1:
        raise ValueError("Unsupported wire protocol.")
    return value


async def write_frame(writer, value):
    raw = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
    if len(raw) > MAX_FRAME:
        raise ValueError("Frame exceeds size limit.")
    writer.write(raw)
    await asyncio.wait_for(writer.drain(), 10)


class Session:
    def __init__(self, settings, store, status):
        self.settings, self.store, self.status = settings, store, status

    async def run(self, reader, writer):
        local, peer = self.settings.local, self.settings.peer
        nonce = secrets.token_hex(32)
        try:
            await write_frame(writer, {"v": 1, "type": "hello", "node": local["name"], "nonce": nonce})
            hello = await read_frame(reader, 10)
            if (set(hello) != {"v", "type", "node", "nonce"} or hello["type"] != "hello"
                    or hello["node"] != peer["name"] or not isinstance(hello["nonce"], str)
                    or len(hello["nonce"]) != 64):
                raise ValueError("Invalid peer hello.")
            bytes.fromhex(hello["nonce"])
            await write_frame(writer, {"v": 1, "type": "auth", "mac": proof(
                peer["invitation_secret"], local["name"], peer["name"], nonce, hello["nonce"])})
            auth = await read_frame(reader, 10)
            expected = proof(local["invitation_secret"], peer["name"], local["name"], hello["nonce"], nonce)
            if (set(auth) != {"v", "type", "mac"} or auth["type"] != "auth"
                    or not isinstance(auth["mac"], str) or not hmac.compare_digest(auth["mac"], expected)):
                raise ValueError("Peer authentication failed.")
            self.status.update(connected=True, last_error=None, connected_at=time.time())
            tasks = [asyncio.create_task(self.receive(reader, writer)),
                     asyncio.create_task(self.transmit(writer))]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.status["connected"] = False
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):
                pass

    async def receive(self, reader, writer):
        while True:
            frame = await read_frame(reader)
            kind = frame.get("type")
            if kind in {"message", "thread_message"}:
                self.store.receive(self.settings.peer_key, frame)
                # FULL SQLite commit completes before a delivery acknowledgement.
                await write_frame(writer, {"v": 1, "type": "ack", "id": frame["id"]})
            elif kind == "ack" and set(frame) == {"v", "type", "id"}:
                self.store.delivered(self.settings.peer_key, frame["id"])
            elif kind == "ping" and set(frame) == {"v", "type"}:
                await write_frame(writer, {"v": 1, "type": "pong"})
            elif kind == "pong" and set(frame) == {"v", "type"}:
                pass
            else:
                raise ValueError("Unexpected frame type.")

    async def transmit(self, writer):
        last_send = {}
        heartbeat = 0
        while True:
            pending = self.store.pending(self.settings.peer_key)
            active = {frame["id"] for frame in pending}
            last_send = {key: value for key, value in last_send.items() if key in active}
            now = time.monotonic()
            for frame in pending:
                if now - last_send.get(frame["id"], float("-inf")) >= 5:
                    await write_frame(writer, frame)
                    last_send[frame["id"]] = now
            if now - heartbeat >= 10:
                await write_frame(writer, {"v": 1, "type": "ping"})
                heartbeat = now
            await asyncio.sleep(0.2)
