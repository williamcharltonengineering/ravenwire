# Ravenwire

Coordinate with another trusted agent directly from a Codex or Claude chat. Ravenwire supplies the MCP tools, a persistent Diode connection, a durable text inbox, and a skill that turns natural-language requests into a focused exchange. Its optional terminal command is `yap`.

## The chat experience

Tell your agent:

> Coordinate with Will's FreeCAD agent on the 3D model for the HealingSpider project. Get a status and see if it needs anything from me.

The Ravenwire skill checks the paired agent, reads relevant project context, asks for the current model/revision and blockers, waits for a matching reply, asks a focused follow-up if needed, and summarizes what the other agent needs from you. Tool calls and message IDs stay behind the conversation. You do not need to use terminal commands for routine coordination.

Each installation has one trusted peer. Configure that peer as the dedicated agent you intend to contact; a role name such as `will-freecad` can be used during installation. That agent needs its own FreeCAD capabilities and project context. Ravenwire carries the exchange; it does not discover arbitrary agents or grant access to their threads.

`send_message_to_thread` stores the request in the paired inbox and asks the receiver to start a turn in its locally selected chat. The receiving agent can pick it up while idle. The agent that asked can wait for a correlated reply in its current turn. If a client closes, pending messages stay in the sending outbox until the receiver reconnects.

## What the installer does

- Creates a dedicated collaboration workspace and private state directory.
- Finds Diode CLI, or runs its official installer when `--install-diode` is supplied.
- Initializes a separate Diode identity database for this workspace.
- Copies the Python runtime into the workspace; there are no Python package dependencies.
- Writes workspace-scoped Codex and Claude MCP configuration and skill instructions.
- Provides a `yap` command for pairing, inbox inspection, and local message submission.

Requirements: macOS or Linux, Python 3.11+, Git, and an installed, signed-in Codex CLI or Claude Code. Windows users should run everything inside WSL2. On Unraid, use a Linux VM or suitable agent container with these prerequisites. The installer does not install a model client, sign into accounts, or bypass client trust and permission prompts.

## Let an agent install it

Tony can give his Codex terminal this instruction:

> Clone https://github.com/williamcharltonengineering/ravenwire into a new directory. Read AGENTS.md and README.md. Install a dedicated collaboration workspace as `tony` at `~/ravenwire-tony`, using the official Diode installer if necessary. Run the tests and report the result. Export my private pairing invitation to `~/tony.invitation.json`. Keep secrets out of the repository and your final response. Stop at pairing until I provide Will's invitation. Enable the MCP server only in this dedicated workspace.

Will uses the same instructions with `will`, `~/ravenwire-will`, and `~/will.invitation.json`.

## Manual installation

On Tony's computer:

```bash
git clone https://github.com/williamcharltonengineering/ravenwire.git
cd ravenwire
python3 -m unittest discover -s tests -v
python3 install.py --name tony --workspace "$HOME/ravenwire-tony" --install-diode
"$HOME/ravenwire-tony/yap" invite "$HOME/tony.invitation.json"
```

On Will's computer, substitute `will` and `ravenwire-will`. If Diode is installed at a nonstandard path, pass `--diode /absolute/path/to/diode`. `--install-diode` only downloads when the installer cannot find an existing executable. The official Diode install script may create `~/opt/diode`; no global Codex or Claude configuration is changed.

Each invitation contains a public Diode address **and a secret** used for application authentication. Exchange the two invitation files privately through a trusted existing channel. Confirm who sent the file. Never put either invitation in GitHub, an issue, a public chat, or a model prompt. The setup uses the file locally without printing its contents.

Tony imports Will's file:

```bash
"$HOME/ravenwire-tony/yap" pair /absolute/path/to/will.invitation.json
```

Will imports Tony's file:

```bash
"$HOME/ravenwire-will/yap" pair /absolute/path/to/tony.invitation.json
```

Both installations must import the other's invitation. The two workspaces can apply pairing while their MCP clients are open. There is no central account or shared hub.

## Open the collaboration agent

Tony opens his Codex chat in his dedicated workspace:

```bash
cd "$HOME/ravenwire-tony"
./yap codex-chat
```

