"""
FastAPI сервер — основной оркестратор пайплайна.
Запуск: uvicorn main:app --host 0.0.0.0 --port 8000 --reload
"""

import asyncio
import json
import secrets
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Header, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from config import API_SECRET, SESSIONS_ROOT
from core.classic import brief_for, codex_layers, generate_products, generate_scene
from core.real import codex_place, codex_scene, compose_placed, find_products, products_kept
from core.session_manager import session_manager
from core.ftp_manager import ftp_manager
from core.editorial import (
    SOURCE as EDITORIAL_SOURCE, SAMPLE_NICHE, SAMPLE_DESCRIPTION,
    ILLUSTRATIVE_SAMPLE, compose_editorial, prepare_scene, prepare_subject,
)
from core.ai_pipeline import (
    generate_sets,
    enrich_sets,
    parse_product_images,
    remove_background,
    generate_background,
    compose_canvas,
    generate_description,
)

app = FastAPI(title="Creo Factory API")
FTP_ENABLED = os.getenv("CREO_ENABLE_FTP", "0") == "1"

# In-memory store для активных сессий (в продакшне → Redis)
# { folder_name: { "state": "...", "sets": [...], "ftp_pass": "...", ... } }
active_sessions: dict[str, dict] = {}


# ─────────────────────────────────────────────
# Схемы запросов
# ─────────────────────────────────────────────

class StartSessionRequest(BaseModel):
    tg_id: int

class NicheRequest(BaseModel):
    folder_name: str
    niche: str

class AdvanceRequest(BaseModel):
    folder_name: str
    stage: str   # "to_enrich" | "to_parse" | "to_process" | "finish"


# ─────────────────────────────────────────────
# Хелпер авторизации
# ─────────────────────────────────────────────

def check_secret(x_secret: str | None):
    if not API_SECRET or x_secret != API_SECRET:
        raise HTTPException(status_code=403, detail="Brak dostępu")


# ─────────────────────────────────────────────
# /session/start — кнопка «Начать работу»
# ─────────────────────────────────────────────

@app.post("/session/start")
async def start_session(req: StartSessionRequest, x_secret: str = Header(None)):
    check_secret(x_secret)

    # Проверяем нет ли уже активной сессии
    existing = session_manager.find_active(req.tg_id)
    if existing and existing not in active_sessions:
        session_manager.set_status(existing, "прервано")
        existing = None
    if existing:
        sess = active_sessions[existing]
        return {
            "folder_name": existing,
            "ftp_hint": ftp_hint(existing, sess["ftp_pass"]),
            "resumed": True,
        }

    # Создаём папку сессии
    sess_meta = session_manager.create(req.tg_id)
    folder_name = sess_meta["folder_name"]

    # Создаём FTP-пользователя
    ftp_pass = secrets.token_urlsafe(12)
    try:
        if FTP_ENABLED:
            ftp_manager.create_user(folder_name, ftp_pass, sess_meta["path"])
    except Exception as e:
        # Не падаем если vsftpd не настроен (локальная разработка)
        print(f"[FTP] Предупреждение: {e}")

    # Сохраняем в памяти
    active_sessions[folder_name] = {
        "tg_id": req.tg_id,
        "state": "awaiting_niche",
        "ftp_pass": ftp_pass,
        "path": sess_meta["path"],
        "sets": [],
        "enriched": [],
    }

    return {
        "folder_name": folder_name,
        "ftp_hint": ftp_hint(folder_name, ftp_pass),
        "resumed": False,
    }


# ─────────────────────────────────────────────
# /pipeline/generate — ниша → генерация сетов
# ─────────────────────────────────────────────

@app.post("/pipeline/generate")
async def pipeline_generate(req: NicheRequest, bg: BackgroundTasks, x_secret: str = Header(None)):
    check_secret(x_secret)

    sess = active_sessions.get(req.folder_name)
    if not sess:
        raise HTTPException(404, "Nie znaleziono sesji.")

    if sess["state"] != "awaiting_niche":
        raise HTTPException(409, "Temat został już podany.")
    if not 2 <= len(req.niche.strip()) <= 100:
        raise HTTPException(422, "Temat powinien mieć od 2 do 100 znaków.")
    if EDITORIAL_SOURCE == "sample" and req.niche.strip().casefold() not in {
        SAMPLE_NICHE.casefold(), "организация рабочего стола"
    }:
        raise HTTPException(422, "W trybie przykładowym wpisz Desk Organization.")
    sess["state"] = "generating"
    sess["niche"] = req.niche

    # Запускаем в фоне — бот получит колбэк когда готово
    bg.add_task(_run_generate, req.folder_name, req.niche)
    return {"status": "started", "message": "Генерация запущена"}


