"""
AI-пайплайн: все вызовы к внешним AI-сервисам.
"""

import json
import random
import asyncio
import httpx
from pathlib import Path
from openai import AsyncOpenAI

from config import (
    OPENAI_API_KEY,
    ANTHROPIC_API_KEY,
    REPLICATE_API_TOKEN,
    REMOVE_BG_API_KEY,
    APIFY_API_TOKEN,
    PINTEREST_FORMATS,
    SETS_COUNT_MIN,
    SETS_COUNT_MAX,
)

openai_client = AsyncOpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None


# ─────────────────────────────────────────────
# ШАГ 1: Генерация 200-500 заготовок крео
# ─────────────────────────────────────────────

def _build_formats_block() -> str:
    """Строит описание форматов для промпта."""
    lines = []
    for f in PINTEREST_FORMATS:
        lines.append(f"- {f['name']} (сложность {f['complexity']}): {f['desc']}")
    return "\n".join(lines)


async def generate_sets(niche: str, count: int = None) -> list[dict]:
    """
    Шаг 1: генерирует N заготовок крео для Pinterest по нише.
    Возвращает список dict'ов.
    """
    if count is None:
        count = random.randint(SETS_COUNT_MIN, SETS_COUNT_MAX)

    # Распределение по сложности: 40% lvl1, 35% lvl2, 20% lvl3, 5% lvl4
    weights = {1: 0.40, 2: 0.35, 3: 0.20, 4: 0.05}
    format_pool = []
    for fmt in PINTEREST_FORMATS:
        w = int(weights[fmt["complexity"]] * count)
        format_pool.extend([fmt["name"]] * w)
    random.shuffle(format_pool)
    format_pool = format_pool[:count] or [PINTEREST_FORMATS[0]["name"]] * count

    formats_block = _build_formats_block()

    system = (
        "Ты — эксперт по Pinterest-маркетингу. "
        "Генерируешь ТОЛЬКО валидный JSON без пояснений и без markdown."
    )

    user = f"""Ниша: {niche}

Форматы Pinterest которые нужно использовать:
{formats_block}

Распределение форматов для этой генерации (используй именно в таком количестве):
{json.dumps({f: format_pool.count(f) for f in set(format_pool)}, ensure_ascii=False)}

Сгенерируй ровно {count} заготовок крео. Каждая заготовка — объект:
{{
  "id": 1,
  "format": "название формата из списка",
  "complexity": 1,
  "title": "заголовок пина на английском",
  "niche": "{niche}",
  "items": [
    {{"type": "тип предмета", "description": "краткое описание без бренда"}}
  ],
  "bg_type": "color|location|pattern",
  "bg_idea": "идея фона (цвет или сцена)",
  "mood": "aesthetic|minimal|vibrant|dark|pastel"
}}

Верни JSON-массив: [{{"id":1,...}}, {{"id":2,...}}, ...]
Только JSON, без комментариев."""

    response = await openai_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.9,
        max_tokens=16000,
        response_format={"type": "json_object"},
    )

    raw = response.choices[0].message.content
    data = json.loads(raw)
    # GPT может вернуть {"sets": [...]} или просто [...]
    if isinstance(data, list):
        return data
    return data.get("sets") or data.get("items") or next(iter(data.values()), [])


# ─────────────────────────────────────────────
# ШАГ 2: Обогащение — цвета, стили, бренды
# ─────────────────────────────────────────────

async def enrich_sets(sets: list[dict]) -> list[dict]:
    """
    Шаг 2: к каждому сету добавляет конкретные бренды, цвета, стиль.
    Обрабатывает батчами по 50 штук для экономии токенов.
    """
    enriched = []
    batch_size = 50

    for i in range(0, len(sets), batch_size):
        batch = sets[i:i + batch_size]
        enriched_batch = await _enrich_batch(batch)
        enriched.extend(enriched_batch)

    return enriched


async def _enrich_batch(batch: list[dict]) -> list[dict]:
    system = (
        "Ты — стилист и байер. Делаешь аутфиты модными, стильными, брендовыми. "
        "Отвечаешь ТОЛЬКО валидным JSON без пояснений."
    )
    user = f"""Вот {len(batch)} заготовок крео. Для каждой добавь поля:
- "color_palette": список из 2-3 hex цветов (хорошо сочетаются)
- "style_tags": список из 2-4 тегов стиля (e.g. "minimalist", "streetwear", "coastal")
- "items_enriched": тот же список items но с добавленным полем "brand" (реальный бренд) и "color" (название цвета)
- "bg_color_hex": конкретный hex для фона (если bg_type=color)
- "headline": лаконичный текст на изображение, максимум 6 слов на английском
- "subtitle": зачем сохранить этот пин, максимум 11 слов
- "scene_prompt": конкретная фотореалистичная сцена, материал поверхности, направление света и палитра. Укажи спокойную область сверху под заголовок и свободную поверхность снизу для товаров

Заготовки:
{json.dumps(batch, ensure_ascii=False)}

Верни JSON-массив тех же объектов с добавленными полями. Только JSON."""

    response = await openai_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.7,
        max_tokens=8000,
        response_format={"type": "json_object"},
    )

    raw = response.choices[0].message.content
    data = json.loads(raw)
    if isinstance(data, list):
        return data
    return list(data.values())[0]


