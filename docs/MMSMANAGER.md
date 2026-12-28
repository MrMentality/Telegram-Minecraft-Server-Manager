# Optional MMSManager integration (external API v1)

The default backend remains the existing Local/SSH manager. Connected mode is a separate Telegram presentation layer for the MMSManager Node-first panel, **not** a second process manager.

## Install / switch safely

1. Install a compatible [MMSManager](https://github.com/MrMentality/MMSManager) build with its external-applications API v1. Keep the existing Agent/Supervisor configuration. Do not copy game folders, credentials, or SSH/RCON settings into the Telegram project. A modern connected Agent is required for live players, console and session logs.
2. As a panel administrator, open **Settings → Applications & integrations → Register application**, register an external application of type Telegram, restrict its operation scopes and resources, and copy its application token once. Do not give the bot an admin password, session cookie, Agent enrollment token or RCON password.
3. Install bot requirements exactly as for standalone mode (Python 3.11+):

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

4. In the bot's private local `.env` set:

   ```dotenv
   MANAGER_BACKEND=mmsmanager
   BOT_TOKEN=replace_with_bot_token
   MMSMANAGER_URL=https://your-panel.example
   MMSMANAGER_APP_TOKEN=replace_with_external_application_token
   MMSMANAGER_STATE_DIR=.mmsmanager
   ```

   Use an HTTPS origin without a path. HTTP is accepted only for literal loopback on the same host (`http://127.0.0.1:4174` or `http://[::1]:4174`). TLS certificates and hostnames are verified; for a private CA, `MMSMANAGER_CA_FILE=/absolute/path/to/ca.pem` is optional. No insecure TLS switch or automatic redirect exists. Protect `.env` (0600) and the dedicated state directory (0700); keep the token out of Git and chat. The linked-account token database is private (0600). A single polling process must own this Telegram bot token.

5. Stop the old Telegram bot before switching backend. Existing standalone Minecraft processes may survive bot shutdown (`KillMode=process`). **Do not start/import the same running process through MMSManager.** Complete a separate safe server migration first: stop via its original controller, back up worlds, import/adopt stopped servers through the MMSManager flow, then verify names/permissions. No migration or process takeover happens automatically.
6. Start the bot: `.venv/bin/python main.py` or restart the existing Telegram bot systemd unit. Existing standalone configuration is not read/used by connected mode; its Control API, SSH/RCON, process manager, log followers and automatic backup/stop schedulers are not loaded.

## Users

In the MMSManager WebUI sign in as the account to link, open **Settings → Applications & integrations → My connections**, select the Telegram application, generate a one-time application pairing code, and privately message your Telegram bot:

```text
/link <code>
/start
```

The code is valid for five minutes and one use. It should not be shared. The bot tries to delete the code message and does not echo it. `/start` displays only permitted nodes and their servers. `/unlink` removes the panel binding and local link token; `/cancel` discards pending menus/confirmation/input. A lost token database or consumed-but-lost pairing response requires unlinking in the WebUI and creating a fresh code. The original `OWNER_IDS`, `ADMIN_IDS` and `users.json` do not confer panel privileges. Disconnect/revoke links and rotate the application token from the panel if compromised.

If the application is disabled, deleted, or its key rotated, an administrator must restore it or replace `MMSMANAGER_APP_TOKEN` in the private `.env` and restart the bot. An explicit `/unlink` (or the recovery button) can remove the local link even when the application key is rejected; panel-side revocation is then unconfirmed. Revoke any surviving old link in the panel and create a fresh code. A temporarily disabled application does not silently discard local links.

The private Telegram UI follows the standalone layout: **Nodes → Servers → server card**. The card keeps Status, Management, paired utilities (Console, Players, Logs), Refresh and back/navigation buttons. The Management submenu offers only actions permitted by the current process state. Status shows fresh authorized measurements, and no-controls states or missing measurements are explicit. Unsupported features are not presented as working buttons.

## Available operations

- Nodes, servers, online/unavailable state, actual server lifecycle (start/stop/restart).
- Server statistics including CPU, RAM, player count and uptime. Missing/stale measurements are visibly unavailable, never invented as zero.
- Live players, access lists and permitted player commands; console reads/commands; separate session log pages. Long individual log lines are previewed; complete logs stay in the WebUI.
- Explicit confirmation for each mutation. A queued/received command is not claimed successful; receipt can be checked in Telegram. Unverified or unknown commands are never resent automatically. Console delivery means a line was written to stdin, not necessarily that the game executed it.

Every request requires the application's live token, the user's live link and panel permissions (intersection with app policy); each command is bound to the current process generation and a fresh idempotency key. Telegram groups are ignored. Menus are temporary and actor/message-bound. The bot has no host filesystem access through this mode. If an operation is unsupported or an Agent/panel is offline, the bot reports unavailable: **no fallback to local/SSH operation**.

World transfer, mod/plugin uploads, backups, schedules, notifications and full configuration editing are not implemented in external API v1. They remain managed by MMSManager WebUI; existing standalone mode retains its original features and can still be selected deliberately for independently controlled servers.

## Restore standalone

Stop this bot process, set `MANAGER_BACKEND=standalone`, and restart. Use only independently configured local/SSH servers that MMSManager does not control. No server, original config, world or backup data has been touched by the backend selection. Revoking the external application in the panel is recommended when retiring the connected bot.

## Test

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Connected-mode tests use synthetic aiogram updates and a local fake HTTP panel. No real Telegram or Minecraft session or credential is required.
