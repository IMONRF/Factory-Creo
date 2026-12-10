"""Run the original Telegram bot and FastAPI together on localhost."""
import asyncio
import os
import socket

from dotenv import load_dotenv
import uvicorn

load_dotenv(os.getenv("CREO_BOT_ENV", ".env"))

import main as api
from bot import bot as tg


async def run():
    info = await tg.bot.get_me()
    expected = os.getenv("CREO_EXPECTED_BOT", "").lstrip("@").lower()
    if expected and info.username.lower() != expected:
        raise RuntimeError("The token belongs to a different bot.")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        tg.API_BASE = f"http://127.0.0.1:{listener.getsockname()[1]}"
        api._bot_callback_url = f"http://127.0.0.1:{tg.CALLBACK_PORT}/internal/callback"
        server = uvicorn.Server(uvicorn.Config(api.app, log_level="warning", loop="asyncio"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if serving.done():
                    await serving
                await asyncio.sleep(.02)
            print(f"Connected @{info.username} | source={tg.EDITORIAL_SOURCE}", flush=True)
            await tg.main()
        finally:
            server.should_exit = True
            await serving


if __name__ == "__main__":
    asyncio.run(run())
