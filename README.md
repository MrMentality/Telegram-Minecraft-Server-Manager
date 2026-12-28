<div align="center">

# 🎮 Telegram Minecraft Server Manager

**Your Minecraft servers. One Telegram bot.**

![Linux](https://img.shields.io/badge/Linux-Local%20%26%20SSH-FCC624?style=flat-square&logo=linux&logoColor=black)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-aiogram%203.x-26A5E4?style=flat-square&logo=telegram&logoColor=white)
[![CI](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/GitHub-Releases-24292F?style=flat-square&logo=github)](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/releases)
[![MMSManager](https://img.shields.io/badge/MMSManager-External%20API%20v1-4F8BFF?style=flat-square)](https://github.com/MrMentality/MMSManager)

[Русская версия](README_RU.md) · [Standalone guide](docs/STANDALONE.md) · [MMSManager guide](docs/MMSMANAGER.md) · [Changelog](CHANGELOG.md)

</div>

A self-hosted Telegram manager for private Linux Minecraft servers. Run it independently on local/SSH servers, or connect it to [MMSManager](https://github.com/MrMentality/MMSManager) so that Telegram and the WebUI control the same game nodes through one authoritative manager.

## Two modes, one familiar interface

| | Standalone (default) | MMSManager connected |
| --- | --- | --- |
| **Controller** | Bot directly owns local/SSH processes | MMSManager controller and enrolled Agents |
| ▶️ Lifecycle | Start / stop / restart | Start / stop / restart |
| 📊 Status | PID, uptime, process RAM, players; host info | Node/server status; fresh CPU, RAM, player count and uptime |
| 💻 Console & logs | RCON, launch logs, event history | Live console, commands and session logs |
| 👥 Players | Online players via RCON | Player lists, access lists and permitted moderation |
| 🧩 Mods / plugins | List, upload, delete, enable/disable | In MMSManager WebUI |
| 💾 Backups / world recovery | ZIP archives, safe offline restoration | In MMSManager WebUI |
| ⏱ Automation | Auto-stop, offline scheduled backups, retention | In MMSManager WebUI |
| 🔐 Access | `OWNER_IDS` and per-server `users.json` permissions | Live MMSManager user permissions intersected with app scopes |

Choose exactly one backend per bot. Minecraft itself does not need a systemd unit in standalone mode; the included unit supervises only the bot. Connected mode does not start local Java processes, RCON, SSH, standalone schedulers or the bot's old inbound Control API.

### v3.1.0 — MMSManager Integration Update

The connected mode uses the familiar Telegram **Nodes → Servers → server card** flow. It adds a real Status page, a state-aware Management submenu, inline Console / Players / Logs controls, one-use confirmations, command receipts and navigation. Only actions available to the linked account are presented. Missing measurements stay unknown; unavailable nodes are never reported as stopped.

No existing standalone configuration needs to change. See [release notes](docs/releases/v3.1.0.md) for scope and upgrade guidance.

## Quick start

Requirements: Linux, Python **3.11+**, a Telegram bot token, and either independently managed Minecraft installations (standalone) or a compatible MMSManager panel with External API v1 and enrolled game nodes.

```bash
git clone https://github.com/MrMentality/Telegram-Minecraft-Server-Manager.git
cd Telegram-Minecraft-Server-Manager
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp -n .env.example .env
chmod 600 .env
```

### Option A — Standalone (Local / SSH)

Set in `.env`:

```dotenv
MANAGER_BACKEND=standalone
BOT_TOKEN=replace_with_bot_token
OWNER_IDS=123456789
MINECRAFT_SERVERS_FILE=./servers.json
```

Register an existing Minecraft installation and configure access using the included wizards.

```bash
.venv/bin/python scripts/manage_servers.py
.venv/bin/python scripts/manage_users.py
.venv/bin/python main.py
```

Use `/start` in your bot's chat. Minecraft stays in the foreground of its launch script; the wizard can configure RCON and local/SSH server settings. The bot can supervise processes across restarts without a Minecraft systemd service. SSH uses an authenticated, verified host key with a restricted non-root account.

See the [complete standalone setup guide](docs/STANDALONE.md) for SSH, server profiles, permission presets, scheduling, recovery and systemd.

### Option B — MMSManager (connected)

1. Install a compatible [MMSManager](https://github.com/MrMentality/MMSManager) panel and enroll a game node. The panel must support External API v1; older panels without **Applications & integrations** cannot connect.
2. As a panel administrator, open **Settings → Applications & integrations → Register application**, select **Telegram**, restrict the allowed operations and servers, then copy the one-time app token.
3. Set in the bot's private `.env`:

   ```dotenv
   MANAGER_BACKEND=mmsmanager
   BOT_TOKEN=replace_with_bot_token
   MMSMANAGER_URL=https://your-panel.example
   MMSMANAGER_APP_TOKEN=replace_with_external_application_token
   ```

4. Start with `.venv/bin/python main.py`. In MMSManager, sign in as the account to link and open **Settings → Applications & integrations → My connections**. Choose the Telegram app and obtain a one-time pairing code.
5. In a **private** conversation with the bot, send `/link <code>`, then `/start`. The code is valid for five minutes and one use.

Use HTTPS for remote panels; plain HTTP is accepted only on literal loopback on the same host. The remote connection verifies the certificate and hostname. The private link database persists across bot restarts. A bot token must have only one polling process.

**Never run the old standalone manager and MMSManager against the same running Minecraft process.** Move existing servers deliberately while stopped, after making backups. Switching the bot backend does not migrate files, take over running processes or turn standalone owner IDs into panel-admin permissions.

[Full connection, CA, user pairing, token rotation and recovery guide](docs/MMSMANAGER.md).

## Architecture

```mermaid
flowchart TD
    TG[Telegram private chat] --> BOT[Telegram manager]
    BOT --> MODE{Selected backend}
    MODE -->|Standalone| LOCAL[Local process / SSH services]
    LOCAL --> GAME1[Independently managed Minecraft]
    MODE -->|MMSManager| EXT[Scoped External API v1]
    WEB[MMSManager WebUI] --> PANEL[MMSManager controller]
    EXT --> PANEL
    PANEL --> AGENT[Enrolled game nodes]
    AGENT --> GAME2[Managed Minecraft]
```

In connected mode, both the app token and per-user link are verified; the panel rechecks resource grants and process generation on each operation. Buttons carry short, actor/message-bound one-use IDs. Commands have idempotent receipts, not an automatic retry when the outcome is uncertain. Credential rotation and unlinking are controlled by the panel.

## Documentation & support

| Guide | Languages |
| --- | --- |
| Standalone setup, local/SSH and recovery | [EN](docs/STANDALONE.md) · [RU](docs/STANDALONE_RU.md) |
| MMSManager integration and pairing | [EN](docs/MMSMANAGER.md) · [RU](docs/MMSMANAGER_RU.md) |
| Standalone inbound HTTP Control API | [API reference](docs/CONTROL_API.md) |
| Upgrade information | [v3.1.0 notes](docs/releases/v3.1.0.md) · [All releases](docs/releases/README.md) · [Changelog](CHANGELOG.md) |
| Bugs or ideas | [GitHub Issues](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/issues) |

For a supervised installation, see the [systemd example](deploy/systemd/telegram-minecraft-server-manager.service). Keep tokens, pairing state, RCON passwords and SSH keys out of Git. Do not expose a trusted private bot to unknown users.

Run the tests without a live Telegram token:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Developed by [MrMentality](https://github.com/MrMentality) · Companion project: [MMSManager](https://github.com/MrMentality/MMSManager)
