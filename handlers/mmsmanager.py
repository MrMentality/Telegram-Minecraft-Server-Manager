"""Private-chat, panel-authorized connected-mode menus."""
from __future__ import annotations

import math
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, MessageEntity, ReplyKeyboardRemove

from services.mmsmanager import LinkStore, MMSClient, PAIR_CODE, PanelError, uuid7

PAGE_SIZE = 8
MENU_TTL = 600
CONFIRM_TTL = 120
PLAYER_NAME = re.compile(r"[A-Za-z0-9_]{3,16}\Z")
STATES = {
    "running": "🟢 Работает", "stopped": "⚫ Остановлен", "starting": "🟡 Запускается",
    "stopping": "🟡 Останавливается", "restarting": "🟡 Перезапускается",
    "offline": "❔ Недоступен", "unavailable": "❔ Недоступен",
    "external": "⚠️ Внешний процесс", "unmanaged": "⚠️ Не управляется",
    "external/unmanaged": "⚠️ Не управляется", "crashed": "🔴 Авария",
    "failed": "🔴 Ошибка", "error": "🔴 Ошибка", "unknown": "❔ Неизвестно",
}
LIFECYCLE = {"start": ("▶️ Запустить", "process.start"), "stop": ("⏹ Остановить", "process.stop"),
             "restart": ("🔁 Перезапустить", "process.restart")}
PLAYER_ACTIONS = {
    "kick": ("👢 Кикнуть", "players.kick"), "ban": ("⛔ Забанить", "players.ban"),
    "pardon": ("✅ Разбанить", "players.unban"),
    "whitelist-add": ("➕ В белый список", "players.whitelist"),
    "whitelist-remove": ("➖ Из белого списка", "players.whitelist"),
    "whitelist-list": ("📋 Белый список", "players.whitelist"),
}
ERRORS = {
    "APP_UNAUTHORIZED": "🔒 Приложение отключено или его ключ недействителен. Администратор должен восстановить приложение или заменить ключ в конфигурации бота. После этого используйте /start или создайте новый код и отправьте /link КОД.",
    "LINK_UNAUTHORIZED": "🔒 Привязка больше не действительна. Создайте новый код в MMSManager и используйте /link.",
    "EXTERNAL_SCOPE_REQUIRED": "⛔ Нет разрешения на это действие.",
    "REMOTE_SERVER_NOT_FOUND": "⛔ Сервер больше недоступен для этого аккаунта.",
    "PAIRING_INVALID": "Код неверный, истёк или уже использован. Создайте новый в MMSManager.",
    "NODE_OFFLINE": "❔ Узел недоступен. Это не означает, что Minecraft остановлен.",
    "PANEL_UNAVAILABLE": "❔ Панель MMSManager недоступна. Состояние неизвестно. Локального переключения нет.",
    "HTTP_503": "❔ Данные недоступны. Это не означает, что Minecraft остановлен.",
    "HTTP_429": "Слишком много запросов. Попробуйте позже.",
    "HTTP_403": "⛔ Нет разрешения на это действие.",
    "HTTP_404": "⛔ Ресурс недоступен или права изменены.",
    "LINK_ALREADY_EXISTS": "Привязка уже существует в панели. Удалите её в MMSManager и создайте новый код.",
    "WORKSPACE_UNAVAILABLE": "❔ Данные узла недоступны. Проверьте подключение и совместимость агента.",
    "STATE_CHANGED": "⚠️ Состояние сервера изменилось. Обновите меню.",
    "STALE_TARGET": "⚠️ Состояние сервера изменилось. Обновите меню и подтвердите новое действие.",
    "COMMAND_NOT_FOUND": "❔ Квитанция не найдена. Проверьте результат в панели; не повторяйте команду автоматически.",
}


def clean(value: Any, limit: int = 120, *, multiline: bool = False) -> str:
    if not isinstance(value, str):
        return "—"
    text = "".join(c if (c == "\n" and multiline) or not unicodedata.category(c).startswith("C") else " " for c in value[:limit])
    # Telegram counts UTF-16 code units, not Python codepoints.
    return text.encode("utf-16-le", errors="replace")[:limit * 2].decode("utf-16-le", errors="ignore")


def state_text(server: dict, online: bool) -> str:
    if not online:
        return "❔ Узел недоступен"
    if not server.get("managed"):
        return "⚠️ Не управляется"
    return STATES.get(server.get("state"), "❔ Неизвестно")


def operations(server: dict) -> set[str]:
    value = server.get("operations")
    return {v for v in value if isinstance(v, str)} if isinstance(value, list) else set()


def _metric(value, suffix: str = "", divisor: int = 1) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "нет данных"
    if divisor != 1 or isinstance(value, float):
        return f"{value / divisor:.1f}{suffix}"
    return f"{value}{suffix}"


