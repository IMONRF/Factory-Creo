"""Keyless creative: one text brief, a scene layer and a product layer from Pollinations.

Layers like the ImageGen sample: an empty scene, a product group on white with the
background removed locally (rembg), then compose_editorial places them with text.
"""
import asyncio
import io
import json
from pathlib import Path
import re
import secrets
import time
from urllib.parse import quote

import httpx
from PIL import Image

TEXT_URL = "https://text.pollinations.ai/"
IMAGE_URL = "https://image.pollinations.ai/prompt/"
HEADERS = {"User-Agent": "CreoFactory/1.0 editorial creative"}
PHOTO_LOCK = asyncio.Lock()
TEXT_LOCK = asyncio.Lock()
PHOTO_DEADLINE = 170  # seconds of waiting for one image before giving up
_rembg_session = None


def retry_delay(response: httpx.Response | None) -> float:
    """Seconds to wait before the next try, read from the limit message when present."""
    if response is None:
        return 10
    try:
        return min(50, max(3, float(response.headers["Retry-After"])))
    except (KeyError, ValueError):
        pass
    found = re.search(r"[Rr]etry after (\d+)", response.text[:500])
    if found:
        return min(50, max(3, int(found.group(1)) + 1))
    return 46 if response.status_code == 402 else 10


def clean(value, fallback: str, limit: int) -> str:
    if isinstance(value, str):
        result = " ".join(value.split()).strip()
        if result:
            return result[:limit]
    return fallback


async def brief_for(niche: str) -> dict:
    prompt = (
        "Prepare one editorial product Pinterest pin for the topic " + json.dumps(niche, ensure_ascii=False) +
        ". Return one JSON object. In Polish: headline (up to 6 words), "
        "subtitle (up to 9 words), description (one helpful Pinterest sentence that mentions "
        "only the products below), labels (array of 2-3 short product names, 1-3 words each). "
        "In English: scene (one sentence: an empty real setting that matches the topic and its "
        "mood, e.g. season or holiday decor, with a clear table or shelf surface, no products on it) "
        "and products (array of 3 English descriptions, 4-8 words each, of real purchasable "
        "small items for this topic that stand on a table or shelf (no furniture, no rugs, no lamps "
        "taller than 50 cm), in the same order as labels, with material and color, no brands), "
        "and heights (array of 3 numbers: the usual real height of each product in centimetres, same order)."
    )
    # Free tier: one reply per 45 s per IP. Wait as told and retry; after a minute
    # fall back to the topic itself so the images can still be made.
    raw = {}
    deadline = time.monotonic() + 65
    async with TEXT_LOCK:
        async with httpx.AsyncClient(timeout=30, headers=HEADERS) as client:
            while True:
                response = None
                try:
                    response = await client.get(TEXT_URL + quote(prompt, safe=""), params={"json": "true"})
                    if response.is_success:
                        raw = response.json()
                except (httpx.HTTPError, ValueError):
                    raw = {}
                if isinstance(raw, dict) and raw.get("scene") and raw.get("products"):
                    break
                raw = {}
                delay = retry_delay(response) if response is not None and not response.is_success else 3
                if time.monotonic() + delay > deadline:
                    break
                await asyncio.sleep(delay)
    topic = niche[:1].upper() + niche[1:]
    headline = clean(raw.get("headline"), topic, 60)
    products = raw.get("products") if isinstance(raw.get("products"), list) else []
    labels = raw.get("labels") if isinstance(raw.get("labels"), list) else []
    heights = raw.get("heights") if isinstance(raw.get("heights"), list) else []
    items = []
    for i, english in enumerate(products[:3]):
        if not isinstance(english, str) or not english.strip():
            continue
        label = labels[i] if i < len(labels) and isinstance(labels[i], str) else english
        try:
            height = min(60.0, max(2.0, float(heights[i])))
        except (IndexError, TypeError, ValueError):
            height = 15.0
        items.append({"type": clean(label, english, 30), "prompt": clean(english, "", 80),
                      "height_cm": height})
    return {
        "id": 1,
        "niche": niche,
        "title": headline,
        "headline": headline,
        "subtitle": clean(raw.get("subtitle"), "", 75),
        "scene_prompt": clean(raw.get("scene"), niche, 450),
        "items": items,
        "description": clean(raw.get("description"), headline, 260),
    }


async def fetch_image(prompt: str, width: int, height: int) -> bytes:
    """One Pollinations image; waits through the free-tier limits (1 image / 45 s / IP)."""
    params = {"width": width, "height": height, "safe": "true", "seed": secrets.randbelow(2**30)}
    async with PHOTO_LOCK:
        deadline = time.monotonic() + PHOTO_DEADLINE
        async with httpx.AsyncClient(timeout=90, headers=HEADERS) as client:
            while True:
                try:
                    response = await client.get(IMAGE_URL + quote(prompt, safe=""), params=params)
                except httpx.HTTPError:
                    response = None
                if response is not None and response.is_success and \
                        response.headers.get("content-type", "").startswith("image/"):
                    break
                delay = retry_delay(response)
                if time.monotonic() + delay > deadline:
                    code = response.status_code if response is not None else "нет связи"
                    raise RuntimeError(f"Генератор фото сейчас перегружен ({code}).")
                await asyncio.sleep(delay)
    if len(response.content) > 10 * 1024 * 1024:
        raise RuntimeError("Генератор вернул слишком большой файл.")
    with Image.open(io.BytesIO(response.content)) as image:
        image.verify()
        if min(image.size) < 400:
            raise RuntimeError("Генератор вернул изображение слишком малого размера.")
    return response.content


