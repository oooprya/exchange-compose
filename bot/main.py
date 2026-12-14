import asyncio
import logging
from config import TELEGRAM_TOKEN
from aiogram.client.bot import DefaultBotProperties
from aiogram.enums import ParseMode

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.enums.parse_mode import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from handlers import router


async def main():
    # await on_startup()
    try:
        bot = Bot(token=TELEGRAM_TOKEN, default=DefaultBotProperties(
            parse_mode=ParseMode.HTML))
        dp = Dispatcher(storage=MemoryStorage())
        dp.include_router(router)
        try:
            await bot.delete_webhook(drop_pending_updates=True)
        except TelegramUnauthorizedError:
            logging.error("Telegram TOKEN is invalid or revoked. Update TOKEN in .env and recreate the telegram_bot container.")
            await bot.session.close()
            return
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
