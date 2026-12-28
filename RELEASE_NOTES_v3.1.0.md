# Telegram Minecraft Server Manager v3.1.0

## MMSManager Integration Update

Control the same game nodes from Telegram and [MMSManager WebUI](https://github.com/MrMentality/MMSManager). This is an optional additional backend, not a replacement for the existing standalone Local/SSH manager.

### Highlights

- **Two modes:** use the original direct Local/SSH manager or choose `MANAGER_BACKEND=mmsmanager`. Connected mode sends authorized requests to the panel, and does not launch a second controller for the game processes.
- **Private account linking:** register Telegram as a scoped MMSManager application, then link your own panel account with a five-minute, one-use code. The resulting token is privately persisted, and permissions remain the intersection of live user and application grants.
- **Familiar Telegram interface:** choose a node and server, open Status or Management, and use the inline Console, Players and Logs controls. The layout retains paired buttons, refresh/back navigation and explicit confirmation/cancel.
- **Accurate server operations:** current lifecycle state, fresh game metrics, authorized players/access lists, player moderation, live console and session logs. Unavailable data is not invented.
- **Safer remote mutations:** one-use callback tickets, current process-generation checks, fresh UUIDv7 idempotency keys and receipt lookup. An unknown outcome is not automatically retried, and console delivery does not imply execution in Minecraft.

### Upgrade

For existing standalone installations:

1. Back up `.env`, `users.json`, `servers.json` and the existing state files.
2. Stop only the Telegram bot and update to the verified release source.
3. Install dependencies in the Python environment the service already uses: `.venv/bin/python -m pip install -r requirements.txt`.
4. Keep `MANAGER_BACKEND=standalone` (or omit it) and restart the bot.

Do not change an existing standalone Minecraft process's systemd lifecycle or ownership solely for this update. The previous behavior remains intact.

For MMSManager:

- A compatible controller with External API v1 and enrolled Agent is required.
- Register a Telegram application in **Settings → Applications & integrations**, choose the operations and permitted servers, and set its token plus the controller URL in the bot configuration.
- Obtain a pairing code under **My connections**, then use `/link <code>` and `/start` in the private chat.
- Use the panel's WebUI for files, addon uploads, backups, world management, schedules and configuration; they are outside the connected API v1 scope. The standalone versions of these features remain available.
- Do not let two independent controllers operate the same live game process. Migration of server files/processes is not automatic.

See the [English](docs/MMSMANAGER.md) / [Russian](docs/MMSMANAGER_RU.md) integration instructions. The original Local/SSH setup is documented in [English](docs/STANDALONE.md) / [Russian](docs/STANDALONE_RU.md).

### Verification and limitations

The candidate passed Python compilation and 217 automated tests: 190 standalone regressions and 27 connected/backend/UI checks. The new tests cover synthetic aiogram updates and a local HTTP panel fixture, including account revocation, stale generation, duplicate confirmation, unknown delivery result, private storage, and permission-scoped menus. The maintainer subsequently confirmed the updated integration and Telegram UI worked in manual testing.

Fresh GitHub Actions CI for the final tagged source is the publication gate. No universal hosting, network, or Minecraft-server configuration compatibility is claimed; verify a disposable server and backup plan first.

### Кратко по-русски

v3.1.0 добавляет отдельное подключение Telegram-бота к MMSManager: один контроллер, игровые узлы, реальные права аккаунтов, привычные inline-меню статуса и управления, игроки, консоль и логи. Standalone Local/SSH остаётся режимом по умолчанию. Все прежние возможности сохранены; в режиме MMSManager моды, бэкапы, миры, конфигурации и расписания управляются из WebUI.

[Настройка подключения](docs/MMSMANAGER_RU.md) · [История изменений](CHANGELOG.md)
