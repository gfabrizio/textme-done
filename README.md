# TextMe Done

[![Tests](https://github.com/gfabrizio/textme-done/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/gfabrizio/textme-done/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![macOS and Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-555)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/gfabrizio)

Get Telegram notifications from **Codex CLI and Claude Code**. Reply from your phone, review permission requests, and follow pull request links in final responses. Both assistants can share one bot in the same project.

```text
[Codex - 018f24ab]
✅ Turn complete
All tests passed.

[Claude - 019cb312]
❓ Waiting for your input
Which branch should I use?
```

The plugins forward events over private Unix sockets to a local Python process. It connects to Telegram using long polling. You need no public server, inbound port, or third-party Python packages.

## Quick start

Use macOS or Linux, Python 3.10+, Telegram, and at least one signed-in assistant. Development used Codex CLI 0.180.0 and Claude Code 2.1.358. Update your CLI if it lacks the commands below.

### 1. Get the bridge

Use [GitHub CLI](https://cli.github.com/) with access to this repository. If you already have a checkout, open it and restart the bridge with the updated code. Existing pairings still work.

```sh
gh repo clone gfabrizio/textme-done
cd textme-done
```

Keep the checkout in place. For the examples below, replace `$HOME/projects/my-app` with the exact directory where you run your assistant.

### 2. Pair your Telegram bot

> [!WARNING]
> **Never share your bot token with anyone.** Anyone with the token can control your Telegram bot, intercept incoming replies, and impersonate the bot. This puts your interactions with Codex and Claude Code at risk, especially when remote approvals are enabled.
>
> Keep the token out of chats, screenshots, and Git. If you expose it, stop the bridge, revoke the token in [@BotFather](https://t.me/BotFather), and restart with a new token. Keep the pairing link private too. The first account to use it can send instructions to your agents.

1. Open [@BotFather](https://t.me/BotFather), send `/newbot`, and follow the prompts. Use a dedicated bot and keep the token private.
2. From the **textme-done checkout**, start the bridge.

   ```sh
   python3 -I textme.py "$HOME/projects/my-app"
   ```

3. Paste the token at the hidden prompt. You can also supply it through `TELEGRAM_BOT_TOKEN` in the bridge process environment.
4. On the first run, open the private terminal link and tap **Start** in Telegram. The first account to send the pairing code gains access. Keep the link private.
5. Leave this terminal running. Press **Ctrl+C** to stop the bridge.

### 3. Connect your assistant

Open another terminal in the **textme-done checkout**. Choose either setup or run each in its own terminal.

#### Claude Code

For **two-way messaging**, run these commands each time you want to start an interactive Claude session with Telegram replies.

```sh
TEXTME_DIR="$PWD"
cd "$HOME/projects/my-app"
python3 -I "$TEXTME_DIR/claude_channel.py"
```

##### Using a shell alias

The launcher runs `claude` by default. To use an alias, replace `<alias-name>` with its name.

```sh
python3 -I "$TEXTME_DIR/claude_channel.py" --claude-cmd "<alias-name>"
```

Define the alias in `~/.zshrc` for Zsh or `~/.bashrc` for Bash. The launcher checks for an executable first, then starts a new interactive shell using `$SHELL` to resolve the alias. Aliases defined only in the current terminal are unavailable to the new shell.

Pass additional Claude options after the alias. Append `--version` to verify the command before starting a session.

##### Verify the Claude connection

1. Review the local plugin and confirm the development channel for `server:textme-done` when prompted. Check `/hooks` for the plugin and `/mcp` for the server.
2. Keep this session open. Replies go to its local MCP channel. The bridge confirms when it writes to the channel. Check the Claude terminal to verify that Claude processed the message.
3. For a saved conversation, append `--resume <session-uuid>` to the launcher command. Restart the launcher after `/clear` or switching conversations. Claude's MCP process keeps its startup session ID, so replies to a different ID are rejected.

The launcher loads the checkout with `--plugin-dir` and registers a temporary stdio server with `--mcp-config`. It uses `--dangerously-load-development-channels server:textme-done` to opt this specific local server into Claude's preview channel feature. Review the code before confirming. [Claude channels](https://code.claude.com/docs/en/channels) require supported Anthropic authentication and may require organization approval. The launcher does not change global settings.

For **notifications and permission decisions only**, skip the channel. From a new terminal in the checkout, run the following instead.

```sh
TEXTME_DIR="$PWD"
cd "$HOME/projects/my-app"
claude --plugin-dir "$TEXTME_DIR"
```

Both modes support `--mirror` and `--approvals` on the **bridge**. Answer native question forms and plan reviews in the Claude terminal.

#### Codex CLI

Install the plugin once from the checkout, then launch Codex in the monitored project.

```sh
codex plugin marketplace add "$PWD"
codex plugin add textme-done@textme-local
cd "$HOME/projects/my-app"
codex
```

Open `/hooks`, review and trust the TextMe Done hooks, then restart Codex in that directory. If you already have the Codex plugin, the updated bridge recognizes its events automatically.

### 4. Test a reply

Ask either assistant to do the following in a session with replies enabled.

> Ask me in plain text which color to use, then wait for my answer.

In Telegram, select **Reply** on the incoming question and send `Blue`. Look for the matching assistant and session ID in the bridge terminal. If both assistants are open, repeat the test with each and check that only the intended session receives your reply.

## Everyday use

Start the bridge each time you want notifications. It watches one exact working directory at a time, including multiple sessions in that directory. Subdirectories and other worktrees require their own selection.

| Option | Behavior |
| --- | --- |
| No flags | Send final responses, interruptions, interaction alerts, and permission notices. Decide permissions in the terminal. |
| `--mirror` | Also forward your prompts to Telegram. |
| `--approvals` | Enable one-time permission decisions in Telegram. |

To enable both options, stop the running bridge and restart it from the checkout.

```sh
python3 -I textme.py "$HOME/projects/my-app" --mirror --approvals
```

**Conversation replies.** Use Telegram's **Reply** on a conversation message. Its assistant name and short session ID identify the destination. Reply links expire after eight hours or when the bridge restarts. Messages starting with `/` are reserved. Codex replies use `codex queue`. Resume a closed Codex conversation with `codex resume`. Claude replies require the original live channel.

**Permission requests.** Review the full action, then reply directly to the original request with `/approve` or `/deny` within two minutes. Each decision applies once. Expired requests, oversized actions, and requests with unsupported control characters fall back to the assistant’s normal approval flow.

**Turn notifications.** A completed turn can still require follow-up. Answers ending in a question mark are highlighted. The plugin asks the assistant to include any pull request URL in its final answer. It forwards that answer without querying GitHub. Native blocking forms may still require terminal input. Intermediate output and shell logs are not streamed.

## Privacy and troubleshooting

- **Sensitive content.** Telegram receives the messages, including tool arguments and potentially secrets. The bridge does not redact them. Only use it in trusted projects. Anyone controlling your paired account can send instructions to either assistant and, with `--approvals`, authorize actions.
- **No notifications.** Confirm the computer is awake, the bridge is online, the working directories match, and the hooks are trusted in `/hooks`. For Claude, verify the checkout path and channel confirmation. For Codex, check `codex plugin list -m textme-local --json`. Failed outgoing notices are not replayed.
- **Polling errors.** Use a bot with no active webhook or competing polling process. Only one local bridge can run at a time. Group messages and incoming updates older than five minutes are ignored.
- **Pair another account.** Stop the bridge, move the numeric file for your bot out of `~/.textme-done/`, and restart. This file stores the paired Telegram user ID. The bridge does not save the token. The socket in this directory is accessible to other processes running as your OS user.

## Development

Run the same checks as CI from the repository root.

```sh
python3 -m unittest -v
python3 -m pip install ruff==0.14.14
ruff check .
ruff format --check .
```

Tests run the hooks and Claude channel in subprocesses over a temporary Unix socket with mocked Telegram and Codex queue calls. No token or live session is required.

See [Claude hooks](https://code.claude.com/docs/en/hooks), [Claude channels](https://code.claude.com/docs/en/channels-reference), [Codex hooks](https://developers.openai.com/codex/hooks), and the [Telegram Bot API](https://core.telegram.org/bots/api#getupdates) for protocol details.

## License

[MIT](LICENSE) © 2026 Guilherme Fabrizio
