<div align="center">

# 🎮 Telegram Minecraft Server Manager

**Ваши Minecraft-серверы. Один Telegram-бот.**

![Linux](https://img.shields.io/badge/Linux-Local%20%26%20SSH-FCC624?style=flat-square&logo=linux&logoColor=black)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-aiogram%203.x-26A5E4?style=flat-square&logo=telegram&logoColor=white)
[![CI](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/GitHub-Releases-24292F?style=flat-square&logo=github)](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/releases)
[![MMSManager](https://img.shields.io/badge/MMSManager-External%20API%20v1-4F8BFF?style=flat-square)](https://github.com/MrMentality/MMSManager)

[English README](README.md) · [Standalone](docs/STANDALONE_RU.md) · [MMSManager](docs/MMSMANAGER_RU.md) · [История изменений](CHANGELOG.md)

</div>

Self-hosted Telegram-менеджер для приватных Minecraft-серверов Linux. Работает автономно с локальными и SSH-серверами либо подключается к [MMSManager](https://github.com/MrMentality/MMSManager), чтобы Telegram и WebUI управляли одними игровыми узлами через единую систему.

## Два режима, один привычный интерфейс

| | Standalone (по умолчанию) | Подключение к MMSManager |
| --- | --- | --- |
| **Управление** | Бот самостоятельно управляет Local/SSH | Контроллер MMSManager и зарегистрированные Agent |
| ▶️ Запуск | Запустить / остановить / перезапустить | Запустить / остановить / перезапустить |
| 📊 Статус | PID, аптайм, RAM процесса, игроки и хост | Узлы, состояние серверов, актуальные CPU, RAM, игроки, аптайм |
| 💻 Консоль и логи | RCON, журнал запуска, история событий | Консоль, команды Minecraft, журналы сессий |
| 👥 Игроки | Список онлайн через RCON | Игроки, списки доступа, разрешённая модерация |
| 🧩 Моды / плагины | Загрузка, удаление, настройка, вкл./выкл. | В WebUI MMSManager |
| 💾 Бэкапы / миры | ZIP-архивы, безопасное офлайн-восстановление | В WebUI MMSManager |
| ⏱ Автозадачи | Auto-stop, автобэкапы и сроки хранения | В WebUI MMSManager |
| 🔐 Права | `OWNER_IDS` и права конкретного сервера в `users.json` | Актуальные права пользователя MMSManager с ограничениями приложения |

Один бот выбирает ровно один backend. В standalone для самого Minecraft systemd не обязателен: пример unit-файла предназначен только для бота. В режиме MMSManager бот не запускает локальную Java, RCON, SSH, старые автозадачи или собственный входящий Control API.

### v3.1.0 — MMSManager Integration Update

В Telegram появился привычный путь **Узлы → Серверы → карточка сервера**: полноценный «Статус», меню «Управление» с учётом состояния процесса, inline-кнопки консоли, игроков и логов, подтверждения и проверка квитанций. Выводятся только доступные аккаунту действия. Нет измерений — нет выдуманных нулей; недоступный узел не считается остановленным.

Standalone-конфиги изменять не нужно. [Что вошло в релиз](docs/releases/v3.1.0.md).

## Быстрый запуск

Требования: Linux, Python **3.11+**, токен Telegram-бота и либо самостоятельно управляемые Minecraft-серверы (standalone), либо совместимая панель MMSManager с External API v1 и зарегистрированными игровыми узлами.

```bash
git clone https://github.com/MrMentality/Telegram-Minecraft-Server-Manager.git
cd Telegram-Minecraft-Server-Manager
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp -n .env.example .env
chmod 600 .env
```

### Вариант A — Standalone (Local / SSH)

В приватном `.env` укажите:

```dotenv
MANAGER_BACKEND=standalone
BOT_TOKEN=replace_with_bot_token
OWNER_IDS=123456789
MINECRAFT_SERVERS_FILE=./servers.json
```

Используйте мастера регистрации Minecraft-сервера и настройки прав:

```bash
.venv/bin/python scripts/manage_servers.py
.venv/bin/python scripts/manage_users.py
.venv/bin/python main.py
```

Отправьте `/start` в чат с ботом. Мастер может настроить RCON, локальный запуск или SSH; отдельная systemd-служба Minecraft не обязательна. Для SSH используйте проверенный ключ хоста и отдельного ограниченного пользователя без root.

[Полная инструкция standalone](docs/STANDALONE_RU.md): удалённые серверы, профили Vanilla/Mods/Plugins, права, автобэкапы, архивы, восстановление, systemd.

### Вариант B — MMSManager

1. Установите совместимую панель [MMSManager](https://github.com/MrMentality/MMSManager) и зарегистрируйте игровой узел. Нужен External API v1; старые панели без раздела **«Приложения и интеграции»** подключение не поддерживают.
2. Администратор панели: **Настройки → Приложения и интеграции → Зарегистрировать приложение**. Выберите тип **Telegram**, разрешённые действия и конкретные серверы, скопируйте выданный один раз токен приложения.
3. В приватном `.env` Telegram-бота укажите:

   ```dotenv
   MANAGER_BACKEND=mmsmanager
   BOT_TOKEN=replace_with_bot_token
   MMSMANAGER_URL=https://your-panel.example
   MMSMANAGER_APP_TOKEN=replace_with_external_application_token
   ```

4. Запустите `.venv/bin/python main.py`. Войдите в MMSManager под аккаунтом, который нужно привязать. Откройте **Настройки → Приложения и интеграции → Мои подключения**, выберите приложение и получите одноразовый код.
5. В **личном** чате с ботом отправьте `/link КОД`, затем `/start`. Код действует пять минут и только один раз.

Для удалённых панелей требуется HTTPS с проверкой сертификата и имени хоста. HTTP подходит только для буквального loopback на том же хосте. Приватная БД привязок сохраняется при перезапуске бота. Один токен Telegram — один активный polling-процесс.

**Не управляйте одним запущенным игровым процессом одновременно из старого standalone-бота и MMSManager.** Переносите серверы отдельно в остановленном состоянии с резервными копиями. Переключение backend не переносит файлы, не захватывает процессы и не превращает старые `OWNER_IDS` в администраторов панели.

[Полная инструкция интеграции](docs/MMSMANAGER_RU.md): TLS/CA, привязка, отзыв доступа, замена ключа и восстановление.

## Архитектура

```mermaid
flowchart TD
    TG[Telegram: личный чат] --> BOT[Telegram Manager]
    BOT --> MODE{Режим работы}
    MODE -->|Standalone| LOCAL[Local / SSH]
    LOCAL --> GAME1[Автономные Minecraft-серверы]
    MODE -->|MMSManager| EXT[External API v1 с правами]
    WEB[MMSManager WebUI] --> PANEL[Контроллер MMSManager]
    EXT --> PANEL
    PANEL --> AGENT[Зарегистрированные игровые узлы]
    AGENT --> GAME2[Управляемые Minecraft-серверы]
```

В подключённом режиме панель проверяет токен приложения, индивидуальную привязку, права на ресурс и актуальное поколение процесса. Кнопки привязаны к пользователю и сообщению, подтверждения одноразовые. У команд есть квитанции, а неизвестные результаты автоматически не повторяются. Отзыв доступа и смена ключа выполняются через WebUI.

## Документация и поддержка

| Раздел | Ссылка |
| --- | --- |
| Standalone, Local/SSH, права и восстановление | [RU](docs/STANDALONE_RU.md) · [EN](docs/STANDALONE.md) |
| Подключение к MMSManager и привязка | [RU](docs/MMSMANAGER_RU.md) · [EN](docs/MMSMANAGER.md) |
| Входящий HTTP Control API standalone | [Документация API](docs/CONTROL_API.md) |
| Обновления | [v3.1.0](docs/releases/v3.1.0.md) · [Все релизы](docs/releases/README.md) · [Changelog](CHANGELOG.md) |
| Баги и предложения | [GitHub Issues](https://github.com/MrMentality/Telegram-Minecraft-Server-Manager/issues) |

Для автозапуска бота есть [пример systemd-службы](deploy/systemd/telegram-minecraft-server-manager.service). Не сохраняйте токены, пароли RCON, ключи SSH и БД привязок в Git. Бот рассчитан на доверенные приватные серверы, а не публичный хостинг.

Проверки без настоящего Telegram-токена:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Автор: [MrMentality](https://github.com/MrMentality) · Связанный проект: [MMSManager](https://github.com/MrMentality/MMSManager)
