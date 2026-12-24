"""Forward selected CLI hook fields to the local process. Offline means no decision."""

import json
import os
import socket
import sys
from pathlib import Path

SOCKET = Path.home() / ".textme-done" / "bot.sock"


def main():
    event = json.load(sys.stdin)
    fields = (
        "session_id",
        "cwd",
        "hook_event_name",
        "prompt",
        "last_assistant_message",
        "tool_name",
        "tool_input",
        "agent_id",
        "message",
        "error_details",
    )
    data = {k: event[k] for k in fields if k in event}
    if sys.argv[1:] == ["claude"]:
        data["provider"] = "Claude"
        data["channel"] = os.getenv("TEXTME_CLAUDE_CHANNEL")
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(1)
        conn.connect(str(SOCKET))
        conn.sendall((json.dumps(data) + "\n").encode())
        if event["hook_event_name"] == "PermissionRequest":
            conn.settimeout(128)
        line = conn.makefile("rb").readline(4096)
        if line:
            print(json.dumps(json.loads(line)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError):
        pass