# ─────────────────────────────────────────────
# ШАГ 3: Парсинг фото товаров (Apify)
# ─────────────────────────────────────────────

async def parse_product_images(creo: dict, output_dir: Path) -> list[str]:
    """
    Шаг 3: для каждого айтема в крео находит фото через Apify.
    Сохраняет в output_dir, возвращает список путей.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    image_paths = []

    async with httpx.AsyncClient(timeout=60) as client:
        for item in creo.get("items_enriched", creo.get("items", [])):
            query = f"{item.get('brand', '')} {item.get('type', '')} {item.get('color', '')}".strip()
            paths = await _apify_image_search(client, query, output_dir, item["type"])
            image_paths.extend(paths)

    return image_paths


async def _apify_image_search(
    client: httpx.AsyncClient, query: str, output_dir: Path, item_type: str
) -> list[str]:
    """Запускает Apify Google Images Scraper и скачивает первые 3 фото."""
    # Запуск актора
    run_resp = await client.post(
        "https://api.apify.com/v2/acts/apify~google-images-scraper/runs",
        headers={"Authorization": f"Bearer {APIFY_API_TOKEN}"},
        json={
            "queries": query,
            "maxImagesPerQuery": 3,
            "imageType": "photo",
        },
    )
    run_data = run_resp.json()
    run_id = run_data["data"]["id"]

    # Ждём завершения (polling)
    for _ in range(30):
        await asyncio.sleep(3)
        status_resp = await client.get(
            f"https://api.apify.com/v2/actor-runs/{run_id}",
            headers={"Authorization": f"Bearer {APIFY_API_TOKEN}"},
        )
        status = status_resp.json()["data"]["status"]
        if status == "SUCCEEDED":
            break
        if status in ("FAILED", "ABORTED"):
            return []

    # Получаем результаты
    dataset_id = status_resp.json()["data"]["defaultDatasetId"]
    items_resp = await client.get(
        f"https://api.apify.com/v2/datasets/{dataset_id}/items",
        headers={"Authorization": f"Bearer {APIFY_API_TOKEN}"},
    )
    items = items_resp.json()

    # Скачиваем картинки
    paths = []
    for i, img_item in enumerate(items[:3]):
        url = img_item.get("imageUrl") or img_item.get("url")
        if not url:
            continue
        try:
            img_resp = await client.get(url)
            img_resp.raise_for_status()
            fname = output_dir / f"{item_type}_{i}.jpg"
            fname.write_bytes(img_resp.content)
            paths.append(str(fname))
        except Exception:
            continue

    return paths


# ─────────────────────────────────────────────
# ШАГ 4a: Удаление фона
# ─────────────────────────────────────────────

async def remove_background(image_path: str, output_path: str) -> str:
    """
    Удаляет фон через remove.bg API.
    Fallback: rembg локально если нет API-ключа.
    """
    if REMOVE_BG_API_KEY:
        return await _remove_bg_api(image_path, output_path)
    else:
        return _remove_bg_local(image_path, output_path)


async def _remove_bg_api(image_path: str, output_path: str) -> str:
    async with httpx.AsyncClient(timeout=30) as client:
        with open(image_path, "rb") as f:
            resp = await client.post(
                "https://api.remove.bg/v1.0/removebg",
                headers={"X-Api-Key": REMOVE_BG_API_KEY},
                files={"image_file": f},
                data={"size": "auto"},
            )
        resp.raise_for_status()
        Path(output_path).write_bytes(resp.content)
    return output_path


def _remove_bg_local(image_path: str, output_path: str) -> str:
    from rembg import remove
    from PIL import Image
    import io

    with open(image_path, "rb") as f:
        result = remove(f.read())
    img = Image.open(io.BytesIO(result))
    img.save(output_path, "PNG")
    return output_path


# ─────────────────────────────────────────────
# ШАГ 4b: Генерация фона через Replicate
# ─────────────────────────────────────────────

async def generate_background(creo: dict, output_path: str) -> str:
    """
    Генерирует фон/локацию через Replicate (FLUX).
    Возвращает путь к сохранённому изображению.
    """
    if creo.get("bg_type") == "color":
        # Простой цветной фон — делаем через Pillow, не тратим токены
        return _solid_color_bg(creo.get("bg_color_hex", "#F5F0EB"), output_path)

    prompt = (
        f"Pinterest aesthetic product photography background. "
        f"{creo.get('bg_idea', 'clean minimal background')}. "
        f"No people, no text, high quality, professional photography."
    )

    async with httpx.AsyncClient(timeout=120) as client:
        # Запуск предикшена
        resp = await client.post(
            "https://api.replicate.com/v1/predictions",
            headers={
                "Authorization": f"Token {REPLICATE_API_TOKEN}",
                "Content-Type": "application/json",
            },
            json={
                "version": "black-forest-labs/flux-schnell",
                "input": {
                    "prompt": prompt,
                    "width": 1024,
                    "height": 1024,
                    "num_outputs": 1,
                },
            },
        )
        prediction = resp.json()
        prediction_id = prediction["id"]

        # Ждём результат
        for _ in range(60):
            await asyncio.sleep(2)
            poll = await client.get(
                f"https://api.replicate.com/v1/predictions/{prediction_id}",
                headers={"Authorization": f"Token {REPLICATE_API_TOKEN}"},
            )
            p = poll.json()
            if p["status"] == "succeeded":
                img_url = p["output"][0]
                img_resp = await client.get(img_url)
                Path(output_path).write_bytes(img_resp.content)
                return output_path
            if p["status"] == "failed":
                break

    # Fallback: бежевый фон
    return _solid_color_bg("#F5F0EB", output_path)


def _solid_color_bg(hex_color: str, output_path: str) -> str:
    from PIL import Image
    hex_color = hex_color.lstrip("#")
    r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    img = Image.new("RGB", (1080, 1080), (r, g, b))
    img.save(output_path)
    return output_path


# ─────────────────────────────────────────────
# ШАГ 4c: Сборка холста
# ─────────────────────────────────────────────

def compose_canvas(
    bg_path: str,
    product_images: list[str],
    output_path: str,
    layout: str = "grid",
) -> str:
    """
    Собирает финальный холст: фон + товары без фона.
    layout: 'grid' | 'scattered' | 'single'
    """
    from PIL import Image

    canvas_size = (1080, 1080)
    canvas = Image.open(bg_path).convert("RGBA").resize(canvas_size)

    if not product_images:
        canvas.save(output_path)
        return output_path

    positions = _get_positions(layout, len(product_images), canvas_size)

    for img_path, (x, y, w, h) in zip(product_images, positions):
        try:
            product = Image.open(img_path).convert("RGBA")
            product = product.resize((w, h), Image.LANCZOS)
            canvas.paste(product, (x, y), product)
        except Exception:
            continue

    canvas.convert("RGB").save(output_path, "JPEG", quality=95)
    return output_path


def _get_positions(layout: str, count: int, canvas_size: tuple) -> list[tuple]:
    w, h = canvas_size
    if layout == "single" or count == 1:
        size = int(min(w, h) * 0.7)
        x = (w - size) // 2
        y = (h - size) // 2
        return [(x, y, size, size)]

    if layout == "grid" or count <= 4:
        cols = 2 if count > 1 else 1
        rows = (count + cols - 1) // cols
        item_w = w // cols - 40
        item_h = h // rows - 40
        positions = []
        for i in range(count):
            col = i % cols
            row = i // cols
            x = col * (w // cols) + 20
            y = row * (h // rows) + 20
            positions.append((x, y, item_w, item_h))
        return positions

    # scattered: случайные позиции
    import random
    item_size = int(min(w, h) * 0.35)
    return [
        (random.randint(0, w - item_size), random.randint(0, h - item_size), item_size, item_size)
        for _ in range(count)
    ]


# ─────────────────────────────────────────────
# ШАГ 5: Генерация описания к пину
# ─────────────────────────────────────────────

async def generate_description(creo: dict) -> str:
    """
    Генерирует Pinterest-описание + хэштеги для пина.
    """
    items_str = ", ".join(
        f"{i.get('brand', '')} {i.get('type', '')} {i.get('color', '')}".strip()
        for i in creo.get("items_enriched", creo.get("items", []))
    )

    response = await openai_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{
            "role": "user",
            "content": (
                f"Напиши Pinterest-описание для пина формата '{creo.get('format')}'.\n"
                f"Заголовок: {creo.get('title')}\n"
                f"Товары: {items_str}\n"
                f"Стиль: {', '.join(creo.get('style_tags', []))}\n\n"
                "Требования:\n"
                "- 2-3 предложения на английском\n"
                "- 5-10 релевантных хэштегов\n"
                "- Без лишних слов, Pinterest-тон\n"
                "Верни только текст описания с хэштегами."
            )
        }],
        temperature=0.8,
        max_tokens=300,
    )

    return response.choices[0].message.content.strip()