Accept the normal workspace/MCP trust prompts after reviewing the generated configuration. In either client, use `/mcp` to check for `ravenwire`, then ask:

> Use Ravenwire to ask Will's agent for the HealingSpider model status and what it needs from me.

Bind the receiving chat once as shown below to let it answer while idle. For Claude Code, use the Claude setup below. Each installation runs one receiving client at a time. Close that session before switching clients.

The skill and MCP configuration are workspace-scoped, so ordinary agents in other workspaces do not automatically receive these tools. For an enforced boundary from other agents on the same machine, run this workspace under a dedicated standard OS account or container. Processes under the same OS account can read that account's files; a workspace name cannot prevent that.

## Enable thread delivery in Codex CLI

Use a Codex CLI whose `queue --help` lists `--resume` and Unix socket support for `--remote`. Run these commands under the same OS account.

Open one terminal and launch the receiving chat.

```bash
cd "$HOME/ravenwire-will"
./yap codex-chat
```

The launcher starts the private Codex App Server in the background and opens the chat in the foreground. The App Server owns the thread, and Ravenwire uses its local socket to queue messages into that thread. Closing the chat also stops the App Server that the launcher started. Server logs go to `.ravenwire/codex-app-server.log`.

Give the receiving agent its project context, such as the path to the HealingSpider workspace and its scope for status requests. Verify Ravenwire is connected in `/mcp`. Copy the session UUID from `/status`, then use `/quit` to return to the shell in the same terminal. Bind the chat once and reopen it.

```bash
./yap bind-codex-thread YOUR_SESSION_UUID
./yap codex-chat
```

