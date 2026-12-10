"""Generate scene and product layers and lay out a vertical Pinterest creative."""
import base64
import os
from pathlib import Path
import shutil

import httpx
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from config import OPENAI_API_KEY

SOURCE = os.getenv("CREO_EDITORIAL_SOURCE", "off")
if SOURCE not in {"off", "sample", "openai", "classic"}:
    raise ValueError("CREO_EDITORIAL_SOURCE must be off, sample, openai, or classic")

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SAMPLE_NICHE = "Desk Organization"
SAMPLE_DESCRIPTION = (
    "Three small upgrades for a tidier desk: a catchall tray, a ceramic pen cup, "
    "and a cable clip. Keep everyday essentials in reach without crowding your workspace."
)
ILLUSTRATIVE_SAMPLE = {
    "id": 1,
    "niche": SAMPLE_NICHE,
    "title": "A tidier desk",
    "format": "Starter Pack",
    "items": [
        {"type": "catchall tray", "description": "Terracotta tray with keys"},
        {"type": "ceramic pen cup", "description": "Sage ceramic cup with pencils"},
        {"type": "cable clip", "description": "Sand silicone cable clip with a USB-C cable"},
    ],
    "headline": "A tidier desk",
    "subtitle": "Three small upgrades for everyday order.",
}

async def image_layer(prompt: str, target: Path, *, transparent: bool) -> None:
    if SOURCE == "sample":
        asset = "product-group.png" if transparent else "desk-scene.png"
        shutil.copyfile(ASSETS / asset, target)
        return
    if not OPENAI_API_KEY:
        raise RuntimeError("Укажи OPENAI_API_KEY для генерации изображений.")
    payload = {
        "model": os.getenv("CREO_IMAGE_MODEL") or "gpt-image-2.5-flare",
        "prompt": prompt,
        "size": "1536x1024" if transparent else "1024x1536",
        "background": "transparent" if transparent else "opaque",
        "output_format": "png",
        "quality": os.getenv("CREO_IMAGE_QUALITY", "medium"),
        "n": 1,
    }
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post("https://api.openai.com/v1/images/generations",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"}, json=payload)
    if not response.is_success:
        raise RuntimeError(f"Генерация изображений OpenAI вернула HTTP {response.status_code}.")
    data = base64.b64decode(response.json()["data"][0]["b64_json"], validate=True)
    target.write_bytes(data)

async def prepare_subject(brief: dict, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    items = brief.get("items_enriched") or brief["items"]
    product_notes = "; ".join(
        f"{i['type']} – {i.get('description', '')}, {i.get('color', '')}" for i in items[:3]
    )
    prompt = (
        f"Editorial product photography, subject cutout for niche {brief.get('niche', '')}. "
        f"Visually recognizable items: {product_notes}. Render a cohesive group of objects "
        "in a wide triangular arrangement, same scale and camera angle, front view from "
        "20 degrees above, light from the upper left. True transparent background, "
        "sharp unclipped edges, no labels, logos or words."
    )
    path = directory / "products.png"
    await image_layer(prompt, path, transparent=True)
    with Image.open(path) as subject:
        if "A" not in subject.getbands() or subject.getchannel("A").getextrema()[0] == 255:
            raise RuntimeError("Слой товаров пришёл без прозрачного фона.")
    return path

async def prepare_scene(brief: dict, directory: Path) -> Path:
    prompt = (
        f"Vertical photographic background plate for {brief.get('niche', '')}. "
        f"Scene and palette: {brief.get('scene_prompt') or brief.get('bg_idea', 'warm neutral interior')}. "
        "Subject camera is from the front and 20 degrees above, soft light from upper left. "
        "Keep the top third quiet and pale for dark typography, and leave the lower "
        "table or floor empty for separately composited products. No products, text, watermarks or frames."
    )
    path = directory / "scene.png"
    await image_layer(prompt, path, transparent=False)
    return path

def font(role: str, size: int) -> ImageFont.FreeTypeFont:
    names = {
        "headline": ("Georgia Italic.ttf", "DejaVuSerif-Italic.ttf"),
        "body": ("Avenir Next.ttc", "DejaVuSans.ttf"),
        "label": ("Avenir Next.ttc", "DejaVuSans-Bold.ttf"),
    }
    for name in names[role]:
        for parent in (Path("/System/Library/Fonts/Supplemental"), Path("/System/Library/Fonts"),
                       Path("/usr/share/fonts/truetype/dejavu")):
            path = parent / name
            if path.is_file():
                return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)

def fitted_text(draw: ImageDraw.ImageDraw, text: str, role: str, position: tuple[int, int],
                size: int, max_width: int) -> None:
    ink = "#213B2C"
    text = " ".join(text.split())
    for point_size in range(size, 17, -2):
        face = font(role, point_size)
        if draw.textlength(text, font=face) <= max_width:
            draw.text(position, text, font=face, anchor="mm", fill=ink)
            return
    lines = []
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=face) > max_width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    x, y = position
    for i, line in enumerate(lines[:2]):
        draw.text((x, y + (i - 0.5) * 23), line, font=face, anchor="mm", fill=ink)

