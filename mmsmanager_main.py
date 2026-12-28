"""Connected-only Telegram polling entry point."""
import logging
import os
from pathlib import Path

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from handlers.mmsmanager import ConnectedUI
from services.mmsmanager import ConnectedSettings, LinkStore, MMSClient


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    # Do not log request payloads, tokens or linkage codes.
    settings = ConnectedSettings.from_env(Path(__file__).resolve().parent)
    store = LinkStore(settings.state_dir)
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN must be configured")
    bot = Bot(token=token)
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=25, connect=5, sock_read=15),
            trust_env=False,
            connector=aiohttp.TCPConnector(ssl=settings.ssl_context()),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as session:
            ui = ConnectedUI(MMSClient(session, settings), store)
            dispatcher = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation())
            dispatcher.include_router(ui.router)
            # No standalone startup hooks or tasks are registered here.
            await dispatcher.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        await bot.session.close()