def _uptime(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return "нет данных"
    hours, seconds = divmod(int(value), 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours}ч {minutes}м"
    if minutes:
        return f"{minutes}м {seconds}с"
    return f"{seconds}с"


def _memory(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return "нет данных"
    return _metric(value, " ГиБ", 1024 ** 3) if value >= 1024 ** 3 else _metric(value, " МиБ", 1024 ** 2)


def error_text(exc: PanelError) -> str:
    msg = ERRORS.get(exc.code, "⚠️ Панель не смогла выполнить запрос.")
    if exc.uncertain:
        msg += "\nРезультат операции неизвестен. Не повторяйте её без проверки состояния/квитанции."
    return msg


@dataclass(frozen=True)
class Action:
    kind: str
    args: tuple = ()


@dataclass(frozen=True)
class Ticket:
    user: str
    chat: int
    message: int
    expires: float
    action: Action


@dataclass(frozen=True)
class Input:
    expires: float
    node: str
    server: str
    generation: str
    action: str   # minecraft or named player action


class Menus:
    """Short opaque callback IDs, bound to actor + private chat + message + TTL.

    A new view replaces its old buttons; a mutation confirmation is one-use.
    Restart drops menu/input state (never recovers it as an executable action).
    """

    def __init__(self) -> None:
        self.tickets: dict[str, Ticket] = {}

    def reset(self, user: str) -> None:
        self.tickets = {k: v for k, v in self.tickets.items() if v.user != user}

    def markup(self, user: str, chat: int, message: int, rows: list[list[tuple[str, Action]]]) -> InlineKeyboardMarkup | None:
        now = time.monotonic()
        self.tickets = {k: v for k, v in self.tickets.items()
                        if v.expires > now and (v.user, v.chat, v.message) != (user, chat, message)}
        buttons = []
        for row in rows:
            new_row = []
            for label, action in row:
                if len(self.tickets) >= 4096:
                    self.tickets.pop(next(iter(self.tickets)))
                key = "mm:" + secrets.token_urlsafe(18)
                ttl = CONFIRM_TTL if action.kind == "submit" else MENU_TTL
                self.tickets[key] = Ticket(user, chat, message, now + ttl, action)
                new_row.append(InlineKeyboardButton(text=clean(label, 64), callback_data=key))
            if new_row:
                buttons.append(new_row)
        return InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None

    def take(self, key: str, user: str, chat: int, message: int) -> Action | None:
        ticket = self.tickets.get(key)
        if ticket is None or ticket.expires <= time.monotonic():
            return None
        if (ticket.user, ticket.chat, ticket.message) != (user, chat, message):
            return None
        # Every click is one-use; rendering creates fresh controls.
        self.tickets.pop(key)
        return ticket.action


def button(label: str, kind: str, *args) -> tuple[str, Action]:
    return label, Action(kind, args)


def row(label: str, kind: str, *args) -> list[list[tuple[str, Action]]]:
    return [[button(label, kind, *args)]]


def paired(buttons: list[tuple[str, Action]]) -> list[list[tuple[str, Action]]]:
    """The local manager presents utility/control actions in two columns."""
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


def pagination(kind: str, prefix: tuple, page: int, count: int, per_page: int = PAGE_SIZE):
    buttons = []
    if page > 0:
        buttons.append(button("◀️ Предыдущая", kind, *prefix, page - 1))
    if (page + 1) * per_page < count:
        buttons.append(button("Следующая ▶️", kind, *prefix, page + 1))
    return paired(buttons)


def _page_caption(page: int, count: int, per_page: int = PAGE_SIZE) -> str:
    pages = (count + per_page - 1) // per_page
    return f" · стр. {page + 1}/{pages}" if pages > 1 else ""


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def heading_entities(text: str, *, code_body=False) -> list[MessageEntity]:
    # Telegram's native entities give the local manager's bold heading and
    # monospace console style without interpolating any user/agent text as HTML.
    first, separator, body = text.partition("\n")
    entities = [MessageEntity(type="bold", offset=0, length=_utf16_length(first))] if first else []
    if code_body and separator and body:
        entities.append(MessageEntity(type="pre", offset=_utf16_length(first + separator), length=_utf16_length(body)))
    return entities


def _private(message: Message, user_id: int) -> bool:
    return message.chat.type == ChatType.PRIVATE and message.chat.id == user_id


class ConnectedUI:
    def __init__(self, client: MMSClient, store: LinkStore) -> None:
        self.client, self.store = client, store
        self.menus = Menus()
        self.inputs: dict[str, Input] = {}
        self.router = Router(name="mmsmanager-connected")
        self.router.message.register(self.start, CommandStart())
        self.router.message.register(self.link, Command("link", "pair"))
        self.router.message.register(self.unlink, Command("unlink"))
        self.router.message.register(self.cancel, Command("cancel"))
        self.router.message.register(self.text_input, F.text)
        self.router.callback_query.register(self.callback, F.data.startswith("mm:"))

    async def render(self, message: Message, user: str, text: str, rows=None, *, new=False, code_body=False):
        text = clean(text, 3900, multiline=True)
        entities = heading_entities(text, code_body=code_body)
        if new:
            message = await message.answer(text, entities=entities)
            markup = self.menus.markup(user, message.chat.id, message.message_id, rows or [])
            if markup:
                await message.edit_reply_markup(reply_markup=markup)
        else:
            markup = self.menus.markup(user, message.chat.id, message.message_id, rows or [])
            try:
                await message.edit_text(text, entities=entities, reply_markup=markup)
            except TelegramBadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    raise

    async def token(self, user: str) -> str:
        token = self.store.get(user)
        if token is None:
            raise PanelError("LINK_UNAUTHORIZED")
        await self.client.me(token, user)
        return token

    async def fail(self, m: Message, user: str, exc: PanelError, *, new=False, action=None) -> None:
        self.inputs.pop(user, None)
        if exc.code == "LINK_UNAUTHORIZED":
            self.store.remove(user)
            self.menus.reset(user)
        rows = []
        if exc.code == "APP_UNAUTHORIZED":
            # The panel may be temporarily disabled. Do not silently discard a
            # still-valid local link; offer an explicit, private recovery action.
            self.menus.reset(user)
            if self.store.get(user) is not None:
                rows += row("🔓 Отвязать аккаунт", "unlink")
            await self.render(m, user, "⚠️ MMSManager\n\n" + error_text(exc), rows, new=new)
            return
        if exc.code == "LINK_UNAUTHORIZED":
            await self.render(m, user, "⚠️ MMSManager\n\n" + error_text(exc), rows, new=new)
            return
        if action is not None and action.kind in {
            "server", "status", "metrics", "manage", "players", "player_controls", "lists", "console", "logs",
            "log_entries", "input", "confirm_lifecycle", "submit", "receipt",
        }:
            # Back is a new permission-checked read, never a retry of a write.
            rows += self.back(*action.args[:2])
        rows += row("🏠 К списку узлов", "nodes", 0)
        await self.render(m, user, "⚠️ MMSManager\n\n" + error_text(exc), rows, new=new)

    async def start(self, m: Message):
        if not m.from_user or not _private(m, m.from_user.id):
            return
        user = str(m.from_user.id)
        self.menus.reset(user)
        self.inputs.pop(user, None)
        # Clear any reply keyboard left by the standalone mode in this chat.
        await m.answer("\u2063", reply_markup=ReplyKeyboardRemove(remove_keyboard=True))
        if self.store.get(user) is None:
            await m.answer("Создайте одноразовый код в веб-панели MMSManager и отправьте /link КОД.\n"
                           "Доступ определяется только правами вашего аккаунта MMSManager.")
            return
        try:
            token = await self.token(user)
            await self.show_nodes(m, user, token, 0, new=True)
        except PanelError as exc:
            await self.fail(m, user, exc, new=True)

    async def link(self, m: Message):
        if not m.from_user or not _private(m, m.from_user.id):
            return
        user = str(m.from_user.id)
        self.inputs.pop(user, None)
        self.menus.reset(user)
        code = (m.text or "").partition(" ")[2].strip()
        # The code is a temporary secret. Best-effort removal, no echo.
        try:
            await m.delete()
        except TelegramBadRequest:
            pass
        if not PAIR_CODE.fullmatch(code):
            await m.answer("Использование: /link КОД из MMSManager (одноразовый, 5 минут).")
            return
        try:
            if self.store.get(user) is not None:
                try:
                    await self.token(user)
                    await m.answer("Аккаунт уже привязан. Для смены привязки используйте /unlink.")
                    return
                except PanelError as exc:
                    if exc.code != "LINK_UNAUTHORIZED":
                        raise
                    self.store.remove(user)
            token = await self.client.pair(user, code)
            self.store.put(user, token)
            await m.answer("✅ Привязка к MMSManager выполнена. Для управления используйте /start.")
        except PanelError as exc:
            await self.fail(m, user, exc, new=True)

    async def unlink(self, m: Message):
        if not m.from_user or not _private(m, m.from_user.id):
            return
        await self.unlink_account(m, str(m.from_user.id), new=True)

    async def unlink_account(self, m: Message, user: str, *, new=False):
        self.inputs.pop(user, None)
        self.menus.reset(user)
        if self.store.get(user) is None:
            text = "Аккаунт не привязан."
        else:
            text = "✅ Привязка удалена."
            try:
                token = await self.token(user)
                await self.client.unlink(token)
            except PanelError as exc:
                if exc.code == "APP_UNAUTHORIZED" and not exc.uncertain:
                    # Explicit unlink is recoverable even after the app is revoked.
                    # Never claim the server-side link was revoked in this case.
                    text = ("✅ Локальная привязка удалена. Отзыв на панели не подтверждён: "
                            "приложение недоступно. Если прежняя привязка ещё существует, "
                            "удалите её в MMSManager. После восстановления ключа создайте новый код и используйте /link.")
                elif exc.code != "LINK_UNAUTHORIZED":
                    await self.fail(m, user, exc, new=new)
                    return
            self.store.remove(user)
        if new:
            await m.answer(text)
        else:
            await self.render(m, user, text)

    async def cancel(self, m: Message):
        if not m.from_user or not _private(m, m.from_user.id):
            return
        user = str(m.from_user.id)
        self.inputs.pop(user, None)
        self.menus.reset(user)
        await m.answer("Отменено. /start — вернуться к узлам.")

    async def callback(self, q: CallbackQuery):
        if not isinstance(q.message, Message) or not _private(q.message, q.from_user.id):
            # No private server names, states or operation results in groups.
            await q.answer()
            return
        user = str(q.from_user.id)
        act = self.menus.take(q.data or "", user, q.message.chat.id, q.message.message_id)
        if act is None:
            await q.answer("Кнопка устарела. Откройте /start.", show_alert=True)
            return
        await q.answer()
        self.inputs.pop(user, None)
        if act.kind == "unlink":
            await self.unlink_account(q.message, user)
            return
        try:
            token = await self.token(user)
            await self.navigate(q.message, user, token, act)
        except PanelError as exc:
            await self.fail(q.message, user, exc, action=act)

    @staticmethod
    def _find(items, value: str) -> dict:
        if not isinstance(items, list):
            raise PanelError("INVALID_RESPONSE")
        for item in items:
            if isinstance(item, dict) and item.get("id") == value:
                return item
        raise PanelError("REMOTE_SERVER_NOT_FOUND")

    async def target(self, token: str, node: str, server: str) -> tuple[dict, dict]:
        n = self._find(await self.client.nodes(token), node)
        self._find(n.get("servers"), server)
        s = await self.client.status(token, node, server)
        if s.get("id") != server:
            raise PanelError("INVALID_RESPONSE")
        return n, s

    async def show_nodes(self, m, user, token, page, *, new=False):
        nodes = await self.client.nodes(token)
        page = max(0, min(page, (len(nodes) - 1) // PAGE_SIZE))
        rows = []
        for n in nodes[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            rows += row(("🟢 " if n.get("online") is True else "❔ ") + clean(n.get("name"), 46)
                        + f" · {len(n['servers'])}", "servers", n["id"], 0)
        rows += pagination("nodes", (), page, len(nodes))
        rows += row("🔄 Обновить", "nodes", page)
        online = sum(n.get("online") is True for n in nodes)
        counts = f"Узлы на связи: {online}/{len(nodes)}" if nodes else "Нет доступных узлов. Проверьте права в панели."
        await self.render(m, user, "🎮 Minecraft Server Manager · MMSManager\n\n" + counts
                          + _page_caption(page, len(nodes)) + ("\nВыберите узел (❔ — связь недоступна):" if nodes else ""),
                          rows, new=new)

    async def show_servers(self, m, user, token, node, page):
        n = self._find(await self.client.nodes(token), node)
        servers = n.get("servers")
        if not isinstance(servers, list):
            raise PanelError("INVALID_RESPONSE")
        page = max(0, min(page, (len(servers) - 1) // PAGE_SIZE))
        result = []
        online = n.get("online") is True
        for s in servers[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            result += row(f"{state_text(s, online).split(' ')[0]} {clean(s.get('name'), 56)}", "server", node, s["id"])
        result += pagination("servers", (node,), page, len(servers))
        result += row("🔄 Обновить", "servers", node, page)
        result += row("◀️ Узлы", "nodes", 0)
        running = sum(s.get("managed") is True and s.get("state") == "running" for s in servers)
        summary = (f"🟢 Узел на связи · Работает: {running}/{len(servers)}" if online
                   else "❔ Узел недоступен · состояние серверов неизвестно")
        await self.render(m, user, f"🖥 {clean(n.get('name'))}\n\n{summary}"
                          + _page_caption(page, len(servers)) + "\nВыберите сервер:", result)

    @staticmethod
    def back(node, server):
        return row("◀️ Назад", "server", node, server)

    @staticmethod
    def _can_manage(n, s):
        return n.get("online") is True and s.get("managed") is True and any(
            permission in operations(s) for _, permission in LIFECYCLE.values())

    @staticmethod
    def _player_buttons(node, server, ops):
        return [button(label, "input", node, server, action)
                for action, (label, permission) in PLAYER_ACTIONS.items() if permission in ops]

    async def _fresh_metrics(self, token, node, server, n, s):
        if "statistics.view" not in operations(s) or n.get("online") is not True:
            return None
        try:
            data = await self.client.metrics(token, node, server)
        except PanelError as exc:
            # Never render an old account/resource snapshot if a live check says
            # that the grant or link was revoked. Transient measurement failure
            # alone may be represented as "no data", not a process failure.
            if exc.code in {"PANEL_UNAVAILABLE", "HTTP_503", "NODE_OFFLINE", "WORKSPACE_UNAVAILABLE", "HTTP_429"}:
                return None
            raise
        sample = data.get("sample")
        if data.get("online") is not True or not isinstance(sample, dict):
            return None
        # The panel may have sampled the previous process state; no running
        # measurements should be rendered as current for a stopped process.
        if sample.get("state") is not None and sample["state"] != s.get("state"):
            return None
        return sample

    async def _server_text(self, token, node, server, n, s, *, detailed=False):
        online = n.get("online") is True
        ops = operations(s)
        title = f"🌩 {clean(s.get('name'))}"
        lines = [state_text(s, online)]
        if detailed:
            lines = [state_text(s, online), f"🖥 Узел: {clean(n.get('name'))}"]
            software, version, port = s.get("software"), s.get("version"), s.get("port")
            if isinstance(software, str) and software:
                lines += [f"⚙️ Сервер: {clean(software, 36)}" + (f" {clean(version, 48)}" if isinstance(version, str) and version else "")]
            if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
                lines += [f"🔌 Порт: {port}"]
        sample = await self._fresh_metrics(token, node, server, n, s)
        if "statistics.view" in ops:
            if sample is None:
                lines += ["📊 Нет актуальных измерений."]
            elif detailed:
                lines += ["", f"🧠 CPU: {_metric(sample.get('cpuPercent'), '%')}",
                          f"💾 RAM: {_memory(sample.get('memoryRssBytes'))}",
                          f"👥 Игроки: {_metric(sample.get('playersOnline'))}",
                          f"⏱ Аптайм: {_uptime(sample.get('uptimeSeconds'))}",
                          f"TPS: {_metric(sample.get('tps'))} · MSPT: {_metric(sample.get('mspt'))}"]
            elif s.get("state") == "running":
                lines[0] += f" · Игроки: {_metric(sample.get('playersOnline'))}"
                lines += [f"Аптайм: {_uptime(sample.get('uptimeSeconds'))} · RAM: {_memory(sample.get('memoryRssBytes'))}"]
        if not detailed:
            lines += [f"🖥 Узел: {clean(n.get('name'))}"]
        return title + "\n\n" + "\n".join(lines)

    async def show_server(self, m, user, token, node, server):
        n, s = await self.target(token, node, server)
        online = n.get("online") is True
        ops = operations(s)
        # Match the original standalone home: Status, Management, paired
        # utilities, Refresh, then navigation. No pretend modules.
        rows = row("📊 Статус", "status", node, server)
        if self._can_manage(n, s):
            rows += row("⚙️ Управление", "manage", node, server)
        utilities = []
        if online and s.get("managed") is True:
            state = s.get("state")
            if "console.read" in ops:
                utilities.append(button("💻 Консоль", "console", node, server, 0))
            elif "console.send" in ops and state == "running":
                utilities.append(button("💻 Консоль", "input", node, server, "minecraft"))
            if "players.view" in ops:
                utilities.append(button("👥 Игроки", "players", node, server, 0))
            elif state == "running" and self._player_buttons(node, server, ops):
                utilities.append(button("👥 Управление игроками", "player_controls", node, server))
        if online and s.get("managed") is True and "logs.view" in ops:
            utilities.append(button("📜 Логи", "logs", node, server, 0))
        rows += paired(utilities)
        rows += row("🔄 Обновить", "server", node, server)
        rows += [[button("◀️ Серверы", "servers", node, 0), button("🏠 Узлы", "nodes", 0)]]
        text = await self._server_text(token, node, server, n, s)
        await self.render(m, user, text, rows)

    async def show_manage(self, m, user, token, node, server):
        n, s = await self.target(token, node, server)
        if not self._can_manage(n, s):
            raise PanelError("NODE_OFFLINE" if n.get("online") is not True else "EXTERNAL_SCOPE_REQUIRED")
        state = s.get("state")
        ops = operations(s)
        buttons = [
            button(label, "confirm_lifecycle", node, server, action)
            for action, (label, permission) in LIFECYCLE.items()
            if permission in ops and ((action == "start" and state in {"stopped", "error", "failed", "crashed"})
                                      or (action != "start" and state == "running"))
        ]
        rows = paired(buttons)
        rows += row("🔄 Обновить", "manage", node, server)
        rows += self.back(node, server)
        text = f"⚙️ Управление · {clean(s.get('name'))}\n\n{state_text(s, True)}"
        text += "\nВыберите действие:" if buttons else "\nНет доступных действий в текущем состоянии."
        await self.render(m, user, text, rows)

    async def show_status(self, m, user, token, node, server):
        n, s = await self.target(token, node, server)
        text = await self._server_text(token, node, server, n, s, detailed=True)
        rows = row("🔄 Обновить", "status", node, server)
        if self._can_manage(n, s):
            rows += row("⚙️ Управление", "manage", node, server)
        rows += self.back(node, server)
        await self.render(m, user, text, rows)

    @staticmethod
    def require(n, s, permission, *, running=False):
        if n.get("online") is not True:
            raise PanelError("NODE_OFFLINE")
        if s.get("managed") is not True or permission not in operations(s):
            raise PanelError("EXTERNAL_SCOPE_REQUIRED")
        if running and (s.get("state") != "running" or not str(s.get("generation", "")).startswith("running:")):
            raise PanelError("STALE_TARGET")

    async def show_players(self, m, user, token, node, server, page=0):
        n, s = await self.target(token, node, server)
        self.require(n, s, "players.view")
        p = (await self.client.players(token, node, server)).get("players", {})
        if not isinstance(p, dict):
            raise PanelError("INVALID_RESPONSE")
        names = p.get("names", [])
        if p.get("state") == "authoritative" and isinstance(names, list):
            page = max(0, min(page, (len(names) - 1) // 24))
            body = f"Игроков: {len(names)}{_page_caption(page, len(names), 24)}\n" + ("\n".join(clean(x, 32) for x in names[page * 24:(page + 1) * 24]) if names else "Нет игроков.")
        else:
            body = "Список игроков недоступен."
        rows = paired(self._player_buttons(node, server, operations(s))) if s.get("state") == "running" else []
        if p.get("state") == "authoritative" and isinstance(names, list):
            rows += pagination("players", (node, server), page, len(names), 24)
        rows += row("📋 Списки доступа", "lists", node, server, "whitelist", 0)
        rows += row("🔄 Обновить", "players", node, server, page) + self.back(node, server)
        await self.render(m, user, f"👥 Игроки · {clean(s.get('name'))}\n\n{body}", rows)

    async def show_player_controls(self, m, user, token, node, server):
        n, s = await self.target(token, node, server)
        ops = operations(s)
        if "players.view" in ops:
            await self.show_players(m, user, token, node, server, 0)
            return
        buttons = self._player_buttons(node, server, ops)
        if n.get("online") is not True or s.get("managed") is not True or s.get("state") != "running" or not buttons:
            raise PanelError("NODE_OFFLINE" if n.get("online") is not True else "EXTERNAL_SCOPE_REQUIRED")
        rows = paired(buttons) + self.back(node, server)
        await self.render(m, user, f"👥 Управление игроками · {clean(s.get('name'))}\n\n"
                          "Выберите разрешённое действие. Список игроков недоступен по вашим правам.", rows)

    async def show_lists(self, m, user, token, node, server, which, page):
        n, s = await self.target(token, node, server)
        self.require(n, s, "players.view")
        lists = await self.client.lists(token, node, server)
        names = lists.get(which)
        if names is not None and not isinstance(names, list):
            raise PanelError("INVALID_RESPONSE")
        available = names is not None
        names = names or []
        keys = {"whitelist": "Белый список", "bans": "Блокировки", "ops": "Операторы"}
        page = max(0, min(page, (len(names) - 1) // 24))
        body = "\n".join(clean(x, 32) for x in names[page * 24:(page + 1) * 24])
        rows = paired([button(("✅ " if k == which else "") + label, "lists", node, server, k, 0) for k,label in keys.items()])
        rows += pagination("lists", (node, server, which), page, len(names), 24)
        rows += row("🔄 Обновить", "lists", node, server, which, page)
        rows += row("◀️ Игроки", "players", node, server, 0)
        await self.render(m, user, f"📋 Списки доступа · {clean(s.get('name'))}\n\n{keys[which]}"
                          + (f" ({len(names)}){_page_caption(page, len(names), 24)}\n{body or 'Пусто'}"
                             if available else "\nНет достоверных данных."), rows)

    async def show_console(self, m, user, token, node, server, after=0):
        n, s = await self.target(token, node, server)
        self.require(n, s, "console.read")
        data = await self.client.console(token, node, server, after)
        lines = data.get("lines", [])
        if not isinstance(lines, list):
            raise PanelError("INVALID_RESPONSE")
        visible = lines[:5]
        body = "\n".join(clean(x.get("text"), 512, multiline=True) for x in visible if isinstance(x, dict))
        rows = []
        if "console.send" in operations(s) and s.get("state") == "running" and data.get("online") is True:
            rows += row("⌨️ Ввести команду", "input", node, server, "minecraft")
        nav = [button("🔄 Обновить", "console", node, server, after)]
        if visible and isinstance(visible[-1].get("seq"), int) and visible[-1]["seq"] > after:
            nav.append(button("Далее ▶️", "console", node, server, visible[-1]["seq"]))
        rows += paired(nav)
        rows += row("❌ Выйти из консоли", "server", node, server)
        if data.get("online") is not True:
            body = "❔ Консоль недоступна."
        await self.render(m, user, f"💻 Консоль · {clean(s.get('name'))}\n{body[-3000:] or 'Нет строк.'}", rows,
                          code_body=bool(body and data.get("online") is True))

    async def show_logs(self, m, user, token, node, server, page):
        _, s = await self.target(token, node, server)
        if "logs.view" not in operations(s):
            raise PanelError("EXTERNAL_SCOPE_REQUIRED")
        sessions = (await self.client.log_sessions(token, node, server)).get("sessions")
        if not isinstance(sessions, list):
            raise PanelError("INVALID_RESPONSE")
        page = max(0, min(page, (len(sessions) - 1) // PAGE_SIZE))
        rows = []
        for item in sessions[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            label = "🟢 " if item.get("live") else "📄 "
            rows += row(label + clean(item.get("startedAt"), 28).replace("T", " ")
                        + (" · текущая" if item.get("live") else ""), "log_entries", node, server, item["id"], 0)
        rows += pagination("logs", (node, server), page, len(sessions))
        rows += row("🔄 Обновить", "logs", node, server, page)
        rows += self.back(node, server)
        body = f"Сессий: {len(sessions)}{_page_caption(page, len(sessions))}\nВыберите сессию:" if sessions else "Сохранённых сессий нет."
        await self.render(m, user, f"📜 Логи · {clean(s.get('name'))}\n\n{body}", rows)

    async def show_log_entries(self, m, user, token, node, server, session, after):
        _, s = await self.target(token, node, server)
        if "logs.view" not in operations(s):
            raise PanelError("EXTERNAL_SCOPE_REQUIRED")
        data = await self.client.logs(token, node, server, session, after)
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise PanelError("INVALID_RESPONSE")
        def entry_text(x):
            msg = x.get("message")
            if not isinstance(msg, str):
                raise PanelError("INVALID_RESPONSE")
            return clean(msg, 512, multiline=True) + (" … [обрезано; полный журнал в WebUI]" if len(msg) > 512 else "")
        body = "\n".join(entry_text(x) for x in entries if isinstance(x, dict))
        rows = []
        next_after = data.get("nextAfter")
        nav = [button("🔄 Обновить", "log_entries", node, server, session, after)]
        if isinstance(next_after, int) and not isinstance(next_after, bool) and next_after > after:
            nav.append(button("Далее ▶️", "log_entries", node, server, session, next_after))
        rows += paired(nav)
        rows += row("◀️ Сессии", "logs", node, server, 0)
        await self.render(m, user, f"📜 Логи · {clean(s.get('name'))}\n" + (body or "Нет строк."), rows, code_body=bool(body))

    async def lifecycle(self, m, user, token, node, server, action):
        n, s = await self.target(token, node, server)
        label, perm = LIFECYCLE[action]
        self.require(n, s, perm)
        state = s.get("state")
        if (action == "start" and state not in {"stopped", "error", "failed", "crashed"}) or (action != "start" and state != "running"):
            raise PanelError("STALE_TARGET")
        payload = {"type": action, "serverId": server}
        await self.confirm(m, user, node, s, payload, perm, label)

    async def confirm(self, m, user, node, s, payload, permission, label, *, new=False):
        labels = {"start": "▶️ Да, запустить", "stop": "⏹ Да, остановить", "restart": "🔁 Да, перезапустить"}
        kind = payload["type"]
        confirm_label = labels.get(kind, "✅ Подтвердить")
        if kind in labels:
            cancel = button("❌ Отмена", "manage", node, s["id"])
        elif kind == "minecraft" and "console.read" in operations(s):
            cancel = button("❌ Отмена", "console", node, s["id"], 0)
        elif kind == "player" and "players.view" in operations(s):
            cancel = button("❌ Отмена", "players", node, s["id"], 0)
        else:
            cancel = button("❌ Отмена", "server", node, s["id"])
        rows = [[button(confirm_label, "submit", node, s["id"], s.get("state"), s.get("generation"), permission, payload), cancel]]
        await self.render(m, user, f"⚠️ Подтверждение · {clean(s.get('name'))}\n\n{clean(label, 2048)}\nПодтвердите действие.", rows, new=new)

    async def begin_input(self, m, user, token, node, server, action):
        n, s = await self.target(token, node, server)
        perm = "console.send" if action == "minecraft" else PLAYER_ACTIONS[action][1]
        self.require(n, s, perm, running=True)
        if action == "whitelist-list":
            payload = {"type": "player", "serverId": server, "generation": s["generation"], "action": action, "confirmed": True}
            await self.confirm(m, user, node, s, payload, perm, PLAYER_ACTIONS[action][0])
            return
        now = time.monotonic()
        self.inputs = {k: v for k, v in self.inputs.items() if v.expires > now}
        if len(self.inputs) >= 1024:
            self.inputs.pop(next(iter(self.inputs)))
        self.inputs[user] = Input(now + CONFIRM_TTL, node, server, s["generation"], action)
        prompt = "Введите одну команду Minecraft (без /)." if action == "minecraft" else "Введите точный ник игрока."
        title = "💻 Консоль" if action == "minecraft" else "👥 Управление игроками"
        rows = row("❌ Выйти из консоли" if action == "minecraft" else "❌ Отмена", "server", node, server)
        await self.render(m, user, f"{title} · {clean(s.get('name'))}\n\n{prompt}\nПосле ввода потребуется подтверждение. /cancel — отмена.", rows)

    async def text_input(self, m: Message):
        if not m.from_user or not _private(m, m.from_user.id):
            return
        user = str(m.from_user.id)
        pending = self.inputs.pop(user, None)
        if not pending or pending.expires <= time.monotonic():
            return
        # Ignore Telegram commands in input mode. No arbitrary chat text after /start.
        value = m.text or ""
        if value.startswith("/"):
            await m.answer("Ввод отменён. /start — вернуться к узлам.")
            return
        if pending.action == "minecraft":
            valid = 1 <= len(value) <= 2048 and bool(value.strip()) and not any(
                unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} and c not in {"\u200c", "\u200d"} for c in value)
            if not valid:
                await m.answer("Недопустимая команда. Откройте консоль ещё раз.")
                return
        elif not PLAYER_NAME.fullmatch(value):
            await m.answer("Недопустимый ник (3–16 символов A–Z, 0–9, _). Откройте действие ещё раз.")
            return
        try:
            token = await self.token(user)
            n, s = await self.target(token, pending.node, pending.server)
            perm = "console.send" if pending.action == "minecraft" else PLAYER_ACTIONS[pending.action][1]
            self.require(n, s, perm, running=True)
            if s.get("generation") != pending.generation:
                raise PanelError("STALE_TARGET")
            payload = {"type": "minecraft", "serverId": pending.server, "generation": pending.generation, "command": value}
            label = f"Команда: {value}"
            if pending.action != "minecraft":
                payload = {"type": "player", "serverId": pending.server, "generation": pending.generation,
                           "action": pending.action, "username": value, "confirmed": True}
                label = f"{PLAYER_ACTIONS[pending.action][0]}: {value}"
            await self.confirm(m, user, pending.node, s, payload, perm, label, new=True)
        except PanelError as exc:
            await self.fail(m, user, exc, new=True)

    async def submit(self, m, user, token, node, server, state, generation, permission, payload):
        n, s = await self.target(token, node, server)
        self.require(n, s, permission, running=payload["type"] in {"minecraft", "player"})
        if s.get("state") != state or s.get("generation") != generation:
            raise PanelError("STALE_TARGET")
        key = uuid7()
        try:
            receipt = await self.client.command(token, node, payload, key, generation=generation)
            if receipt.get("id") != key or receipt.get("serverId") != server:
                raise PanelError("INVALID_RESPONSE", uncertain=True)
        except PanelError as exc:
            if not exc.uncertain:
                raise
            # A request with unknown outcome may have reached the panel. Never send it again.
            await self.render(m, user, error_text(exc) + f"\nКвитанция: {key}",
                              row("🔎 Проверить квитанцию", "receipt", node, server, key) + self.back(node, server))
            return
        await self.show_receipt(m, user, node, server, key, receipt)

    async def show_receipt(self, m, user, node, server, key, receipt):
        if receipt.get("id") != key or receipt.get("serverId") != server:
            raise PanelError("INVALID_RESPONSE")
        labels = {
            "queued": "⏳ В очереди", "received": "⏳ Получено узлом",
            "succeeded": "✅ Выполнено", "failed": "❌ Не выполнено",
            "expired": "⌛ Просрочено", "unknown": "❔ Результат неизвестен",
            "unverified": "❔ Результат игры не подтверждён",
        }
        status = receipt.get("status")
        text = labels.get(status, "❔ Результат неизвестен")
        if receipt.get("effect") == "stdin-written":
            text = "⌨️ Передано в консоль; игровой результат не подтверждён."
        elif receipt.get("effect") == "game-confirmed" and status == "succeeded":
            text = "✅ Действие подтверждено игрой."
        if status in {"unknown", "unverified"}:
            text += "\nНе повторяйте команду без проверки."
        await self.render(m, user, f"{text}\nКвитанция: {key}",
                          row("🔎 Проверить квитанцию", "receipt", node, server, key) + self.back(node, server))

    async def navigate(self, m, user, token, act):
        routes = {
            "nodes": self.show_nodes, "servers": self.show_servers, "server": self.show_server,
            "status": self.show_status, "metrics": self.show_status, "manage": self.show_manage,
            "players": self.show_players, "player_controls": self.show_player_controls,
            "lists": self.show_lists, "console": self.show_console,
            "logs": self.show_logs, "log_entries": self.show_log_entries, "input": self.begin_input,
            "confirm_lifecycle": self.lifecycle, "submit": self.submit,
        }
        if act.kind == "receipt":
            node, server, key = act.args
            await self.target(token, node, server)
            receipt = await self.client.receipt(token, node, key)
            await self.show_receipt(m, user, node, server, key, receipt)
        elif act.kind in routes:
            await routes[act.kind](m, user, token, *act.args)
        else:
            raise PanelError("INVALID_RESPONSE")
