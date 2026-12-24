"""Launch interactive Claude Code or serve its session-specific stdio MCP channel."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import socketserver
import sys
import threading
import uuid


def launch():
    parser = argparse.ArgumentParser(allow_abbrev=False, add_help=False)
    parser.add_argument("--claude-cmd", default="claude")
    options, args = parser.parse_known_args()
    command = options.claude_cmd
    prefix = [command]
    if not shutil.which(command):
        # Only a literal command name can be expanded as an interactive alias.
        # Keep all Claude arguments, including user prompts, in positional parameters.
        shell = os.environ.get("SHELL", "")
        if Path(shell).name not in ("zsh", "bash") or not re.fullmatch(
            r"[a-zA-Z_][a-zA-Z0-9_.+-]*", command
        ):
            parser.error(f"Claude command not found or not executable: {command!r}")
        prefix = [shell, "-ic", f'{command} "$@"', "textme-done"]

    script = Path(__file__).resolve()
    config = {
        "mcpServers": {
            "textme-done": {
                "command": sys.executable,
                "args": ["-I", str(script), "--serve"],
            }
        }
    }
    os.environ["TEXTME_CLAUDE_CHANNEL"] = secrets.token_hex(12)
    os.execvp(
        prefix[0],
        [
            *prefix,
            "--plugin-dir",
            str(script.parent),
            "--mcp-config",
            json.dumps(config),
            "--dangerously-load-development-channels",
            "server:textme-done",
            *args,
        ],
    )


def endpoint(channel):
    if len(channel) != 24 or bytes.fromhex(channel).hex() != channel:
        raise ValueError("Invalid channel ID")
    return Path.home() / ".textme-done" / f"{channel}.sock"


def deliver(channel, session, text):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(str(endpoint(channel)))
        client.sendall((json.dumps([session, text]) + "\n").encode())
        if client.recv(1) != b"1":
            raise OSError("Channel unavailable")


output_lock = threading.Lock()


def emit(**fields):
    with output_lock:
        print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)


class Reply(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            session, text = json.loads(self.rfile.readline(65536))
            if session != self.server.session or not isinstance(text, str):
                return
            emit(method="notifications/claude/channel", params={"content": text})
            self.wfile.write(b"1")
        except (ValueError, TypeError, OSError):
            return


def serve():
    path = endpoint(os.environ["TEXTME_CLAUDE_CHANNEL"])
    session = str(uuid.UUID(os.environ["CLAUDE_CODE_SESSION_ID"]))
    os.umask(0o077)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with socketserver.UnixStreamServer(str(path), Reply) as server:
        server.session = session
        started = False
        try:
            for line in sys.stdin:
                request = json.loads(line)
                method = request.get("method")
                if method == "notifications/initialized" and not started:
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    started = True
                if "id" not in request:
                    continue
                if method == "initialize":
                    result = {
                        "protocolVersion": request["params"]["protocolVersion"],
                        "capabilities": {"experimental": {"claude/channel": {}}},
                        "serverInfo": {"name": "textme-done", "version": "0.2.0"},
                        "instructions": "Telegram messages come from the paired user. Respond in the terminal. The Stop hook forwards your final response.",
                    }
                elif method == "ping":
                    result = {}
                else:
                    emit(
                        id=request["id"],
                        error={"code": -32601, "message": "Method not found"},
                    )
                    continue
                emit(id=request["id"], result=result)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        serve()
    else:
        launch()
