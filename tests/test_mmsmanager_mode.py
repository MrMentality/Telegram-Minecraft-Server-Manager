import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageReplyMarkup, EditMessageText, SendMessage
from aiogram.types import Message, Update

from handlers.mmsmanager import Action, ConnectedUI, Menus, state_text
from services.mmsmanager import ConnectedSettings, LinkStore, MMSClient, PanelError, uuid7, validate_url

NODE = "11111111-1111-4111-8111-111111111111"
SERVER = "22222222-2222-4222-8222-222222222222"
SESSION = "33333333-3333-4333-8333-333333333333"
GENERATION = "running:44444444-4444-4444-8444-444444444444"
APP_TOKEN = "A" * 43
LINK_TOKEN = "B" * 43
PAIR = "C" * 32


class LinkSecurityTests(unittest.TestCase):
    def test_https_or_literal_loopback_only(self):
        for url in ["https://panel.example", "http://127.0.0.1:4174", "http://[::1]:4174"]:
            self.assertEqual(validate_url(url), url)
        for url in ["http://panel.example", "http://localhost", "https://u:p@panel.example",
                    "https://panel.example/path", "https://panel.example?token=redacted", "https://panel.example#foo"]:
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                validate_url(url)

    def test_store_restart_permissions_separate_users_and_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "links"
            store = LinkStore(directory)
            store.put("123", LINK_TOKEN)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
            restarted = LinkStore(directory)
            self.assertEqual(restarted.get("123"), LINK_TOKEN)
            self.assertIsNone(restarted.get("999"))
            restarted.remove("123")
            self.assertIsNone(store.get("123"))

    def test_store_refuses_symlink_or_public_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "world").mkdir(mode=0o755)
            with self.assertRaises(RuntimeError):
                LinkStore(root / "world")
            (root / "private").mkdir(mode=0o700)
            (root / "alias").symlink_to(root / "private", target_is_directory=True)
            with self.assertRaises(RuntimeError):
                LinkStore(root / "alias")
            (root / "private" / "links.sqlite3").symlink_to(root / "unrelated")
            with self.assertRaises(OSError):
                LinkStore(root / "private")

    def test_uuid7_timestamp_variant_unique(self):
        ids = {uuid7() for _ in range(100)}
        self.assertEqual(len(ids), 100)
        for key in ids:
            u = uuid.UUID(key)
            self.assertEqual(u.version, 7)
            self.assertEqual(u.variant, uuid.RFC_4122)
            self.assertLess(abs((u.int >> 80) - int(time.time() * 1000)), 2000)

    def test_callbacks_bound_to_user_chat_message_and_one_use(self):
        menus = Menus()
        markup = menus.markup("1", 1, 21, [[("server", Action("server", (NODE, SERVER)))]])
        key = markup.inline_keyboard[0][0].callback_data
        self.assertLessEqual(len(key.encode()), 64)
        self.assertIsNone(menus.take(key, "2", 1, 21))
        self.assertIsNone(menus.take(key, "1", 2, 21))
        self.assertIsNone(menus.take(key, "1", 1, 22))
        self.assertEqual(menus.take(key, "1", 1, 21).args, (NODE, SERVER))
        self.assertIsNone(menus.take(key, "1", 1, 21))

    def test_replaced_and_expired_callbacks(self):
        menus = Menus()
        rows = [[("a", Action("submit"))]]
        with patch("handlers.mmsmanager.time.monotonic", return_value=100):
            key = menus.markup("1", 1, 1, rows).inline_keyboard[0][0].callback_data
            key2 = menus.markup("1", 1, 1, rows).inline_keyboard[0][0].callback_data
            self.assertIsNone(menus.take(key, "1", 1, 1))
        with patch("handlers.mmsmanager.time.monotonic", return_value=221):
            self.assertIsNone(menus.take(key2, "1", 1, 1))

    def test_offline_not_stopped(self):
        self.assertIn("недоступен", state_text({"managed": True, "state": "running"}, False))

    def test_connected_entrypoint_never_imports_standalone(self):
        code = """
import asyncio, os, sys, tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch
sys.path.insert(0, '.')
import main
import mmsmanager_main
assert 'config' not in sys.modules
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update({"BOT_TOKEN":"123456:fake-test","MMSMANAGER_URL":"http://127.0.0.1:4174",
                       "MMSMANAGER_APP_TOKEN":"A"*43,"MMSMANAGER_STATE_DIR":str(Path(tmp)/"links")})
    with patch.object(mmsmanager_main.Dispatcher, 'start_polling', new=AsyncMock()) as run:
        asyncio.run(main.main())
        run.assert_awaited_once()
        assert run.call_args.kwargs["allowed_updates"] == ["message", "callback_query"]
blocked = {'standalone_main','config','services.server_registry','services.server_process','services.rcon',
           'services.remote_ssh','services.auto_stop','services.auto_backup','services.log_monitor','services.control_api'}
assert not blocked.intersection(sys.modules), blocked.intersection(sys.modules)
"""
        env = os.environ | {"MANAGER_BACKEND": "mmsmanager", "OWNER_IDS": "", "ADMIN_IDS": "", "CONTROL_API_ENABLED": "true", "RCON_PORT": "bad"}
        proc = subprocess.run([sys.executable, "-B", "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class FakePanel:
    def __init__(self):
        self.linked = False
        self.app_enabled = True
        self.unlink_error = None
        self.online = True
        self.generation = GENERATION
        self.runtime_state = "running"
        self.name = "Storm survival"
        self.metrics_error = None
        self.sample_state = None
        self.ops = {"server.view", "statistics.view", "process.start", "process.stop", "process.restart",
                    "console.read", "console.send", "logs.view", "players.view", "players.ban"}
        self.commands = []
        self.failure = None
        self.legacy = False
        self.calls = []
        self.app = web.Application()
        self.app.router.add_route("*", "/api/external/v1/{tail:.*}", self.respond)

    def server(self):
        return {"id": SERVER, "name": self.name, "generation": self.generation if self.online else None,
                "managed": True, "state": self.runtime_state if self.online else "unavailable", "operations": sorted(self.ops)}

    @staticmethod
    def error(code, status):
        return web.json_response({"error": {"code": code, "message": "secret-looking diagnostic must not be echoed"}}, status=status)

    async def respond(self, req):
        tail = req.match_info["tail"]
        self.calls.append((req.method, tail))
        if not self.app_enabled or req.headers.get("Authorization") != "Bearer " + APP_TOKEN:
            return self.error("APP_UNAUTHORIZED", 401)
        if tail == "pair":
            body = await req.json()
            if body != {"code": PAIR, "externalUserId": "123"} or self.linked:
                return self.error("PAIRING_INVALID", 409)
            self.linked = True
            return web.json_response({"linkToken": LINK_TOKEN, "linkId": "id", "userId":"member"})
        if req.headers.get("X-MMS-Link-Token") != LINK_TOKEN or not self.linked:
            return self.error("LINK_UNAUTHORIZED", 401)
        if tail == "me":
            return web.json_response({"userId":"member","externalUserId":"123","appId":"app"})
        if tail == "link" and req.method == "DELETE":
            if self.unlink_error:
                return self.error(*self.unlink_error)
            self.linked = False
            return web.json_response({"ok": True})
        if tail == "redirect":
            raise web.HTTPFound(location="/api/external/v1/should-not-be-requested")
        if tail == "large":
            return web.Response(body=b"x" * (1_048_576 + 1))
        if tail == "nodes":
            return web.json_response({"nodes":[{"id":NODE,"name":"Vivobook","online":self.online,"servers":[self.server()]}]})
        if tail == f"nodes/{NODE}/servers/{SERVER}/status":
            return web.json_response(self.server())
        if tail.endswith("/metrics"):
            if self.metrics_error:
                return self.error(*self.metrics_error)
            return web.json_response({"online":True,"sample":{"cpuPercent": None, "memoryRssBytes":1048576,
                                                               "playersOnline":0,"uptimeSeconds":30,"tps":None,"mspt":None,
                                                               "state": self.sample_state}})
        if tail.endswith("/players"):
            return web.json_response({"players":{"serverId":SERVER,"state":"authoritative","names":["Alex"]}})
        if tail.endswith("/lists"):
            return web.json_response({"whitelist":["Alex"],"bans":[],"ops":[],"onlineMode":True})
        if tail.endswith("/console"):
            return web.json_response({"online":True,"lines":[{"seq":i,"text":f"line {i}"} for i in range(1,8)]})
        if tail.endswith("/logs/sessions"):
            return web.json_response({"sessions":[{"id":"legacy" if self.legacy else SESSION,"startedAt":"2026-12-27","live":False}]})
        if tail.endswith("/logs"):
            return web.json_response({"sessionId":req.query.get("sessionId"),"entries":[{"id":1,"message":"log content"}],"nextAfter":1})
        if tail == f"nodes/{NODE}/commands":
            key = req.headers["Idempotency-Key"]
            assert uuid.UUID(key).version == 7
            payload = await req.json()
            if payload["type"] in {"start","stop","restart"} and req.headers.get("X-MMS-Expected-Generation") != self.generation:
                return self.error("STATE_CHANGED", 409)
            perm = {"stop":"process.stop","start":"process.start","restart":"process.restart",
                    "minecraft":"console.send","player":"players.ban"}[payload["type"]]
            if perm not in self.ops:
                return self.error("EXTERNAL_SCOPE_REQUIRED",403)
            self.commands.append((key,payload))
            if self.failure:
                return self.error("REQUEST_UNCERTAIN", 503)
            result = {"id":key,"status":"queued","error":None,"serverId":SERVER}
            return web.json_response(result)
        if tail.startswith(f"nodes/{NODE}/commands/"):
            return web.json_response({"id":tail.split("/")[-1],"status":"unverified","serverId":SERVER,"effect":"stdin-written"})
        return self.error("NOT_FOUND",404)


class TelegramRecorder(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent = []
        self.edits = []
        self.entities = []
        self.answers = []
        self.deleted = []
        self.next_id = 100

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        if False:
            yield b""

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, SendMessage):
            self.next_id += 1
            self.sent.append((method.chat_id,self.next_id,method.text,method.reply_markup))
            self.entities.append(method.entities or [])
            return Message.model_validate({"message_id":self.next_id,"date":int(time.time()),"chat":{"id":method.chat_id,"type":"private"},
                                           "text":method.text}, context={"bot":bot})
        if isinstance(method, EditMessageReplyMarkup):
            self.edits.append((method.message_id,None,method.reply_markup))
            return True
        if isinstance(method, EditMessageText):
            self.edits.append((method.message_id,method.text,method.reply_markup))
            self.entities.append(method.entities or [])
            return True
        if isinstance(method, AnswerCallbackQuery):
            self.answers.append(method)
            return True
        if isinstance(method, DeleteMessage):
            self.deleted.append(method.message_id)
            return True
        raise AssertionError(type(method).__name__)

    def menu(self, label):
        msg, _, markup = self.edits[-1]
        if markup is not None:
            for r in markup.inline_keyboard:
                for b in r:
                    if label in b.text:
                        return msg,b.callback_data
        raise AssertionError("button not found in current menu: " + label)

    def labels(self):
        markup = self.edits[-1][2]
        return [[b.text for b in r] for r in markup.inline_keyboard] if markup else []


class RealRouterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.panel = FakePanel()
        self.server = TestServer(self.panel.app, host="127.0.0.1")
        await self.server.start_server()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3), cookie_jar=aiohttp.DummyCookieJar(), trust_env=False)
        self.client = MMSClient(self.session, ConnectedSettings(str(self.server.make_url("/")).rstrip("/"), APP_TOKEN, Path(self.tmp.name)))
        self.store = LinkStore(Path(self.tmp.name) / "links")
        self.recorder = TelegramRecorder()
        self.bot = Bot(token="123456:fake-test",session=self.recorder)
        self.ui = ConnectedUI(self.client,self.store)
        self.dp = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation())
        self.dp.include_router(self.ui.router)
        self.i = 1

    async def asyncTearDown(self):
        await self.bot.session.close()
        await self.session.close()
        await self.server.close()

    async def update(self, *, text=None, click=None, user=123, chat=None, kind="private"):
        self.i += 1
        actor = {"id":user,"is_bot":False,"first_name":"test"}
        chat_info = {"id":chat if chat is not None else user,"type":kind}
        if text is not None:
            data = {"message":{"message_id":self.i,"date":int(time.time()),"chat":chat_info,"from":actor,"text":text}}
            if text.startswith("/"):
                data["message"]["entities"] = [{"offset":0,"length":len(text.split()[0]),"type":"bot_command"}]
        else:
            msg, key = click
            data = {"callback_query":{"id":str(self.i),"from":actor,"chat_instance":"test","data":key,
                                      "message":{"message_id":msg,"date":int(time.time()),"chat":chat_info,"text":"menu"}}}
        await self.dp.feed_update(self.bot, Update.model_validate({"update_id":self.i,**data}, context={"bot":self.bot}))

    async def pair_and_open(self):
        await self.update(text="/link " + PAIR)
        self.assertEqual(self.store.get("123"), LINK_TOKEN)
        await self.update(text="/start")
        await self.update(click=self.recorder.menu("Vivobook"))
        await self.update(click=self.recorder.menu("Storm survival"))

    async def test_real_router_pair_node_server_metrics_and_console(self):
        await self.pair_and_open()
        self.assertIn("Работает",self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Статус"))
        self.assertIn("CPU: нет данных",self.recorder.edits[-1][1])
        self.assertIn("Игроки: 0",self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Назад"))
        await self.update(click=self.recorder.menu("Консоль"))
        self.assertIn("line 5",self.recorder.edits[-1][1])
        self.assertNotIn("line 6",self.recorder.edits[-1][1])
        self.assertTrue(self.recorder.deleted)
        self.assertNotIn(PAIR, repr(self.recorder.sent))
        self.assertNotIn(LINK_TOKEN, repr(self.recorder.sent))

    async def test_group_events_and_other_user_callback_never_touch_panel(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Управление"))
        before = len(self.panel.calls)
        await self.update(text="/link " + PAIR, chat=-100, kind="supergroup")
        await self.update(text="/start", chat=-100, kind="group")
        await self.update(click=self.recorder.menu("Остановить"), chat=-100, kind="group")
        await self.update(click=self.recorder.menu("Остановить"), user=456)
        self.assertEqual(len(self.panel.calls),before)

    async def test_lifecycle_confirm_and_duplicate_one_command(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Управление"))
        await self.update(click=self.recorder.menu("Остановить"))
        confirm = self.recorder.menu("Да, остановить")
        await self.update(click=confirm)
        await self.update(click=confirm)
        self.assertEqual(len(self.panel.commands),1)
        self.assertEqual(self.panel.commands[0][1],{"type":"stop","serverId":SERVER})
        self.assertIn("В очереди",self.recorder.edits[-1][1])

    async def test_permission_revoked_after_confirmation_and_offline(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Управление"))
        await self.update(click=self.recorder.menu("Остановить"))
        confirm = self.recorder.menu("Да, остановить")
        self.panel.ops.remove("process.stop")
        await self.update(click=confirm)
        self.assertFalse(self.panel.commands)
        self.assertIn("разрешения", self.recorder.edits[-1][1])
        self.panel.online = False
        await self.update(text="/start")
        await self.update(click=self.recorder.menu("Vivobook"))
        await self.update(click=self.recorder.menu("Storm survival"))
        self.assertIn("Узел недоступен", self.recorder.edits[-1][1])
        markup = self.recorder.edits[-1][2]
        self.assertNotIn("Запустить",repr(markup))

    async def test_revoked_link_clears_store_without_data(self):
        await self.pair_and_open()
        self.panel.linked = False
        await self.update(text="/start")
        self.assertIsNone(self.store.get("123"))
        self.assertNotIn("Storm survival", self.recorder.sent[-1][2])
        self.assertIsNone(self.recorder.sent[-1][3])

    async def test_disabled_app_can_unlink_using_private_recovery_button(self):
        await self.pair_and_open()
        self.store.put("456", "other-link")
        self.panel.app_enabled = False
        await self.update(text="/start")
        self.assertEqual(self.store.get("123"), LINK_TOKEN)
        self.assertEqual(self.recorder.labels(), [["🔓 Отвязать аккаунт"]])
        unlink = self.recorder.menu("Отвязать аккаунт")
        calls = len(self.panel.calls)
        await self.update(click=unlink, user=456)
        await self.update(click=unlink, chat=-100, kind="group")
        self.assertEqual(len(self.panel.calls), calls)
        self.assertEqual(self.store.get("123"), LINK_TOKEN)
        await self.update(click=unlink)
        self.assertIsNone(self.store.get("123"))
        self.assertEqual(self.store.get("456"), "other-link")
        self.assertTrue(self.panel.linked)
        self.assertIn("Отзыв на панели не подтверждён", self.recorder.edits[-1][1])
        self.assertEqual(self.recorder.labels(), [])
        await self.update(click=unlink)
        self.assertEqual(len(self.panel.calls), calls + 1)
        # Simulate the administrator replacing the app/token and revoking the old link.
        self.panel.app_enabled = True
        self.panel.linked = False
        await self.update(text="/link " + PAIR)
        self.assertEqual(self.store.get("123"), LINK_TOKEN)
        await self.update(text="/start")
        self.assertIn("Vivobook", repr(self.recorder.labels()))

    async def test_disabled_app_unlink_command_and_no_broken_nodes_button(self):
        await self.pair_and_open()
        self.panel.app_enabled = False
        await self.update(text="/unlink")
        self.assertIsNone(self.store.get("123"))
        self.assertIn("Отзыв на панели не подтверждён", self.recorder.sent[-1][2])
        await self.update(text="/link " + PAIR)
        self.assertIn("ключ", self.recorder.sent[-1][2])
        self.assertIsNone(self.recorder.sent[-1][3])
        self.assertIsNone(self.store.get("123"))

    async def test_temporarily_disabled_app_keeps_link_until_explicit_unlink(self):
        await self.pair_and_open()
        self.panel.app_enabled = False
        await self.update(text="/start")
        self.assertEqual(self.store.get("123"), LINK_TOKEN)
        self.panel.app_enabled = True
        await self.update(text="/start")
        self.assertIn("Vivobook", repr(self.recorder.labels()))
        self.assertEqual(self.store.get("123"), LINK_TOKEN)

    async def test_uncertain_unlink_preserves_link(self):
        await self.pair_and_open()
        self.panel.unlink_error = ("APP_UNAUTHORIZED", 503)
        await self.update(text="/unlink")
        self.assertEqual(self.store.get("123"), LINK_TOKEN)
        self.assertIn("Результат операции неизвестен", self.recorder.sent[-1][2])

    async def test_console_requires_explicit_confirmation_and_generation(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Консоль"))
        await self.update(click=self.recorder.menu("Ввести команду"))
        await self.update(text="say hello")
        self.assertFalse(self.panel.commands)
        await self.update(click=self.recorder.menu("Подтвердить"))
        self.assertEqual(self.panel.commands[0][1]["generation"],GENERATION)
        self.assertEqual(self.panel.commands[0][1]["command"],"say hello")
        await self.update(click=self.recorder.menu("Проверить квитанцию"))
        self.assertIn("игровой результат не подтверждён",self.recorder.edits[-1][1])

    async def test_stale_generation_cannot_submit(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Управление"))
        await self.update(click=self.recorder.menu("Остановить"))
        self.panel.generation = "running:55555555-5555-4555-8555-555555555555"
        await self.update(click=self.recorder.menu("Да, остановить"))
        self.assertFalse(self.panel.commands)
        self.assertIn("Состояние сервера изменилось",self.recorder.edits[-1][1])

    async def test_unknown_write_outcome_receipt_not_automatic_retry(self):
        await self.pair_and_open()
        self.panel.failure = True
        await self.update(click=self.recorder.menu("Управление"))
        await self.update(click=self.recorder.menu("Остановить"))
        await self.update(click=self.recorder.menu("Да, остановить"))
        self.assertEqual(len(self.panel.commands),1)
        self.assertIn("Результат операции неизвестен",self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Проверить квитанцию"))
        self.assertEqual(len(self.panel.commands),1)

    async def test_logs_players_mod_action_and_unlink(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Логи"))
        await self.update(click=self.recorder.menu("2026-12-27"))
        self.assertIn("log content",self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Сессии"))
        await self.update(click=self.recorder.menu("Назад"))
        await self.update(click=self.recorder.menu("Игроки"))
        self.assertIn("Alex",self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Забанить"))
        await self.update(text="Alex")
        await self.update(click=self.recorder.menu("Подтвердить"))
        self.assertEqual(self.panel.commands[-1][1]["action"],"ban")
        await self.update(text="/unlink")
        self.assertFalse(self.panel.linked)
        self.assertIsNone(self.store.get("123"))

    async def test_legacy_log_session_path_is_accepted(self):
        await self.pair_and_open()
        self.panel.legacy = True
        await self.update(click=self.recorder.menu("Логи"))
        await self.update(click=self.recorder.menu("2026-12-27"))
        self.assertIn("log content", self.recorder.edits[-1][1])
        with self.assertRaises(PanelError):
            await self.client.logs(LINK_TOKEN, NODE, SERVER, "../other")

    async def test_player_action_without_player_list_grant(self):
        self.panel.ops.remove("players.view")
        await self.pair_and_open()
        self.assertNotIn("Игроки", repr(self.recorder.edits[-1][2]))
        await self.update(click=self.recorder.menu("Управление игроками"))
        await self.update(click=self.recorder.menu("Забанить"))
        await self.update(text="Alex")
        await self.update(click=self.recorder.menu("Подтвердить"))
        self.assertEqual(self.panel.commands[-1][1]["username"],"Alex")
        self.assertFalse(any(path.endswith("/players") for method,path in self.panel.calls))

    async def test_home_and_management_match_standalone_layout(self):
        await self.pair_and_open()
        self.assertEqual(self.recorder.labels(), [
            ["📊 Статус"], ["⚙️ Управление"], ["💻 Консоль", "👥 Игроки"],
            ["📜 Логи"], ["🔄 Обновить"], ["◀️ Серверы", "🏠 Узлы"],
        ])
        self.assertIn("🌩 Storm survival", self.recorder.edits[-1][1])
        self.assertIn("Аптайм: 30с · RAM: 1.0 МиБ", self.recorder.edits[-1][1])
        self.assertEqual(self.recorder.entities[-1][0].type, "bold")
        await self.update(click=self.recorder.menu("Управление"))
        self.assertEqual(self.recorder.labels(), [
            ["⏹ Остановить", "🔁 Перезапустить"], ["🔄 Обновить"], ["◀️ Назад"],
        ])
        await self.update(click=self.recorder.menu("Остановить"))
        self.assertEqual(self.recorder.labels(), [["⏹ Да, остановить", "❌ Отмена"]])
        abandoned = self.recorder.menu("Да, остановить")
        await self.update(click=self.recorder.menu("Отмена"))
        self.assertIn("⚙️ Управление", self.recorder.edits[-1][1])
        await self.update(click=abandoned)
        self.assertFalse(self.panel.commands)
        await self.update(click=self.recorder.menu("Назад"))
        self.assertEqual(self.recorder.labels()[-1], ["◀️ Серверы", "🏠 Узлы"])
        await self.update(click=self.recorder.menu("Серверы"))
        self.assertIn("Storm survival", repr(self.recorder.labels()))
        await self.update(click=self.recorder.menu("Узлы"))
        self.assertIn("Vivobook", repr(self.recorder.labels()))

    async def test_view_only_home_omits_all_ungranted_and_unsupported_controls(self):
        self.panel.ops = {"server.view"}
        await self.pair_and_open()
        self.assertEqual(self.recorder.labels(), [["📊 Статус"], ["🔄 Обновить"], ["◀️ Серверы", "🏠 Узлы"]])
        self.assertNotIn("Аптайм:", self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Статус"))
        self.assertIn("🟢 Работает", self.recorder.edits[-1][1])
        self.assertFalse(any(path.endswith("/metrics") for method, path in self.panel.calls))
        self.assertFalse(self.panel.commands)

    async def test_state_aware_management_controls_and_refresh(self):
        self.panel.runtime_state = "stopped"
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Управление"))
        self.assertEqual(self.recorder.labels()[0], ["▶️ Запустить"])
        self.assertNotIn("Остановить", repr(self.recorder.labels()))
        self.panel.runtime_state = "starting"
        await self.update(click=self.recorder.menu("Обновить"))
        self.assertEqual(self.recorder.labels(), [["🔄 Обновить"], ["◀️ Назад"]])
        self.assertIn("Запускается", self.recorder.edits[-1][1])
        self.assertFalse(self.panel.commands)

    async def test_offline_card_and_status_do_not_claim_stopped_or_zero(self):
        self.panel.online = False
        await self.pair_and_open()
        self.assertEqual(self.recorder.labels(), [["📊 Статус"], ["🔄 Обновить"], ["◀️ Серверы", "🏠 Узлы"]])
        self.assertIn("Узел недоступен", self.recorder.edits[-1][1])
        self.assertNotIn("Остановлен", self.recorder.edits[-1][1])
        await self.update(click=self.recorder.menu("Статус"))
        self.assertIn("Нет актуальных измерений", self.recorder.edits[-1][1])
        self.assertNotIn("Игроки: 0", self.recorder.edits[-1][1])
        self.assertFalse(any(path.endswith("/metrics") for method, path in self.panel.calls))

    async def test_optional_metrics_failure_and_stale_sample_are_not_process_failure(self):
        self.panel.metrics_error = ("WORKSPACE_UNAVAILABLE", 503)
        await self.pair_and_open()
        self.assertIn("🟢 Работает", self.recorder.edits[-1][1])
        self.assertIn("Нет актуальных измерений", self.recorder.edits[-1][1])
        self.panel.metrics_error = None
        self.panel.sample_state = "stopped"
        await self.update(click=self.recorder.menu("Обновить"))
        self.assertIn("Нет актуальных измерений", self.recorder.edits[-1][1])
        self.assertNotIn("Игроки: 0", self.recorder.edits[-1][1])

    async def test_bold_server_title_uses_native_entities_not_html(self):
        self.panel.name = "<b>🦇 Storm survival & </b>"
        await self.pair_and_open()
        heading = self.recorder.edits[-1][1].partition("\n")[0]
        self.assertEqual(heading, "🌩 <b>🦇 Storm survival & </b>")
        self.assertEqual(self.recorder.entities[-1][0].length, len(heading.encode("utf-16-le")) // 2)
        self.assertEqual(self.recorder.entities[-1][0].type, "bold")

    async def test_console_format_and_exit_cancel_pending_input(self):
        await self.pair_and_open()
        await self.update(click=self.recorder.menu("Консоль"))
        entity = self.recorder.entities[-1][-1]
        self.assertEqual(entity.type, "pre")
        first, _, body = self.recorder.edits[-1][1].partition("\n")
        self.assertEqual(entity.offset, len((first + "\n").encode("utf-16-le")) // 2)
        self.assertEqual(entity.length, len(body.encode("utf-16-le")) // 2)
        self.assertEqual(self.recorder.labels()[-1], ["❌ Выйти из консоли"])
        await self.update(click=self.recorder.menu("Ввести команду"))
        await self.update(click=self.recorder.menu("Выйти из консоли"))
        await self.update(text="say should not become a command")
        self.assertFalse(self.panel.commands)
        self.assertEqual(self.recorder.labels()[0], ["📊 Статус"])

    async def test_client_does_not_send_secrets_on_redirect_or_bad_uuid(self):
        self.panel.linked = True
        with self.assertRaises(PanelError):
            await self.client.status(LINK_TOKEN,NODE,"../../unrelated")
        with self.assertRaises(PanelError) as redirect:
            await self.client.request("GET", "/redirect", link=LINK_TOKEN)
        self.assertEqual(redirect.exception.code, "REDIRECT_REFUSED")
        self.assertNotIn(("GET", "should-not-be-requested"), self.panel.calls)
        with self.assertRaises(PanelError) as large:
            await self.client.request("GET", "/large", link=LINK_TOKEN)
        self.assertEqual(large.exception.code, "RESPONSE_TOO_LARGE")
        with self.assertRaises(PanelError) as error:
            await self.client.request("GET", "/invalid", link=LINK_TOKEN)
        self.assertNotIn("secret-looking", str(error.exception))

if __name__ == "__main__":
    unittest.main()