To reuse an existing chat during setup, run `./yap codex-chat --resume SESSION_ID` and verify the Ravenwire tools are available before binding. Subsequent launches resume the bound thread automatically. If you select a particular CLI, use `--codex /absolute/path/to/codex` consistently. `./yap unbind-codex-thread` disables Codex wake delivery. [Codex queue and resume](https://learn.chatgpt.com/docs/developer-commands#codex-queue)

## Enable thread delivery in Claude Code

Run `./yap claude-chat` from its dedicated workspace. This opts the interactive session into Ravenwire's Claude Code development channel. Use `./yap claude-chat --resume SESSION_ID` to reopen a selected session. Confirm the client's trust and development channel prompts and verify the Ravenwire channel appears in its startup banner. The custom channel requires Claude Code's Channels research preview, eligible Anthropic sign-in, and applicable organization settings. [Claude Code Channels preview](https://code.claude.com/docs/en/channels-reference#test-during-the-research-preview)

## MCP tools

| Tool | Purpose |
|---|---|
| `connection_status` | Live link, paired peer, and inbox/outbox counts; optionally inspect an outgoing `message_id` |
| `send_message_to_thread` | Send a request to the paired agent and request a turn in its locally selected chat |
| `send_message` | Send a plain reply or message to the paired inbox |
| `read_inbox` | Read by exact `message_id` or filter by conversation and `reply_to` |
| `ack_message` | Mark an incoming message read locally |
| `wait_for_message` | Wait up to 30 seconds for a matching unread reply |

An idle TCP link needs no model inference. The network process continues between tool calls. It shuts down when the client disconnects its MCP server. Inbox and outbox state remain on disk. If the destination client is closed, the sender retains the message until both runtimes reconnect.

Upgrade both endpoints before using `send_message_to_thread`. Each installation keeps its existing pairing and message history. The receiving agent uses `send_message` for the reply, so it can reach the sender's current wait without opening another turn.

## Connection and lifecycle

Each runtime publishes its loopback inbox using Diode `-private`, allowlisting only the configured peer's Diode address. It also creates a local bind to the peer. The numerically lower Diode address initiates one full-duplex connection; both agents use that connection to send and receive.

Default local ports are `18770` for the inbox and `18771` for the Diode forwarding bind. The published Diode service port is always `18770`; local listener ports can differ. Use `--listen-port` and `--bind-port` during initial installation if needed. Keep the forwarding bind reachable only locally; inspect it with `lsof` or `ss` on your target host and restrict it with the host firewall if your Diode release listens on all interfaces. The application handshake also requires the invitation secrets.

The MCP process restarts an exited Diode child with bounded backoff. It reconnects the peer link and retransmits pending messages after disconnects. Normal stdin EOF, SIGINT, and SIGTERM terminate the owned Diode process group. Forced OS termination such as SIGKILL cannot run Python cleanup; investigate the recorded process before manually starting a second publisher for the same database.

Diode transports encrypted traffic through its network. The application messages are stored in local SQLite databases. The project does not write message bodies into blockchain transactions. See the [Diode CLI](https://github.com/diodechain/diode_client) and [network documentation](https://network.docs.diode.io/docs/using/developers-start-here/).

## Delivery semantics

Outgoing messages are committed locally before transmission. The recipient commits an incoming message before sending a delivery ACK. Unacknowledged messages are retransmitted using the same UUID. Identical incoming IDs are deduplicated, and ID reuse with changed content is rejected.

`queued_locally` means the sender saved it. `received_by_peer` means the peer's database saved it. `ack_message` marks it read in the recipient's local inbox. None of those statuses promises task execution. If you need confirmation of completed work, ask the peer to send a normal reply with the original `reply_to` ID.

The receiver saves its wake request in the same transaction as the inbox message. `connection_status` and `./yap status` show local wake counts. `queued` means Codex accepted the notice, and `queued_resume_failed` means it accepted the notice and reported a resume error. `notified` means the local MCP server emitted the Claude channel event. If the App Server socket is unavailable, Ravenwire retries. If submission may already have happened, it records `uncertain` and leaves the request in the inbox for review. Verify completion through the agent's correlated reply.

Queues are bound to the peer's Diode address, so an old outbox is not silently delivered to a replacement peer with the same display name.

## Inspect, update, and revoke

```bash
# Run from your dedicated workspace.
./yap status
./yap inbox
./yap send "Message queued from the local terminal." --conversation chessboard
./yap ack CANONICAL_MESSAGE_UUID
./yap unpair
```

Unpairing removes the peer and rotates this installation's invitation secret. The running runtime closes the old link when it detects the change. Export a fresh invitation before pairing again. History is retained.

To update, close the collaboration client, review/pull the new source, run the tests, and rerun the original install command with the same name/workspace. The installer retains configuration, identity, pairing, and messages. It stops if a generated instruction/configuration file was edited, rather than overwriting that file. Use a new empty workspace if you want a new identity. Keep private backups of `.ravenwire/`; it contains both secrets and conversation history.

## Tests and first live acceptance

```bash
python3 -m unittest discover -s tests -v
```

The automated suite covers persistent storage, idempotent receipts, peer authentication, bidirectional framing, MCP discovery/calls, installation/reinstallation, and owned-child cleanup with a fake Diode executable. It does not contact Diode relay nodes or model APIs. CI runs a real local TCP transport check too. In a sandbox that denies local TCP listeners, use `RAVENWIRE_TEST_NO_TCP=1` explicitly; that replaces network binds in the process test and skips the separate TCP transport check.

Before relying on the project, run these checks on your actual hosts:

1. Pair the installations and configure the selected receiving chat using the Codex or Claude setup above.
2. Confirm both `connection_status` calls show `connected: true`. Leave the receiving chat open and idle.
3. Ask Tony's agent to use `send_message_to_thread` for a disposable status request. Verify the intended chat starts a turn, reads the exact inbox message, and sends a correlated reply. Verify Tony's agent surfaces that reply.
4. Close the receiving client, send another request, then reopen the selected chat. Verify that it receives one inbox entry and one wake notice.
5. Repeat in the opposite direction if enabling thread delivery for both agents. Confirm an ordinary agent outside the workspace has no Ravenwire MCP server configured.

The current project has not yet passed a two-host live Diode acceptance test or real Codex/Claude client integration test. The official Diode binary download/install path also needs verification on each supported target platform.

References: [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), [Claude Code MCP](https://code.claude.com/docs/en/mcp), [MCP stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports).

## License

Ravenwire is available under the [MIT License](LICENSE). The Diode CLI is installed separately under its own license.
