import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from .config import Settings, save_json
from .store import Store, message_id


def main():
    parser = argparse.ArgumentParser(description="Durable peer messaging for a dedicated agent workspace.")
    parser.add_argument("--config", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    mcp = commands.add_parser("mcp", help="Serve MCP over stdio and supervise Diode for this client session.")
    mcp.add_argument("--claude-channel", action="store_true")
    server = commands.add_parser("codex-server", help="Run the App Server separately for debugging.")
    server.add_argument("--codex", type=Path)
    chat = commands.add_parser("codex-chat", help="Open the dedicated Codex chat and manage its private App Server.")
    chat.add_argument("--codex", type=Path)
    chat.add_argument("--resume", metavar="SESSION_ID")
    bind = commands.add_parser("bind-codex-thread", help="Enable remote wake for a single local Codex thread.")
    bind.add_argument("thread_id")
    bind.add_argument("--socket", type=Path)
    bind.add_argument("--codex", type=Path)
    commands.add_parser("unbind-codex-thread", help="Disable turns started by incoming Ravenwire requests.")
    claude = commands.add_parser("claude-chat", help="Open Claude Code with Ravenwire Channels enabled for this chat.")
    claude.add_argument("--resume", metavar="SESSION_ID")
    commands.add_parser("status")
    inbox = commands.add_parser("inbox")
    inbox.add_argument("--all", action="store_true")
    send = commands.add_parser("send")
    send.add_argument("text")
    send.add_argument("--conversation", default="general")
    send.add_argument("--reply-to")
    send.add_argument("--wake", action="store_true", help="Request a turn in the peer's bound chat.")
    ack = commands.add_parser("ack")
    ack.add_argument("message_id")
    pair = commands.add_parser("pair")
    pair.add_argument("invitation", type=Path)
    commands.add_parser("unpair", help="Stop the current peer connection and clear the configured peer.")
    invite = commands.add_parser("invite")
    invite.add_argument("output", type=Path)
    arguments = parser.parse_args()
    os.umask(0o077)
    try:
        settings = Settings(arguments.config)
        if arguments.command == "mcp":
            from .mcp import serve
            asyncio.run(serve(arguments.config, claude_channel=arguments.claude_channel or
                              os.environ.get("RAVENWIRE_CLAUDE_CHANNEL") == "1"))
            return
        if arguments.command in {"codex-server", "codex-chat", "bind-codex-thread", "unbind-codex-thread"}:
            codex_command(settings, arguments)
            return
        if arguments.command == "claude-chat":
            command = ["claude", "--dangerously-load-development-channels", "server:ravenwire"]
            if arguments.resume:
                command.extend(["--resume", arguments.resume])
            os.chdir(settings.root.parent)
            os.execvpe(command[0], command, {**os.environ, "RAVENWIRE_CLAUDE_CHANNEL": "1"})
        if arguments.command == "pair":
            settings.pair(arguments.invitation)
            print("Paired with " + settings.peer["name"] + ". Active runtime will apply this automatically.")
            return
        if arguments.command == "unpair":
            import secrets
            # An unpaired installation can later pair again. Old messages stay in SQLite.
            settings.value["peer"] = None
            settings.value["local"]["invitation_secret"] = secrets.token_hex(32)
            save_json(settings.path, settings.value)
            if settings.peer_key:
                store = Store(settings.root / "messages.sqlite3")
                try:
                    store.cancel_peer_wakes(settings.peer_key)
                finally:
                    store.close()
            print("Unpaired and invitation secret rotated. Active runtime will close this peer connection. Export a fresh invitation before pairing again.")
            return
        if arguments.command == "invite":
            with arguments.output.open("x", encoding="utf-8") as output:
                json.dump(settings.local, output, indent=2)
                output.write("\n")
            arguments.output.chmod(0o600)
            print("Wrote private invitation. Exchange it privately; do not commit or publish it.")
            return
        store = Store(settings.root / "messages.sqlite3")
        try:
            if arguments.command == "send":
                if not settings.peer:
                    raise ValueError("Pair this installation before sending.")
                result = store.send(settings.peer_key, arguments.text,
                                    arguments.conversation, arguments.reply_to, wake=arguments.wake)
            elif arguments.command == "inbox":
                result = store.inbox(unread_only=not arguments.all)
            elif arguments.command == "ack":
                result = store.mark_read(arguments.message_id)
            else:
                result = {"name": settings.local["name"], "diode_address": settings.local["diode_address"],
                          "peer": settings.peer["name"] if settings.peer else None,
                          "note": "Use connection_status in the active MCP client for live connection state.",
                          "thread_wakes": store.wake_counts(),
                          **store.counts()}
            print(json.dumps(result, indent=2))
        finally:
            store.close()
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        print(f"ravenwire: {error}", file=sys.stderr)
        raise SystemExit(1) from None


def codex_command(settings, arguments):
    from .codex_chat import run_chat, prepare_socket_directory
    from .codex_wake import CodexWake, codex_socket_path, find_queue_codex, validate_queue_support

    binding = settings.value.get("codex_thread", {})
    if arguments.command == "unbind-codex-thread":
        settings.value.pop("codex_thread", None)
        save_json(settings.path, settings.value)
        print("Ravenwire will keep incoming requests in the inbox.")
        return
    workspace = settings.root.parent
    default_socket = (Path.home() / ".ravenwire-codex" /
                      (settings.local["diode_address"][2:18].lower() + ".sock"))
    socket = codex_socket_path(getattr(arguments, "socket", None) or binding.get("socket", default_socket))
    codex = find_queue_codex(arguments.codex or binding.get("codex"))
    if arguments.command == "bind-codex-thread":
        wake = CodexWake(socket, arguments.thread_id, workspace, codex_path=validate_queue_support(codex))
        settings.value["codex_thread"] = {"socket": str(wake.socket_path),
                                           "thread_id": wake.thread_id, "codex": str(wake.codex_path)}
        save_json(settings.path, settings.value)
        print("Ravenwire will queue wake requests for Codex thread " + wake.thread_id + ".")
        return
    if arguments.command == "codex-server":
        prepare_socket_directory(socket.parent)
        os.chdir(workspace)
        os.execv(codex, [str(codex), "app-server", "--listen", f"unix://{socket}"])
    thread = binding.get("thread_id")
    if arguments.resume:
        requested = message_id(arguments.resume)
        if thread and requested != thread:
            raise ValueError("This workspace is bound to a different thread. Unbind it before selecting a new one.")
        thread = requested
    exit_code = run_chat(codex, socket, workspace, settings.root / "codex-app-server.log", thread)
    if exit_code:
        raise SystemExit(exit_code)
