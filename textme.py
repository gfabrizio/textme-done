"""Local Telegram bridge for the textme-done Codex and Claude Code plugins."""

import argparse
import concurrent.futures
import fcntl
import getpass
import json
import os
from pathlib import Path
import queue
import re
import secrets
import socketserver
import subprocess
import threading
import time
import urllib.request
import uuid
from typing import NamedTuple
import sys

# Isolated mode (-I) omits the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_channel  # noqa: E402

HOME = Path.home() / ".textme-done"
SOCKET = HOME / "bot.sock"
TTL = 8 * 3600
WAIT = 120


class Telegram:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.offset = None

    def call(self, method, **args):
        req = urllib.request.Request(
            self.base + method,
            json.dumps(args).encode(),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(
            req, timeout=35 if method == "getUpdates" else 10
        ) as r:
            data = json.load(r)
        if not data["ok"]:
            raise ValueError("Telegram rejected the request")
        return data["result"]

    def messages(self):
        delay = 1
        while True:
            try:
                updates = self.call(
                    "getUpdates",
                    timeout=25,
                    offset=self.offset,
                    allowed_updates=["message"],
                )
                delay = 1
            except Exception:
                print(
                    "Polling failed. Check the connection, bot token, and other bot instances.",
                    flush=True,
                )
                time.sleep(delay)
                delay = min(30, delay * 2)
                continue
            for update in updates:
                self.offset = update["update_id"] + 1
                msg = update.get("message", {})
                chat = msg.get("chat", {})
                if (
                    chat.get("type") == "private"
                    and chat.get("id")
                    and chat["id"] == msg.get("from", {}).get("id")
                    and msg.get("text")
                    and time.time() - msg.get("date", 0) < 300
                ):
                    yield msg


def pair(api, username):
    code = secrets.token_hex(12)
    print(
        f"Open this link in Telegram and tap Start to pair: https://t.me/{username}?start={code}"
    )
    for msg in api.messages():
        if msg["text"] == "/start " + code:
            return msg["chat"]["id"]


def enqueue(session, text):
    subprocess.run(
        ["codex", "queue", "--thread", session, f"--message={text}"],
        check=True,
        timeout=15,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def safe_display(text):
    return "".join(c if c.isprintable() or c == "\n" else repr(c)[1:-1] for c in text)


class Target(NamedTuple):
    provider: str
    session: str
    channel: str | None = None

    @property
    def header(self):
        return f"[{self.provider} - {self.session[:8]}]\n"


class Bridge:
    def __init__(self, api, owner, root, approvals=False, mirror=False):
        self.api, self.owner, self.root = api, owner, root
        self.approvals, self.mirror = approvals, mirror
        self.routes = {}
        self.lock = threading.Lock()
        self.outbox = concurrent.futures.ThreadPoolExecutor(max_workers=1)

    def send(self, text, target=None, pending=None):
        try:
            for i in range(0, len(text), 3500):
                sent = self.api.call(
                    "sendMessage",
                    chat_id=self.owner,
                    text=(target.header if target else "") + text[i : i + 3500],
                    link_preview_options={"is_disabled": True},
                )
                if target:
                    with self.lock:
                        now = time.monotonic()
                        self.routes = {
                            k: v for k, v in self.routes.items() if v[0] > now
                        }
                        expiry = pending[0] if pending else now + TTL
                        self.routes[sent["message_id"]] = (expiry, target, pending)
        except Exception:
            print("Failed to send a Telegram notification.", flush=True)
            if pending:
                pending[1].put(None)

    def event(self, e):
        if e.get("agent_id") or Path(e["cwd"]).resolve() != self.root:
            return {}
        session = str(uuid.UUID(e["session_id"]))
        kind = e["hook_event_name"]
        provider = e.get("provider", "Codex")
        if provider not in ("Codex", "Claude"):
            return {}
        target = Target(provider, session, e.get("channel"))
        if kind == "SessionEnd":
            with self.lock:
                self.routes = {k: v for k, v in self.routes.items() if v[1] != target}
            return {}
        if kind == "SessionStart":
            return {
                "hookSpecificOutput": {
                    "hookEventName": kind,
                    "additionalContext": "When you need the user to make a choice, end your response with a plain text question "
                    "so they can reply via Telegram. "
                    "If you created a pull request, include its URL in your final response.",
                }
            }
        if kind == "PermissionRequest":
            detail = json.dumps(e.get("tool_input"), ensure_ascii=False, indent=2)
            notice = "🔐 Approval requested · " + e["tool_name"] + "\n" + detail
            if provider == "Claude" and e["tool_name"] in (
                "AskUserQuestion",
                "ExitPlanMode",
            ):
                self.outbox.submit(
                    self.send, "💬 Input required in Claude Code\n" + detail, target
                )
                return {}
            if self.approvals and len(notice) < 3200 and safe_display(notice) == notice:
                answers = queue.Queue()
                deadline = time.monotonic() + WAIT
                self.outbox.submit(
                    self.send,
                    notice + "\nReply to this message within "
                    "2 minutes with /approve or /deny. Your decision applies only to this action.",
                    target,
                    (deadline, answers),
                )
                try:
                    decision = answers.get(timeout=WAIT)
                except queue.Empty:
                    return {}
                if decision and time.monotonic() < deadline:
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": kind,
                            "decision": {"behavior": decision},
                        }
                    }
                return {}
            self.outbox.submit(
                self.send,
                safe_display(notice[:3100])
                + ("…" if len(notice) > 3100 else "")
                + "\nReview this request in the terminal.",
                target,
            )
            return {}
        if kind == "UserPromptSubmit" and self.mirror:
            body = "👤 You\n" + e["prompt"]
        elif kind == "Stop":
            answer = (e.get("last_assistant_message") or "").strip()
            body = (
                (
                    "❓ Waiting for your input"
                    if answer.endswith("?")
                    else "✅ Turn complete"
                )
                + "\n"
                + answer
            )
        elif kind == "Notification":
            body = "💬 Check the terminal\n" + (e.get("message") or "")
        elif kind == "StopFailure":
            body = "⚠️ Turn failed\n" + (
                e.get("error_details") or e.get("last_assistant_message") or ""
            )
        elif kind == "Interrupt":
            body = "⏸ Turn interrupted"
        elif kind == "PreToolUse":
            body = (
                f"💬 {provider} needs your input · check the terminal\n"
                + json.dumps(e.get("tool_input"), ensure_ascii=False)
            )
        else:
            return {}
        self.outbox.submit(self.send, body, target)
        return {}

    def receive(self, msg):
        if msg["chat"]["id"] != self.owner or msg["from"]["id"] != self.owner:
            return
        reply = msg.get("reply_to_message", {}).get("message_id")
        text = msg["text"].strip()
        with self.lock:
            route = self.routes.get(reply)
            if not route or route[0] <= time.monotonic():
                return (
                    "Use Reply on a recent notification from the current bot session."
                )
            _, target, pending = route
            header = target.header
            if pending:
                choice = {"/approve": "allow", "/deny": "deny"}.get(text)
                if not choice:
                    return (
                        header + "Reply to the original request with /approve or /deny."
                    )
                del self.routes[reply]
                pending[1].put(choice)
                return (
                    header
                    + f"Decision received. Check {target.provider} for the result."
                )
        if not text or text.startswith("/") or "\x00" in text:
            return header + "Reply with plain text."
        if target.provider == "Claude":
            if not target.channel:
                return (
                    header
                    + "Start Claude Code with claude_channel.py to enable replies."
                )
            try:
                claude_channel.deliver(target.channel, target.session, text)
            except (ValueError, OSError):
                return (
                    header + "Claude channel unavailable. Check the original session."
                )
            status = "Sent to the Claude channel."
        else:
            try:
                enqueue(target.session, text)
            except (OSError, subprocess.SubprocessError):
                return (
                    header
                    + "Could not confirm delivery. Check the Codex queue in your terminal."
                )
            status = "Queued in Codex."
        print(f"Telegram {header.strip()} {safe_display(text)}", flush=True)
        return header + status


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            event = json.loads(self.rfile.readline(2_000_000))
            result = self.server.bridge.event(event)
            self.wfile.write(json.dumps(result).encode() + b"\n")
        except (ValueError, KeyError, TypeError, OSError):
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "project", type=Path, help="Codex or Claude Code working directory"
    )
    parser.add_argument(
        "--approvals", action="store_true", help="Allow approval decisions via Telegram"
    )
    parser.add_argument(
        "--mirror", action="store_true", help="Mirror your prompts to Telegram"
    )
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    if not root.is_dir():
        parser.error("Specify a directory")
    os.umask(0o077)
    HOME.mkdir(mode=0o700, exist_ok=True)
    HOME.chmod(0o700)
    lock = (HOME / "lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("Another bot instance is already running.")
    token = os.environ.pop("TELEGRAM_BOT_TOKEN", "") or getpass.getpass(
        "BotFather token: "
    )
    if not re.fullmatch(r"[0-9]+:[\w-]+", token):
        parser.error("Invalid token")
    api = Telegram(token)
    try:
        bot = api.call("getMe")
        if api.call("getWebhookInfo").get("url"):
            parser.error("This bot has an active webhook. Use a dedicated bot.")
    except Exception:
        parser.error("Could not verify the bot. Check your connection and token.")
    identity = HOME / str(bot["id"])
    if not identity.exists():
        identity.write_text(str(pair(api, bot["username"])))
    owner = int(identity.read_text())
    bridge = Bridge(api, owner, root, args.approvals, args.mirror)
    SOCKET.unlink(missing_ok=True)
    with Server(str(SOCKET), Handler) as server:
        server.bridge = bridge
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(
            f"@{bot['username']} listening for events in {root}. Press Ctrl+C to stop."
        )
        try:
            for msg in api.messages():
                status = bridge.receive(msg)
                if status:
                    bridge.outbox.submit(bridge.send, status)
        finally:
            server.shutdown()
            SOCKET.unlink(missing_ok=True)
            bridge.outbox.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
