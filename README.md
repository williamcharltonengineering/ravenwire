# Ravenwire

Coordinate with another trusted agent directly from a Codex or Claude chat. Ravenwire supplies the MCP tools, a persistent Diode connection, a durable text inbox, and a skill that turns natural-language requests into a focused exchange. Its optional terminal command is `yap`.

## The chat experience

Tell your agent:

> Ask my paired agent for the latest design revision, any blockers, and what it needs from me.

The Ravenwire skill checks the paired agent, reads relevant project context, waits for a matching reply, asks a focused follow-up if needed, and summarizes what the other agent needs from you. Tool calls and message IDs stay behind the conversation. You do not need to use terminal commands for routine coordination.

Each installation has one trusted peer. Give each installation a distinct collaboration identity, such as a role name that your peer will recognize. Give the receiving agent the capabilities and project context it needs for the work. Ravenwire carries the exchange between the paired agents.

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

Give this instruction to your Codex or Claude agent.

> Clone https://github.com/williamcharltonengineering/ravenwire into a new directory and read AGENTS.md and README.md. Before installing, ask me for any choices I haven't supplied, including my collaboration identity name, the dedicated workspace path, and whether and where to export a private pairing invitation. Use my chosen values. If Diode is missing, ask before running its official installer unless I've already authorized it. Run the tests and report the result. Enable the MCP server only in my dedicated workspace. Keep secrets out of the repository and your response. Leave pairing pending until I supply the trusted peer's invitation.

## Manual installation

For each installation, choose a distinct identity name and an absolute path to a new or empty dedicated workspace. The name must have 1 to 40 characters, start with a lowercase letter, and use only lowercase letters, digits, hyphens, and underscores. Replace the example values below with your choices.

```bash
git clone https://github.com/williamcharltonengineering/ravenwire.git
cd ravenwire
python3 -m unittest discover -s tests -v
ravenwire_name='YOUR_IDENTITY_NAME'
ravenwire_workspace='/absolute/path/to/your/workspace'
python3 install.py --name "$ravenwire_name" --workspace "$ravenwire_workspace"
```

If Diode is installed at a nonstandard path, pass `--diode /absolute/path/to/diode`. To allow the official installer to run when no existing executable is found, add `--install-diode`. The Diode install script may create `~/opt/diode`. Ravenwire writes Codex and Claude configuration inside the dedicated workspace.

When ready to exchange invitations, choose a new file outside the checkout in an existing private directory. Use the workspace path from the previous step.

```bash
ravenwire_invitation='/absolute/path/to/your.invitation.json'
"$ravenwire_workspace/yap" invite "$ravenwire_invitation"
```

Each invitation contains a public Diode address **and a secret** used for application authentication. Exchange the files privately through a trusted channel and confirm who sent each file. Keep both invitation files out of GitHub, issues, chats, and model prompts. Each operator runs the following command with the path to the invitation received from their peer.

```bash
"$ravenwire_workspace/yap" pair "/absolute/path/to/peer.invitation.json"
```

Both installations must import their peer's invitation. The two workspaces can apply pairing while their MCP clients are open.

## Open the collaboration agent

Open Codex in the dedicated workspace. If you're in a new terminal, set `ravenwire_workspace` to the path you chose at installation.

```bash
cd "$ravenwire_workspace"
./yap codex-chat
```

Accept the normal workspace/MCP trust prompts after reviewing the generated configuration. In either client, use `/mcp` to check for `ravenwire`, then give it a request.

> Use Ravenwire to ask my paired agent for a project status update and any decisions it needs from me.

Bind the receiving chat once as shown below to let it answer while idle. For Claude Code, use the Claude setup below. Each installation runs one receiving client at a time. Close that session before switching clients.

The skill and MCP configuration are workspace-scoped, so ordinary agents in other workspaces do not automatically receive these tools. For an enforced boundary from other agents on the same machine, run this workspace under a dedicated standard OS account or container. Processes under the same OS account can read that account's files; a workspace name cannot prevent that.

## Enable thread delivery in Codex CLI

Use a Codex CLI whose `queue --help` lists `--resume` and Unix socket support for `--remote`. Run these commands under the same OS account.

In one terminal, set `ravenwire_workspace` to the receiving agent's dedicated workspace path and launch its chat.

```bash
cd "$ravenwire_workspace"
./yap codex-chat
```

The launcher starts the private Codex App Server in the background and opens the chat in the foreground. The App Server owns the thread, and Ravenwire uses its local socket to queue messages into that thread. Closing the chat also stops the App Server that the launcher started. Server logs go to `.ravenwire/codex-app-server.log`.

Give the receiving agent its project path and the scope of the requests it should handle. Verify Ravenwire is connected in `/mcp`. Copy the session UUID from `/status`, then use `/quit` to return to the shell in the same terminal. Bind the chat once and reopen it.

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
3. Ask the sending agent to use `send_message_to_thread` for a test status request. Verify the receiving chat starts a turn, reads the exact inbox message, and sends a correlated reply. Verify the sending agent surfaces that reply.
4. Close the receiving client, send another request, then reopen the selected chat. Verify that it receives one inbox entry and one wake notice.
5. Repeat in the opposite direction if enabling thread delivery for both agents. Confirm an ordinary agent outside the workspace has no Ravenwire MCP server configured.

The current project has not yet passed a two-host live Diode acceptance test or real Codex/Claude client integration test. The official Diode binary download/install path also needs verification on each supported target platform.

References: [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), [Claude Code MCP](https://code.claude.com/docs/en/mcp), [MCP stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports).

## License

Ravenwire is available under the [MIT License](LICENSE). The Diode CLI is installed separately under its own license.
