"""
Creo Factory — Telegram bot.
Path: the user sends a topic → the bot replies with one finished creative (JPG + description).
No stage buttons: the server runs the whole pipeline in one request.

Environment (.env):
  BOT_TOKEN=...
  ALLOWED_USER_ID=
  API_SECRET=
"""

import asyncio
import sys
import os
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, Message, ReplyKeyboardRemove
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, ALLOWED_USER_ID, API_SECRET, SESSIONS_ROOT
from bot.guest import is_guest, redeem

if not BOT_TOKEN or not ALLOWED_USER_ID or not API_SECRET:
    raise SystemExit("Uzupełnij BOT_TOKEN, ALLOWED_USER_ID i API_SECRET w pliku .env.")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
dp = Dispatcher(storage=MemoryStorage())

API_BASE = os.getenv("CREO_API_BASE", "http://127.0.0.1:8000")
CALLBACK_HOST = os.getenv("CREO_CALLBACK_HOST", "127.0.0.1")
CALLBACK_PORT = int(os.getenv("CREO_CALLBACK_PORT", "8001"))
EDITORIAL_SOURCE = os.getenv("CREO_EDITORIAL_SOURCE", "classic")
HEADERS = {"X-Secret": API_SECRET}
OLD_START_BUTTONS = {"🚀 Начать работу", "Utwórz kreację"}

busy: set[int] = set()   # users whose creative is being prepared right now


def allowed(user_id: int) -> bool:
    return user_id == ALLOWED_USER_ID or is_guest(user_id)


TOPIC_PROMPT = (
    "Wpisz temat w jednej wiadomości, np. „Kącik do czytania”. "
    "Otrzymasz gotową kreację z opisem."
)


# ─────────────────────────────────────────────
# /start (also redeems the guest invitation)
# ─────────────────────────────────────────────

@dp.message(CommandStart())
async def cmd_start(msg: Message, command: CommandObject):
    if msg.chat.type != "private":
        return
    user_id = msg.from_user.id
    if not allowed(user_id):
        if not command.args or not redeem(user_id, command.args):
            await msg.answer("Zaproszenie wygasło albo zostało już użyte.")
            return
    await msg.answer(f"Cześć! Tu Creo Factory.\n\n{TOPIC_PROMPT}", reply_markup=ReplyKeyboardRemove())


# ─────────────────────────────────────────────
# Topic → one creative
# ─────────────────────────────────────────────

@dp.message(F.text & ~F.text.startswith("/"))
async def receive_topic(msg: Message):
    if msg.chat.type != "private" or not allowed(msg.from_user.id):
        return
    user_id = msg.from_user.id
    if msg.text in OLD_START_BUTTONS:
        await msg.answer(TOPIC_PROMPT, reply_markup=ReplyKeyboardRemove())
        return
    topic = " ".join(msg.text.split())
    if not 2 <= len(topic) <= 100:
        await msg.answer("Temat powinien mieć od 2 do 100 znaków.")
        return
    if user_id in busy:
        await msg.answer("Poprzednia kreacja jest jeszcze w przygotowaniu. Proszę chwilę poczekać.")
        return

    busy.add(user_id)
    progress = typing = None
    try:
        progress = await msg.answer(f"Przygotowuję kreację na temat „{topic}”. Może to potrwać kilka minut.")
        typing = asyncio.create_task(keep_uploading(msg.chat.id))
        async with httpx.AsyncClient(timeout=480) as c:
            response = await c.post(f"{API_BASE}/creative/make",
                                    json={"tg_id": user_id, "niche": topic}, headers=HEADERS)
        if response.status_code != 200:
            raise RuntimeError(f"Creative API returned HTTP {response.status_code}")
        result = response.json()
        photo = checked_output(result["photo"])
        await bot.send_photo(msg.chat.id, FSInputFile(photo), caption=result["description"][:1024])
    except Exception as e:
        print(f"[Bot] creative failed: {type(e).__name__}", flush=True)
        await msg.answer("Nie udało się przygotować kreacji. Spróbuj ponownie za chwilę.")
    finally:
        if typing is not None:
            typing.cancel()
        busy.discard(user_id)
        if progress is not None:
            try:
                await progress.delete()
            except TelegramBadRequest:
                pass


async def keep_uploading(chat_id: int) -> None:
    """Shows «sending photo…» in the chat header while the creative is prepared."""
    while True:
        try:
            await bot.send_chat_action(chat_id, ChatAction.UPLOAD_PHOTO)
        except Exception:
            pass
        await asyncio.sleep(4.5)


def checked_output(path: str) -> Path:
    root = Path(SESSIONS_ROOT).resolve()
    photo = Path(path).resolve()
    if root not in photo.parents or photo.suffix != ".jpg" or not photo.is_file():
        raise ValueError("Invalid output file")
    return photo


# ─────────────────────────────────────────────
# Buttons left in the chat by earlier versions
# ─────────────────────────────────────────────

@dp.callback_query()
async def old_button(cq: CallbackQuery):
    await cq.answer("Ten przycisk jest nieaktualny. Wpisz temat w wiadomości.", show_alert=True)
    try:
        await cq.message.edit_reply_markup(reply_markup=None)
    except (TelegramBadRequest, AttributeError):
        pass


# ─────────────────────────────────────────────
# Internal callback endpoint (kept for the old multi-stage API; the bot ignores its events)
# ─────────────────────────────────────────────

async def handle_callback(request: web.Request) -> web.Response:
    if not API_SECRET or request.headers.get("X-Secret") != API_SECRET:
        return web.Response(status=403)
    return web.Response(status=200)


async def main():
    callback_app = web.Application()
    callback_app.router.add_post("/internal/callback", handle_callback)
    runner = web.AppRunner(callback_app)
    await runner.setup()
    site = web.TCPSite(runner, CALLBACK_HOST, CALLBACK_PORT)
    await site.start()
    print(f"[Bot] Callback server started on {CALLBACK_PORT}", flush=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
