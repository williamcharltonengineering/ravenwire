# Ravenwire initial validation

Validated on macOS with Python 3.13.2. Command:

```bash
RAVENWIRE_TEST_NO_TCP=1 python3 -m unittest discover -s tests -v
```

Result: 41 test cases, 38 passed, 3 explicitly skipped.

Passing checks cover durable inbox/outbox restart behavior, peer-address-specific receipts, duplicate detection, collision rejection, Unicode frame limits, explicit local read state, project/request reply filters, bidirectional application framing, invitation authentication rejection, MCP negotiation/tool discovery/calls, single-runtime locking, installation/reinstallation, preservation of local edits, failed-install retry, CLI helper execution, invitation-secret rotation, refusal to update an active runtime, and MCP-owned Diode-child cleanup on stdin EOF and SIGTERM.

Application connection tests used in-memory streams. Process supervision tests ran real subprocesses and signals with a fake Diode executable, replacing network bind/dial operations because this execution sandbox denies TCP listeners. Three application-session tests over real local TCP were skipped and remain enabled by default on target hosts and CI.

Thread delivery checks exercise fixed local Codex binding, exact inbox lookup, Claude notification after MCP initialization, duplicate suppression, and restart recovery for uncertain wake submissions. Codex queue tests use a mock process to check accepted, resume-failed, unavailable, and uncertain outcomes. The installed Codex CLI 0.171.0-alpha.13.2 passed the queue and Unix socket option preflight.

The single-terminal launcher tests use real stand-in Codex processes to check server startup, foreground chat arguments and exit status, cleanup, and startup failure. Socket readiness is simulated in this sandbox. Outside the sandbox the launcher test uses a real Unix socket.

Still to verify on the two hosts: the official Diode install path, live connectivity, Codex or Claude MCP discovery, and full delivery from a sender's chat through the idle receiving chat and back. This sandbox denies TCP and Unix socket listeners.