def fade(canvas: Image.Image, top: int, height: int, start: int, end: int) -> None:
    gradient = Image.new("L", (1, height))
    gradient.putdata([round(start + (end - start) * i / (height - 1)) for i in range(height)])
    wash = Image.new("RGBA", (canvas.width, height), "#FCF5E6")
    wash.putalpha(gradient.resize(wash.size))
    canvas.alpha_composite(wash, (0, top))

def compose_editorial(brief: dict, scene: Path, subjects: Path | None, output: Path) -> None:
    """Place a photographic hero, use a negative-space title, and label the items."""
    with Image.open(scene) as source:
        canvas = ImageOps.fit(source.convert("RGBA"), (1000, 1500), Image.Resampling.LANCZOS)
    fade(canvas, 0, 625, 220, 0)
    if subjects is None:
        place_title(canvas, brief)
        save_jpg(canvas, output)
        return
    with Image.open(subjects) as source:
        subject = source.convert("RGBA")
    crop = subject.getbbox(alpha_only=True)
    if crop is None:
        raise ValueError("Слой товаров пуст.")
    subject = subject.crop(crop)
    # Fit into 860 x 620 both ways: small generated layers are enlarged, large ones reduced.
    scale = min(860 / subject.width, 620 / subject.height)
    subject = subject.resize((round(subject.width * scale), round(subject.height * scale)),
                             Image.Resampling.LANCZOS)
    fade(canvas, 1270, 230, 0, 225)
    x = (1000 - subject.width) // 2
    y = 1284 - subject.height
    shadow = Image.new("L", canvas.size)
    shadow.paste(subject.getchannel("A"), (x+4, y+6))
    shadow = shadow.filter(ImageFilter.GaussianBlur(12)).point(lambda a: a // 5)
    shade = Image.new("RGBA", canvas.size, "#3A2412")
    shade.putalpha(shadow)
    canvas.alpha_composite(shade)
    canvas.alpha_composite(subject, (x, y))

    place_title(canvas, brief)
    draw = ImageDraw.Draw(canvas)
    draw.line(((84, 1347), (916, 1347)), fill="#9E9B86", width=1)
    names = [i["type"].capitalize() for i in (brief.get("items_enriched") or brief["items"])[:3]]
    for i, name in enumerate(names):
        center = round(86 + (i + 0.5) * 828 / len(names))
        fitted_text(draw, name, "label", (center, 1394), 25, 245)
    save_jpg(canvas, output)


def place_title(canvas: Image.Image, brief: dict) -> None:
    draw = ImageDraw.Draw(canvas)
    fitted_text(draw, brief.get("headline") or brief["title"], "headline", (500, 273), 109, 860)
    if brief.get("subtitle"):
        fitted_text(draw, brief["subtitle"], "body", (500, 383), 30, 850)


def save_jpg(canvas: Image.Image, output: Path) -> None:
    temp = output.with_suffix(".tmp")
    canvas.convert("RGB").save(temp, format="JPEG", quality=94, optimize=True)
    temp.replace(output)