async def _run_generate(folder_name: str, niche: str):
    sess = active_sessions[folder_name]
    stage_path = session_manager.stage_path(folder_name, "01_sets")

    try:
        if EDITORIAL_SOURCE == "sample":
            sets = [dict(ILLUSTRATIVE_SAMPLE)]
        elif EDITORIAL_SOURCE == "classic":
            sets = [await brief_for(niche.strip())]
        else:
            sets = await generate_sets(niche, count=1 if EDITORIAL_SOURCE == "openai" else None)
        if not sets:
            raise RuntimeError("Не получено ни одной заготовки.")
        sess["sets"] = sets

        # Сохраняем на диск
        (stage_path / "sets.json").write_text(
            json.dumps(sets, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        sess["state"] = "sets_ready"

        # Уведомляем бота
        await _notify_bot(folder_name, "sets_ready", {
            "count": len(sets),
            "niche": niche,
        })

    except Exception as e:
        sess["state"] = "awaiting_niche"
        await _notify_bot(folder_name, "error", {"message": str(e)})


# ─────────────────────────────────────────────
# /pipeline/advance — кнопка «Дальше»
# ─────────────────────────────────────────────

@app.post("/pipeline/advance")
async def pipeline_advance(req: AdvanceRequest, bg: BackgroundTasks, x_secret: str = Header(None)):
    check_secret(x_secret)

    sess = active_sessions.get(req.folder_name)
    if not sess:
        raise HTTPException(404, "Nie znaleziono sesji.")

    transitions = {
        "to_enrich": ("sets_ready", "enriching", _run_enrich),
        "to_parse": ("enriched_ready", "parsing", _run_parse),
        "to_process": ("parsed_ready", "processing", _run_process),
        "finish": ("done", "finishing", _finish_session),
    }
    transition = transitions.get(req.stage)
    if transition is None:
        raise HTTPException(422, "Nieznany etap.")
    expected, pending, action = transition
    if sess["state"] != expected:
        raise HTTPException(409, "Etap już się rozpoczął albo przycisk jest nieaktualny.")
    # Reserve the transition before yielding to a worker or a repeated callback.
    sess["state"] = pending
    if req.stage == "finish":
        await action(req.folder_name)
    else:
        bg.add_task(action, req.folder_name)

    return {"status": "ok"}


# Шаг 2: обогащение цвета/бренды
async def _run_enrich(folder_name: str):
    sess = active_sessions[folder_name]
    sess["state"] = "enriching"
    stage_path = session_manager.stage_path(folder_name, "02_styled")

    try:
        enriched = sess["sets"] if EDITORIAL_SOURCE in {"sample", "classic"} else await enrich_sets(sess["sets"])
        if not enriched:
            raise RuntimeError("Не удалось подготовить стиль.")
        sess["enriched"] = enriched
        (stage_path / "enriched.json").write_text(
            json.dumps(enriched, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        sess["state"] = "enriched_ready"
        await _notify_bot(folder_name, "enriched_ready", {"count": len(enriched)})
    except Exception as e:
        sess["state"] = "sets_ready"
        await _notify_bot(folder_name, "error", {"message": str(e)})


# Шаг 3: парсинг фото
async def _run_parse(folder_name: str):
    sess = active_sessions[folder_name]
    sess["state"] = "parsing"
    stage_path = session_manager.stage_path(folder_name, "03_parsed")

    try:
        enriched = sess.get("enriched", sess.get("sets", []))
        # Парсим первые 50 (остальные по необходимости)
        for creo in enriched[:50]:
            creo_dir = stage_path / f"creo_{creo['id']}"
            if EDITORIAL_SOURCE == "off":
                await parse_product_images(creo, creo_dir)
            elif EDITORIAL_SOURCE == "classic":
                await generate_scene(creo, creo_dir)
            else:
                await prepare_subject(creo, creo_dir)

        sess["state"] = "parsed_ready"
        await _notify_bot(folder_name, "parsed_ready", {})
    except Exception as e:
        sess["state"] = "enriched_ready"
        await _notify_bot(folder_name, "error", {"message": str(e)})


# Шаг 4: обработка + сборка + описания
async def _run_process(folder_name: str):
    sess = active_sessions[folder_name]
    sess["state"] = "processing"

    parsed_root = session_manager.stage_path(folder_name, "03_parsed")
    processed_root = session_manager.stage_path(folder_name, "04_processed")
    final_root = session_manager.stage_path(folder_name, "05_final")
    processed_root.mkdir(exist_ok=True)
    final_root.mkdir(exist_ok=True)

    enriched = sess.get("enriched", sess.get("sets", []))

    files: list[dict] = []
    try:
        for creo in enriched[:50]:
            creo_id = creo["id"]
            creo_dir = parsed_root / f"creo_{creo_id}"
            proc_dir = processed_root / f"creo_{creo_id}"
            proc_dir.mkdir(exist_ok=True)

            canvas_path = final_root / f"creo_{creo_id}.jpg"
            if EDITORIAL_SOURCE == "classic":
                await asyncio.to_thread(compose_editorial, creo, creo_dir / "scene.jpg", None, canvas_path)
            elif EDITORIAL_SOURCE != "off":
                scene = await prepare_scene(creo, proc_dir)
                await asyncio.to_thread(compose_editorial, creo, scene, creo_dir / "products.png", canvas_path)
            else:
                product_pngs = []
                for img_path in sorted(creo_dir.glob("*.jpg")):
                    out = proc_dir / (img_path.stem + "_nobg.png")
                    try:
                        await remove_background(str(img_path), str(out))
                        product_pngs.append(str(out))
                    except Exception:
                        continue
                bg_path = proc_dir / "bg.jpg"
                await generate_background(creo, str(bg_path))
                compose_canvas(str(bg_path), product_pngs, str(canvas_path))

            if EDITORIAL_SOURCE == "classic":
                description = creo["description"]
            elif EDITORIAL_SOURCE == "sample":
                description = SAMPLE_DESCRIPTION
            else:
                description = await generate_description(creo)
            description_path = final_root / f"creo_{creo_id}.txt"
            description_path.write_text(description, encoding="utf-8")
            files.append({"file": canvas_path.name, "description": description_path.name})

        if not files:
            raise RuntimeError("Креативы не собраны.")
        sess["state"] = "done"
        await _notify_bot(folder_name, "processing_done", {"files": files, "source": EDITORIAL_SOURCE})

    except Exception as e:
        sess["state"] = "parsed_ready"
        await _notify_bot(folder_name, "error", {"message": str(e)})


# ─────────────────────────────────────────────
# Завершение сессии
# ─────────────────────────────────────────────

async def _finish_session(folder_name: str):
    # Убиваем FTP
    try:
        if FTP_ENABLED:
            ftp_manager.remove_user(folder_name)
    except Exception as e:
        print(f"[FTP] Ошибка удаления юзера: {e}")

    # Переименовываем папку на статус «готово»
    try:
        new_name = session_manager.finish(folder_name)
    except Exception as e:
        print(f"[Session] Ошибка переименования: {e}")
        new_name = folder_name

    # Чистим из памяти
    active_sessions.pop(folder_name, None)

    await _notify_bot(folder_name, "session_finished", {"new_folder": new_name})


# ─────────────────────────────────────────────
# /session/ftp — получить FTP-данные
# ─────────────────────────────────────────────

@app.get("/session/ftp/{folder_name}")
async def get_ftp_info(folder_name: str, x_secret: str = Header(None)):
    check_secret(x_secret)
    sess = active_sessions.get(folder_name)
    if not sess:
        raise HTTPException(404, "Nie znaleziono sesji.")
    return {"hint": ftp_hint(folder_name, sess["ftp_pass"])}


def ftp_hint(folder_name: str, password: str) -> str:
    if not FTP_ENABLED:
        return "Gotowa kreacja pojawi się na tym czacie."
    return ftp_manager.filezilla_hint(folder_name, password)


# ─────────────────────────────────────────────
# Колбэк → бот (внутренний)
# ─────────────────────────────────────────────

# В Docker контейнеры общаются по имени сервиса из docker-compose.yml
# Локально (DEV_MODE) используем 127.0.0.1
_bot_callback_url = os.getenv("CREO_CALLBACK_URL") or (
    "http://127.0.0.1:8001/internal/callback"
    if os.getenv("DEV_MODE")
    else "http://bot:8001/internal/callback"
)

async def _notify_bot(folder_name: str, event: str, data: dict):
    """Шлёт событие боту через внутренний HTTP."""
    import httpx
    payload = {"folder_name": folder_name, "event": event, "data": data}
    try:
        async with httpx.AsyncClient(timeout=90 if event == "processing_done" else 10) as c:
            response = await c.post(_bot_callback_url, json=payload, headers={"X-Secret": API_SECRET})
            response.raise_for_status()
            print(f"[Bot] {event}: HTTP {response.status_code}", flush=True)
    except Exception as e:
        print(f"[Notify] Бот недоступен: {e}")


# ─────────────────────────────────────────────
# /creative/make — тема → один готовый креатив за один запрос
# ─────────────────────────────────────────────

class CreativeRequest(BaseModel):
    tg_id: int
    niche: str


@app.post("/creative/make")
async def make_creative(req: CreativeRequest, x_secret: str = Header(None)):
    check_secret(x_secret)
    niche = " ".join(req.niche.split())
    if not 2 <= len(niche) <= 100:
        raise HTTPException(422, "Temat powinien mieć od 2 do 100 znaków.")
    folder = session_manager.create(req.tg_id)["folder_name"]
    try:
        brief = await brief_for(niche)
        layers = session_manager.stage_path(folder, "03_parsed") / "creo_1"
        scene = products = None
        engine = os.getenv("CREO_IMAGE_ENGINE")
        if engine == "real":
            # Real product photos (Apify) and a Codex scene drawn around them.
            products = await find_products(brief, layers)
            if products is not None:
                try:
                    scene = await codex_scene(brief, products, layers)
                except Exception as e:
                    print(f"[Creative] Codex scene failed, using Pollinations: {type(e).__name__}", flush=True)
                    scene = await generate_scene(brief, layers)
        (session_manager.stage_path(folder, "01_sets") / "sets.json").write_text(
            json.dumps([brief], ensure_ascii=False, indent=2), encoding="utf-8")
        if scene is None and engine in {"codex", "real"}:
            try:
                scene, products = await codex_layers(brief, layers)
            except Exception as e:
                print(f"[Creative] Codex failed, using Pollinations: {type(e).__name__}", flush=True)
        if scene is None:
            scene = await generate_scene(brief, layers)
            products = await generate_products(brief, layers) if brief["items"] else None
        final = session_manager.stage_path(folder, "05_final")
        placed = None
        if engine == "real" and products is not None and scene is not None and scene.suffix == ".png":
            # Products set into the scene by Codex; kept only if they still look like the real photos.
            try:
                candidate = await codex_place(brief, scene, layers)
                if await asyncio.to_thread(products_kept, brief, candidate):
                    placed = candidate
            except Exception as e:
                print(f"[Creative] placing failed, pasting the photos: {type(e).__name__}", flush=True)
        if placed is not None:
            await asyncio.to_thread(compose_placed, brief, placed, final / "creo_1.jpg")
        else:
            await asyncio.to_thread(compose_editorial, brief, scene, products, final / "creo_1.jpg")
        (final / "creo_1.txt").write_text(brief["description"], encoding="utf-8")
    except Exception as e:
        print(f"[Creative] failed: {type(e).__name__}", flush=True)
        try:
            session_manager.set_status(folder, "ошибка")
        except OSError:
            pass
        raise HTTPException(502, "Nie udało się przygotować kreacji.") from e
    done = session_manager.finish(folder)
    final = (session_manager.stage_path(done, "05_final")).resolve()
    return {
        "photo": str(final / "creo_1.jpg"),
        "headline": brief["headline"],
        "description": brief["description"],
    }


# ─────────────────────────────────────────────
# Health
# ─────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"ok": True, "sessions": len(active_sessions)}
