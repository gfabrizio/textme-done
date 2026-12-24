from concurrent.futures import ThreadPoolExecutor
import json
import os
import select
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

import claude_channel
from textme import Bridge, Handler, Server, Telegram

HOOK = Path(__file__).parent / "plugins/textme-done/hook.py"


class Launcher(unittest.TestCase):
    @patch("claude_channel.os.execvp")
    @patch("claude_channel.shutil.which", return_value="/example/claude")
    def test_executable(self, which, execute):
        for command in ("claude", "/my apps/example-alias"):
            options = [] if command == "claude" else ["--claude-cmd", command]
            with (
                patch.object(sys, "argv", ["launcher", *options, "--resume", "abc"]),
                patch.dict(os.environ),
            ):
                claude_channel.launch()
            binary, args = execute.call_args.args
            self.assertEqual(binary, command)
            self.assertEqual(args[0], command)
            self.assertEqual(args[-2:], ["--resume", "abc"])
            self.assertNotIn("--claude-cmd", args)

    def test_shell_alias(self):
        with tempfile.TemporaryDirectory() as home:
            Path(home, ".bashrc").write_text(
                r"""alias example-alias='printf "%s\n"'""" + "\n"
            )
            script = Path(claude_channel.__file__)
            prompt = 'keep "$(echo test)" literal'
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(script),
                    "--claude-cmd",
                    "example-alias",
                    prompt,
                ],
                env=dict(
                    os.environ, HOME=home, SHELL="/bin/bash", PATH="/usr/bin:/bin"
                ),
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            self.assertIn("--plugin-dir", result.stdout.splitlines())
            self.assertEqual(result.stdout.splitlines()[-1], prompt)


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        data = self.root / ".textme-done"
        data.mkdir()
        self.api = Mock()
        self.api.call.side_effect = lambda *a, **k: {
            "message_id": self.api.call.call_count
        }
        self.bridge = Bridge(self.api, 123, self.root)
        self.addCleanup(self.bridge.outbox.shutdown)
        self.server = Server(str(data / "bot.sock"), Handler)
        self.server.bridge = self.bridge
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.session = str(uuid.uuid4())

    def hook(self, kind, claude=False, channel="", **kw):
        event = dict(session_id=self.session, cwd=str(self.root), hook_event_name=kind)
        event.update(kw)
        p = subprocess.run(
            [sys.executable, "-I", str(HOOK), *(["claude"] if claude else [])],
            input=json.dumps(event),
            capture_output=True,
            env=dict(os.environ, HOME=str(self.root), TEXTME_CLAUDE_CHANNEL=channel),
            check=True,
            timeout=4,
            text=True,
        )
        self.bridge.outbox.submit(lambda: None).result(timeout=2)
        return json.loads(p.stdout or "{}")

    def reply(self, message_id, text, user=123):
        return self.bridge.receive(
            {
                "from": {"id": user},
                "chat": {"id": user},
                "reply_to_message": {"message_id": message_id},
                "text": text,
            }
        )

    @patch("textme.enqueue")
    def test_session_routing(self, enqueue):
        url = "https://github.com/example/repo/pull/2"
        self.hook("Stop", last_assistant_message="PR " + url)
        self.assertIn(url, self.api.call.call_args.kwargs["text"])
        self.hook(
            "Stop", session_id=str(uuid.uuid4()), last_assistant_message="Which option?"
        )
        self.reply(1, "unauthorized", 666)
        self.reply(99, "missing context")
        self.reply(1, "/approve")
        enqueue.assert_not_called()
        self.reply(1, "Go ahead")
        enqueue.assert_called_once_with(self.session, "Go ahead")

    def test_scope(self):
        self.hook("Stop", cwd="/")
        self.hook("UserPromptSubmit", prompt="private")
        self.api.call.assert_not_called()
        self.bridge.mirror = True
        self.hook("UserPromptSubmit", prompt="hello")
        self.assertIn("hello", self.api.call.call_args.kwargs["text"])

    def test_terminal_default(self):
        self.assertEqual(self.hook("PermissionRequest", tool_name="Bash"), {})
        self.assertIn("terminal", self.api.call.call_args.kwargs["text"])

    def test_remote_decisions(self):
        self.bridge.approvals = True
        for i, action in enumerate(["allow", "deny"], 1):
            with ThreadPoolExecutor(max_workers=1) as worker:
                task = worker.submit(
                    self.hook,
                    "PermissionRequest",
                    claude=i == 2,
                    tool_name="Bash",
                    tool_input={"command": "pwd"},
                )
                for _ in range(200):
                    if i in self.bridge.routes:
                        break
                    threading.Event().wait(0.01)
                self.reply(i, "/approve", 999)
                self.reply(i, "/approve" if i == 1 else "/deny")
                result = task.result()["hookSpecificOutput"]
                self.assertEqual(result["decision"]["behavior"], action)
                self.assertNotIn(i, self.bridge.routes)

    @patch("textme.WAIT", 0.05)
    def test_expiry(self):
        self.bridge.approvals = True
        self.assertEqual(self.hook("PermissionRequest", tool_name="Bash"), {})
        self.assertIn("recent", self.reply(1, "/approve"))

    def test_offline(self):
        (self.root / ".textme-done/bot.sock").unlink()
        self.assertEqual(self.hook("PermissionRequest", tool_name="Bash"), {})

    def test_poll_filter(self):
        api = Telegram("fake")
        msg = dict(chat=dict(type="private", id=123), text="ok", date=1000)
        msg["from"] = {"id": 123}
        updates = [dict(msg, chat=dict(type="group", id=123)), dict(msg, date=0), msg]
        api.call = Mock(
            return_value=[dict(message=m, update_id=i) for i, m in enumerate(updates)]
        )
        with patch("textme.time.time", return_value=1000):
            self.assertEqual(next(api.messages()), msg)
        self.assertEqual(api.offset, 3)

    @patch("textme.enqueue")
    def test_providers_and_chunks(self, enqueue):
        self.hook("Stop", last_assistant_message="hello")
        self.hook("Stop", claude=True, last_assistant_message="a" * 4000)
        messages = [call.kwargs["text"] for call in self.api.call.call_args_list]
        self.assertEqual(len(messages), 3)
        self.assertTrue(messages[0].startswith(f"[Codex - {self.session[:8]}]\n"))
        for message in messages[1:]:
            self.assertTrue(message.startswith(f"[Claude - {self.session[:8]}]\n"))
        self.assertIn("claude_channel.py", self.reply(2, "hello"))
        self.hook("SessionEnd", claude=True)
        self.assertIn("recent", self.reply(3, "hello"))
        self.reply(1, "hello")
        enqueue.assert_called_once_with(self.session, "hello")

    def test_claude_forms_stay_local(self):
        self.bridge.approvals = True
        self.hook(
            "PermissionRequest",
            claude=True,
            tool_name="AskUserQuestion",
            tool_input={"questions": ["Which color?"]},
        )
        notice = self.api.call.call_args.kwargs["text"]
        self.assertIn("Which color?", notice)
        self.assertNotIn("/approve", notice)
        self.hook("Notification", claude=True, message="Open form")
        self.assertIn("Open form", self.api.call.call_args.kwargs["text"])
        self.hook("StopFailure", claude=True, error_details="Rate limit")
        self.assertIn("Rate limit", self.api.call.call_args.kwargs["text"])

    @patch("textme.enqueue")
    def test_claude_channel(self, enqueue):
        channel = "ab" * 12
        env = dict(
            os.environ,
            HOME=str(self.root),
            CLAUDE_CODE_SESSION_ID=self.session,
            TEXTME_CLAUDE_CHANNEL=channel,
        )
        script = Path(__file__).with_name("claude_channel.py")
        with subprocess.Popen(
            [sys.executable, "-I", str(script), "--serve"],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as proc:

            def read():
                self.assertTrue(select.select([proc.stdout], [], [], 4)[0])
                return json.loads(proc.stdout.readline())

            init = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            }
            print(json.dumps(init), file=proc.stdin, flush=True)
            self.assertIn(
                "claude/channel", read()["result"]["capabilities"]["experimental"]
            )
            print(
                '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                file=proc.stdin,
                flush=True,
            )
            self.hook(
                "Stop", claude=True, channel=channel, last_assistant_message="Color?"
            )
            self.hook(
                "Stop", claude=True, channel=channel, session_id=str(uuid.uuid4())
            )
            with patch("pathlib.Path.home", return_value=self.root):
                self.assertIn("unavailable", self.reply(2, "wrong session"))
                self.assertIn("Sent to the Claude channel", self.reply(1, "Blue"))
            event = read()
            self.assertEqual(event["method"], "notifications/claude/channel")
            self.assertEqual(event["params"], {"content": "Blue"})
            enqueue.assert_not_called()
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=4), 0)