async def generate_scene(brief: dict, directory: Path) -> Path:
    """Empty setting in the mood of the topic; products are added as a separate layer."""
    directory.mkdir(parents=True, exist_ok=True)
    prompt = (
        f"Vertical photoreal interior photograph, {brief['scene_prompt'].rstrip('.')}, "
        "the foreground surface in the lower third is clear and empty, "
        "quiet pale wall in the upper third, soft natural light, no people, no text"
    )
    path = directory / "scene.jpg"
    path.write_bytes(await fetch_image(prompt, 624, 936))
    return path


async def generate_products(brief: dict, directory: Path) -> Path:
    """Product group on white, background removed → transparent PNG."""
    directory.mkdir(parents=True, exist_ok=True)
    objects = "; ".join(item["prompt"] for item in brief["items"]) or brief["niche"]
    prompt = (
        f"Professional studio product photograph of {objects}, "
        "the items stand together as one small group side by side, front view from slightly above, "
        "isolated on a plain pure white background, soft light, photoreal, sharp, no text, no logo"
    )
    raw = await fetch_image(prompt, 936, 624)
    (directory / "products_raw.jpg").write_bytes(raw)
    cutout = await asyncio.to_thread(remove_background, raw)
    path = directory / "products.png"
    cutout.save(path)
    return path


def remove_background(data: bytes) -> Image.Image:
    global _rembg_session
    from rembg import new_session, remove
    if _rembg_session is None:
        _rembg_session = new_session("u2net")
    with Image.open(io.BytesIO(data)) as source:
        result = remove(source.convert("RGB"), session=_rembg_session)
    # The free generator stamps a small logo in the lower-right corner of every image;
    # drop that corner from the product layer so it is not pasted onto the scene as a sticker.
    alpha = result.getchannel("A")
    alpha.paste(0, (result.width - 190, result.height - 46, result.width, result.height))
    result.putalpha(alpha)
    if result.getbbox() is None or alpha.getextrema()[1] == 0:
        raise RuntimeError("Не удалось вырезать товары из фона.")
    return result


# ─────────────────────────────────────────────
# Codex engine: ImageGen through the local Codex CLI (ChatGPT subscription)
# ─────────────────────────────────────────────

CODEX_BIN = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
CODEX_IMAGES = Path.home() / ".codex/generated_images"
CODEX_TIMEOUT = 200
CODEX_LOCK = asyncio.Lock()


async def codex_layers(brief: dict, directory: Path) -> tuple[Path, Path]:
    """Asks Codex to draw the scene and a transparent product group; returns both paths."""
    directory.mkdir(parents=True, exist_ok=True)
    objects = "; ".join(item["prompt"] for item in brief["items"]) or brief["niche"]
    prompt = (
        "Use your image generation tool to create exactly two images, then copy them and stop.\n"
        f"Image 1: vertical 2:3 photoreal editorial background photograph: {brief['scene_prompt']} "
        "Keep the foreground table or shelf surface in the lower third clear and empty, and keep the "
        "upper third a quiet pale wall for a headline. No products in the foreground, no text.\n"
        f"Image 2: photoreal studio product cutout on a fully transparent background: {objects}. "
        "Arrange the items as one natural group side by side, front view from about 20 degrees above, "
        "same scale and soft light from the upper left. No text, no logos.\n"
        "Then run one shell command that copies image 1 to ./scene.png and image 2 to ./products.png "
        f"in the current directory (generated images are saved under {CODEX_IMAGES}). "
        "Do nothing else."
    )
    async with CODEX_LOCK:
        process = await asyncio.create_subprocess_exec(
            CODEX_BIN, "exec", "--skip-git-repo-check", "-s", "workspace-write",
            "-c", 'model_reasoning_effort="low"', "-C", str(directory), prompt,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        try:
            await asyncio.wait_for(process.communicate(), CODEX_TIMEOUT)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError("Codex не успел сделать картинки.")
    scene, products = directory / "scene.png", directory / "products.png"
    if not (scene.is_file() and products.is_file()):
        raise RuntimeError("Codex nie zapisał obu plików w katalogu sesji.")
    if any(path.is_symlink() for path in (scene, products)):
        raise RuntimeError("Warstwy obrazu muszą być plikami w katalogu sesji.")
    with Image.open(products) as layer:
        transparent = "A" in layer.getbands() and layer.getchannel("A").getextrema()[0] < 255
    if not transparent:
        (await asyncio.to_thread(remove_background, products.read_bytes())).save(products)
    return scene, products
