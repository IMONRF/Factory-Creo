"""Local integration checks with stubbed providers and Telegram transport."""
import io
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, SendMessage, SendPhoto
from aiogram.types import Message, Update
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "1:" + "a" * 35  # synthetic value for aiogram's format check
SECRET = "local-test-only"
OWNER = 1001
CAPTION = "Lampka i notes do domowego biura."


class TelegramStub(BaseSession):
    def __init__(self):
        super().__init__()
        self.messages = []
        self.photos = []
        self.alerts = []

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("Unexpected Telegram download")
        yield  # pragma: no cover

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, SendMessage):
            self.messages.append(method.text)
            return Message(message_id=100, date=datetime.now(timezone.utc),
                           chat={"id": method.chat_id, "type": "private"}, text=method.text).as_(bot)
        if isinstance(method, SendPhoto):
            photo = b"".join([chunk async for chunk in method.photo.read(bot)])
            with Image.open(io.BytesIO(photo)) as image:
                self.photos.append((image.format, image.size, method.caption))
        if isinstance(method, AnswerCallbackQuery):
            self.alerts.append(method.text)
        return True


def update(text, user_id=OWNER):
    message = {"message_id": 1, "date": 1, "chat": {"id": user_id, "type": "private"},
               "from": {"id": user_id, "is_bot": False, "first_name": "Test"}, "text": text}
    if text.startswith("/start"):
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": 6}]
    return Update.model_validate({"update_id": 1, "message": message})


async def brief(topic):
    return {"id": 1, "niche": topic, "headline": "Uporządkuj biurko", "subtitle": "Czas na porządek",
            "scene_prompt": "A clear writing desk", "items": [{"type": "Lampka", "prompt": "Desk lamp"}],
            "description": CAPTION}


def layer(name, folder):
    folder.mkdir(parents=True, exist_ok=True)
    source = ROOT / "assets" / name
    target = folder / name
    target.write_bytes(source.read_bytes())
    return target


class TestCreo(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        settings = patch.dict(os.environ, {
            "BOT_TOKEN": TOKEN, "ALLOWED_USER_ID": str(OWNER), "API_SECRET": SECRET,
            "SESSIONS_ROOT": str(Path(temp.name) / "sessions"),
            "FTP_VIRTUAL_USERS_FILE": str(Path(temp.name) / "ftp" / "users"),
            "CREO_ENABLE_FTP": "0", "CREO_EDITORIAL_SOURCE": "sample", "CREO_IMAGE_ENGINE": "classic",
            "CREO_GUEST_INVITE_FILE": "", "CREO_API_BASE": "http://api.test",
        })
        settings.start()
        cls.addClassCleanup(settings.stop)
        import main
        from bot import bot
        cls.api, cls.bot = main, bot

    async def test_health_validation_and_auth(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.api.app),
                                     base_url="http://api.test") as client:
            self.assertTrue((await client.get("/health")).json()["ok"])
            invalid = {"niche": "x", "tg_id": OWNER}
            self.assertEqual((await client.post("/creative/make", json=invalid)).status_code, 403)
            with patch.object(self.api, "API_SECRET", ""):
                self.assertEqual((await client.post("/creative/make", json=invalid)).status_code, 403)
            result = await client.post("/creative/make", json=invalid, headers={"X-Secret": SECRET})
            self.assertEqual(result.status_code, 422)
            self.assertIn("znaków", result.json()["detail"])

    async def test_codex_only_reads_session_layers(self):
        from core import classic

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = root / "session"
            previous_images = root / "generated_images" / "another_job"
            layer("desk-scene.png", previous_images)
            layer("product-group.png", previous_images)
            process = AsyncMock()
            with patch.object(classic, "CODEX_IMAGES", previous_images.parent), \
                 patch.object(classic.asyncio, "create_subprocess_exec", return_value=process):
                with self.assertRaisesRegex(RuntimeError, "katalogu sesji"):
                    await classic.codex_layers(await brief("Test"), session)
                self.assertEqual(list(session.iterdir()), [])
                layer("desk-scene.png", session).rename(session / "scene.png")
                layer("product-group.png", session).rename(session / "products.png")
                self.assertEqual(await classic.codex_layers(await brief("Test"), session),
                                 (session / "scene.png", session / "products.png"))

    async def test_polish_bot_to_jpeg(self):
        stub = TelegramStub()
        self.bot.bot.session = stub
        async def send(text, user=OWNER):
            await self.bot.dp.feed_update(self.bot.bot, update(text, user))
        await send("/start")
        await send("x")
        await send("Utwórz kreację")
        await send("/start", user=3)
        await send("Organizacja biurka", user=3)
        self.assertIn("Creo Factory", stub.messages[0])
        self.assertIn("znaków", stub.messages[1])
        self.assertIn("Wpisz temat", stub.messages[2])
        self.assertIn("Zaproszenie", stub.messages[3])
        self.assertEqual(len(stub.messages), 4)
        actual_client = httpx.AsyncClient
        def asgi_client(**kwargs):
            return actual_client(transport=httpx.ASGITransport(app=self.api.app), **kwargs)
        with patch.object(self.api, "brief_for", side_effect=brief), \
             patch.object(self.api, "generate_scene", side_effect=lambda _, folder: layer("desk-scene.png", folder)), \
             patch.object(self.api, "generate_products", side_effect=lambda _, folder: layer("product-group.png", folder)), \
             patch.object(self.bot.httpx, "AsyncClient", side_effect=asgi_client):
            await send("Organizacja  biurka")
            self.assertIn("Przygotowuję", stub.messages[-1])
            self.assertEqual(stub.photos, [("JPEG", (1000, 1500), CAPTION)])
            self.assertFalse(self.bot.busy)
        with patch.object(self.api, "brief_for", side_effect=RuntimeError("fixture")), \
             patch.object(self.bot.httpx, "AsyncClient", side_effect=asgi_client):
            await send("Organizacja biurka")
            self.assertIn("Nie udało się", stub.messages[-1])
            self.assertFalse(self.bot.busy)

    async def test_legacy_sample_cycle(self):
        headers = {"X-Secret": SECRET}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.api.app),
                                     base_url="http://api.test", headers=headers) as client:
            with patch.object(self.api, "_notify_bot", new_callable=AsyncMock) as notify:
                result = await client.post("/session/start", json={"tg_id": 7})
                self.assertEqual(result.status_code, 200)
                folder = result.json()["folder_name"]
                self.assertTrue((await client.post("/session/start", json={"tg_id": 7})).json()["resumed"])
                result = await client.post("/pipeline/generate", json={"folder_name": folder,
                                                                      "niche": "Desk Organization"})
                self.assertEqual(result.status_code, 200)
                async def advance(stage):
                    return await client.post("/pipeline/advance", json={"folder_name": folder, "stage": stage})
                self.assertEqual((await advance("to_process")).status_code, 409)
                for stage in ("to_enrich", "to_parse", "to_process"):
                    self.assertEqual((await advance(stage)).status_code, 200)
                with Image.open(self.api.session_manager.stage_path(folder, "05_final") / "creo_1.jpg") as photo:
                    self.assertEqual((photo.format, photo.size), ("JPEG", (1000, 1500)))
                self.assertEqual((await advance("finish")).status_code, 200)
                self.assertNotIn(folder, self.api.active_sessions)
                self.assertEqual(notify.await_args.args[1], "session_finished")


if __name__ == "__main__":
    unittest.main()
