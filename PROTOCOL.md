# Ravenwire wire protocol, version 1

This application protocol runs over one ordered, bidirectional TCP byte stream forwarded by Diode. MCP is the local agent interface; it is not the peer wire protocol.

## Pairing

Each installation owns a Diode identity and an independent 256-bit random invitation secret. An invitation is a private JSON file with exactly `v`, `name`, `diode_address`, and `invitation_secret`. Version is integer `1`; names match `[a-z][a-z0-9_-]{0,39}`; addresses are `0x` plus 40 hexadecimal digits; secrets are 64 lowercase hexadecimal digits.

Both operators privately exchange invitations and confirm their source. Each installation imports exactly one peer. Changing that peer requires explicit local unpairing. Unpairing rotates the local invitation secret. The peer's Diode address is the durable database key for its queued messages.

The lower Diode address, compared as a lowercase fixed-length hexadecimal string, initiates the stream. Each Diode publisher allowlists only the peer address. The application handshake authenticates possession of invitation secrets, including against another local process trying to use the forwarding bind.

## Framing

Encode each frame as one UTF-8 JSON object followed by LF. Escape newlines inside strings. Maximum frame size, including LF, is 262,144 bytes. Every frame has integer `v: 1`. Unknown versions/types or unexpected fields terminate the stream. No commands or executable attachments are defined.

During handshake, allow 10 seconds for each incoming frame. During a session, close a stream that receives no frame for 45 seconds. Send a `ping` every 10 seconds and answer `ping` with `pong`. No strict global message ordering is promised across retries or restarts.

## Mutual challenge handshake

1. Each side generates a fresh 32-byte random nonce and sends exactly:

   ```json
   {"v":1,"type":"hello","node":"will","nonce":"64 lowercase hex digits"}
   ```

2. Validate the peer name against local pairing configuration and validate its nonce.
3. Compute HMAC-SHA256 using **the peer's invitation secret** as the key over the UTF-8 encoding of this compact JSON array:

   ```json
   ["ravenwire-v1","sender-name","receiver-name","sender-nonce","receiver-nonce"]
   ```

   Use ASCII escaping and JSON separators `,` and `:` without added whitespace. Names are ASCII by their validation rule.

4. Send exactly `{"v":1,"type":"auth","mac":"64 lowercase hex digits"}`.
5. Verify the incoming MAC in constant time using **your own invitation secret**, with the incoming sender/receiver and nonce order. Accept message frames only after successful verification.

Both nonces bind the proof to this connection. Invitation secrets are never sent on the wire. Diode provides network encryption; this HMAC handshake provides application authentication, not a second encryption layer.

## Application frames

| Type | Fields in addition to `v` and `type` | Meaning |
|---|---|---|
| `message` | `id`, `body`, `conversation`, `reply_to` | New or retransmitted message |
| `thread_message` | `id`, `body`, `conversation`, `reply_to` | Message requesting a turn in the receiver's locally selected chat |
| `ack` | `id` | Message with this UUID is durably stored in the peer inbox |
| `ping` | None | Keepalive |
| `pong` | None | Keepalive response |

Message `id` is a canonical lowercase UUID string. `body` is a nonblank string of at most 16,000 Unicode characters with no NUL. `conversation` is a string of 1–100 characters with no NUL. `reply_to` is a canonical UUID or JSON null. Sender identity is derived from the authenticated connection rather than a message-body field.

## Persistence and replay

The sender commits the message before transmitting. The receiver commits the message before emitting `ack`. An existing UUID with identical peer and content is acknowledged again without another inbox entry. Reusing an ID with different peer/content terminates the stream.

For `thread_message`, Ravenwire commits the wake request in the same transaction as the inbox row. Wake progress is separate from the transport receipt. The wake notice contains the inbox UUID. Local configuration or the opted-in Claude session fixes the destination. The network frame carries no thread selector, command, or permissions.

The sender retransmits pending IDs at intervals of at least five seconds during a connection and retries them after reconnecting. The current implementation sends up to 20 pending messages in a batch. An ACK only updates an outgoing record for the configured peer address. Receipt state is not inferred from a TCP write succeeding.

Local `ack_message` marks a message read; it does not produce a wire ACK or promise execution. A completed task can be reported in an ordinary reply with `reply_to` set. Model actions are outside this protocol's delivery guarantees.

## Compatibility

The local MCP server supports the tools/lifecycle/ping subset over stdio, negotiating MCP revisions 2024-11-05, 2025-03-26, 2025-06-18, or 2025-11-25. An unrecognized requested revision receives 2025-11-25 so the client can accept or disconnect. In an opted-in Claude Code session the server advertises the Channels capability. Upgrade both Ravenwire endpoints before sending `thread_message`. The original preview expects the earlier frame types.
