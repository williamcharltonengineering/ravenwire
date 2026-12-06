"""Run the agent's private App Server and foreground chat in one terminal."""

import fcntl
import os
import signal
import socket
import stat
import subprocess
import time


def prepare_socket_directory(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Use a private App Server socket directory owned by this account (mode 700).")


def socket_identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if info.st_uid != os.getuid() or not stat.S_ISSOCK(info.st_mode):
        raise ValueError(f"App Server socket path is occupied by another file: {path}")
    return (info.st_dev, info.st_ino)


def listener_ready(path):
    if socket_identity(path) is None:
        return False
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.25)
        try:
            connection.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        return True


def remove_socket(path, expected):
    if expected is None:
        return
    try:
        if socket_identity(path) == expected:
            path.unlink(missing_ok=True)
    except ValueError:
        # A different file at that path belongs to someone else.
        pass


def stop_process(process, *, group=False):
    if process is None or process.poll() is not None:
        return

    def send(sig):
        try:
            if group:
                os.killpg(process.pid, sig)
            else:
                process.send_signal(sig)
        except ProcessLookupError:
            pass

    send(signal.SIGTERM)
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        send(signal.SIGKILL)
        process.wait()


def run_chat(codex, endpoint, workspace, log_path, thread, *, startup_timeout=10):
    prepare_socket_directory(endpoint.parent)
    # Separate from runtime.lock, which the Codex MCP subprocess acquires.
    with endpoint.with_name(endpoint.name + ".launch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("This Ravenwire Codex chat is already open.") from None
        return _run_chat(codex, endpoint, workspace, log_path, thread, startup_timeout)


def _run_chat(codex, endpoint, workspace, log_path, thread, startup_timeout):
    server = chat = owned_socket = None
    interrupted = None

    def stop(signum, _frame):
        nonlocal interrupted
        # Let the foreground chat handle Ctrl-C while it owns the terminal input.
        if signum != signal.SIGINT or chat is None:
            interrupted = signum

    handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)}
    try:
        address = f"unix://{endpoint}"
        existing = socket_identity(endpoint)
        if not listener_ready(endpoint):
            remove_socket(endpoint, existing)
            with log_path.open("ab") as log:
                server = subprocess.Popen([codex, "app-server", "--listen", address], cwd=workspace,
                                          stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                          start_new_session=True)
            deadline = time.monotonic() + startup_timeout
            while not interrupted:
                if server.poll() is not None:
                    raise RuntimeError(f"Codex App Server exited before it was ready. See {log_path}")
                owned_socket = socket_identity(endpoint)
                if owned_socket is not None and listener_ready(endpoint):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Codex App Server startup timed out. See {log_path}")
                time.sleep(0.05)

        if interrupted:
            return 128 + interrupted
        command = ([codex, "resume", "--remote", address, thread] if thread else
                   [codex, "--remote", address])
        chat = subprocess.Popen(command, cwd=workspace)
        while not interrupted:
            try:
                result = chat.wait(timeout=0.25)
                return result if result >= 0 else 128 - result
            except subprocess.TimeoutExpired:
                if server is not None and server.poll() is not None:
                    raise RuntimeError(f"Codex App Server stopped during the chat. See {log_path}")
        return 128 + interrupted
    finally:
        try:
            stop_process(chat)
        finally:
            try:
                stop_process(server, group=True)
                remove_socket(endpoint, owned_socket)
            finally:
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)
