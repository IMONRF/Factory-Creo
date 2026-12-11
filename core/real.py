"""Real product photos: Apify finds them, rembg cuts them out, Codex draws the scene around them.

Order follows "Instrukcja SOP" in Creo_Factory_Pinterest:
  1-2. brief_for() picks the topic and the products (core/classic.py)
  3.   find_products(): real photos from Google Images through Apify, product cut out
  4.   brief_for() also writes the headline and description
  5.   codex_scene(): Codex draws an empty scene in the camera angle and light of the photos;
       compose_editorial() places the unchanged photos on it with a soft shadow
  6.   publication is done by a person
The product photos are never redrawn, so the products always look like the real ones.
"""
import asyncio
import io
from pathlib import Path

import httpx
from PIL import Image, ImageStat

from config import APIFY_API_TOKEN
from core.classic import CODEX_BIN, CODEX_LOCK, CODEX_TIMEOUT, CODEX_IMAGES

APIFY_URL = "https://api.apify.com/v2/acts/johnvc~google-images-api/run-sync-get-dataset-items"
CANDIDATES = 8          # photos checked per product
# Stock photo sites put watermarks on their previews.
STOCK = ("ftcdn", "shutterstock", "istockphoto", "alamy", "dreamstime", "depositphotos", "123rf",
         "vecteezy", "freepik", "gettyimages", "pond5", "canstockphoto", "stock.adobe", "pngtree")
MAX_BYTES = 10 * 1024 * 1024
_session = None


async def search_photos(query: str) -> list[dict]:
    """Google Images results for one product query (Apify, free plan credits)."""
    if not APIFY_API_TOKEN:
        raise RuntimeError("Brak APIFY_API_TOKEN w .env.")
    async with httpx.AsyncClient(timeout=150) as client:
        response = await client.post(
            APIFY_URL,
            headers={"Authorization": f"Bearer {APIFY_API_TOKEN}"},
            json={"queries": [query], "maxResultsPerQuery": 20},
        )
        response.raise_for_status()
        items = response.json()
    found = []
    for i in items:
        url = isinstance(i, dict) and (i.get("imageUrl") or i.get("url"))
        page = isinstance(i, dict) and (i.get("link") or "")
        if url and not any(s in (url + page).lower() for s in STOCK):
            found.append(i)
    return found


def white_border(image: Image.Image) -> float:
    """Share of near-white pixels along the edges: product shots on white score high."""
    small = image.convert("L").resize((120, 120))
    pixels = small.load()
    edge = [pixels[x, y] for x in range(120) for y in (0, 1, 118, 119)]
    edge += [pixels[x, y] for y in range(120) for x in (0, 1, 118, 119)]
    return sum(p > 235 for p in edge) / len(edge)


def title_match(item: dict, words: list[str]) -> float:
    """Share of the product's key words found in the photo title or page address."""
    text = f"{item.get('title', '')} {item.get('link', '')}".lower()
    return sum(w in text for w in words) / len(words) if words else 0


async def best_photo(results: list[dict], words: list[str] | None = None) -> tuple[bytes, dict] | None:
    """Downloads the candidates and keeps the clearest product shot that matches the product."""
    words = words or []
    results = sorted(results, key=lambda i: -title_match(i, words))
    best = None
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 CreoFactory"}) as client:
        for item in results[:CANDIDATES]:
            url = item.get("imageUrl") or item.get("url")
            try:
                response = await client.get(url)
                response.raise_for_status()
                data = response.content
                if len(data) > MAX_BYTES:
                    continue
                with Image.open(io.BytesIO(data)) as image:
                    image.load()
                    if min(image.size) < 300:
                        continue
                    score = white_border(image) + min(image.size) / 4000 + 2 * title_match(item, words)
            except Exception:
                continue
            if best is None or score > best[0]:
                best = (score, data, item)
    return (best[1], best[2]) if best else None


def cut_out(data: bytes) -> Image.Image:
    """Removes the background; the product itself is not changed."""
    global _session
    from rembg import new_session, remove
    if _session is None:
        _session = new_session("u2net")
    with Image.open(io.BytesIO(data)) as source:
        result = remove(source.convert("RGB"), session=_session)
    box = result.getbbox(alpha_only=True)
    if box is None or ImageStat.Stat(result.getchannel("A")).mean[0] < 2:
        raise RuntimeError("Pusty wycinek produktu.")
    return result.crop(box)


# Main (first) product in the middle, the others on its sides; labels follow the same order.
ORDER = {1: [0], 2: [1, 0], 3: [1, 0, 2]}


def group(cutouts: list[Image.Image], heights_cm: list[float] | None = None) -> Image.Image:
    """Calm row on one ground line; sizes follow the real product heights (tallest = 620 px)."""
    if heights_cm and len(heights_cm) == len(cutouts):
        tallest = max(heights_cm)
        heights = [max(160, round(620 * h / tallest)) for h in heights_cm]
    else:
        heights = [620, 500, 440][:len(cutouts)]
    scaled = []
    for image, height in zip(cutouts, heights):
        # Width limit keeps flat or wide items (trays, laptops) from taking the whole row.
        scale = min(height / image.height, 460 / image.width)
        scaled.append(image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                                   Image.Resampling.LANCZOS))
    order = [scaled[i] for i in ORDER[len(scaled)]]
    gap = 30
    width = sum(i.width for i in order) + gap * (len(order) - 1)
    height = max(i.height for i in order)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    x = 0
    for image in order:
        canvas.alpha_composite(image, (x, height - image.height))
        x += image.width + gap
    return canvas


async def find_products(brief: dict, directory: Path) -> Path | None:
    """SOP step 3: a real photo for each product, cut out and grouped into products.png."""
    directory.mkdir(parents=True, exist_ok=True)
    cutouts = []
    for n, item in enumerate(brief["items"][:3], 1):
        query = f"{item['prompt']} product photo"
        try:
            # The last word of the description is the product noun ("... ceramic mug" -> "mug").
            words = [w for w in item["prompt"].lower().replace(",", " ").split() if len(w) > 2][-2:]
            found = await best_photo(await search_photos(query), words)
            if found is None:
                continue
            data, source = found
            (directory / f"product_{n}_source.jpg").write_bytes(data)
            cutout = await asyncio.to_thread(cut_out, data)
        except Exception as e:
            print(f"[Real] product {n} skipped: {type(e).__name__}", flush=True)
            continue
        item["photo_url"] = source.get("imageUrl") or source.get("url")
        item["photo_page"] = source.get("link") or source.get("sourceUrl") or ""
        item["photo_title"] = source.get("title") or ""
        cutout.save(directory / f"product_{n}.png")
        item["cutout"] = str(directory / f"product_{n}.png")
        cutouts.append(cutout)
    if not cutouts:
        return None
    found = [i for i in brief["items"] if i.get("photo_url")]
    brief["items"] = [found[i] for i in ORDER[len(found)]]
    path = directory / "products.png"
    group(cutouts, [i.get("height_cm", 15.0) for i in found]).save(path)
    return path


async def codex_scene(brief: dict, products: Path, directory: Path) -> Path:
    """SOP step 5: Codex draws an empty scene that fits the camera angle and light of the photos."""
    prompt = (
        "Use your image generation tool to create exactly one image, then copy it and stop.\n"
        "The attached image shows real product photos that will be pasted onto your image later. "
        "Do not draw these products or any similar products.\n"
        f"Draw a vertical 2:3 photoreal, calm, cozy Pinterest-style interior photograph: {brief['scene_prompt']} "
        "Use the same camera height and angle as the attached product photos and light coming from "
        "the same side as on them, soft natural daylight, warm neutral colours. "
        "In the lower third keep a wide clear table or shelf surface, empty, seen from that same angle, "
        "with room for the products. Keep the upper third a quiet pale wall for a headline. "
        "Little decor, nothing on the foreground surface, no people, no text, no logos.\n"
        "Then run one shell command that copies the image to ./scene.png in the current directory "
        f"(generated images are saved under {CODEX_IMAGES}). Do nothing else."
    )
    async with CODEX_LOCK:
        process = await asyncio.create_subprocess_exec(
            CODEX_BIN, "exec", "--skip-git-repo-check", "-s", "workspace-write",
            "-c", 'model_reasoning_effort="low"', "-C", str(directory), f"--image={products}", prompt,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        try:
            await asyncio.wait_for(process.communicate(), CODEX_TIMEOUT)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError("Codex nie zdążył narysować sceny.")
    scene = directory / "scene.png"
    if not scene.is_file() or scene.is_symlink():
        raise RuntimeError("Codex nie zapisał sceny w katalogu sesji.")
    return scene


# ─────────────────────────────────────────────
# Placing the real products into the scene (perspective, depth, shadows)
# ─────────────────────────────────────────────

async def codex_place(brief: dict, scene: Path, directory: Path) -> Path:
    """Codex puts the real product photos onto the table of the scene, in its perspective."""
    cutouts = [Path(i["cutout"]) for i in brief["items"] if i.get("cutout")]
    names = ", ".join(f"image {n + 2}: {i['prompt']}" for n, i in enumerate(brief["items"]) if i.get("cutout"))
    prompt = (
        "Use your image editing tool to create exactly one image, then copy it and stop.\n"
        "Image 1 is an empty interior scene. The other images are real product photos "
        f"({names}).\n"
        "Edit image 1: place each product from the other images on the table or shelf surface in the lower "
        "half, standing naturally in the scene's camera perspective and at its real-life size relative to the "
        "room. Put them at slightly different depths (one a little further back, items may partly overlap), "
        "with soft contact shadows and the scene's light. Keep every product exactly as in its photo: same "
        "shape, proportions, colours, materials, labels and number of pieces; do not add or remove products. "
        "Do not change the scene otherwise. Keep the upper third a quiet empty wall and the bottom 12% "
        "plain table surface. No text, no logos. Vertical 2:3.\n"
        "Then run one shell command that copies the image to ./placed.png in the current directory "
        f"(generated images are saved under {CODEX_IMAGES}). Do nothing else."
    )
    images = [f"--image={scene}"] + [f"--image={c}" for c in cutouts]
    async with CODEX_LOCK:
        process = await asyncio.create_subprocess_exec(
            CODEX_BIN, "exec", "--skip-git-repo-check", "-s", "workspace-write",
            "-c", 'model_reasoning_effort="low"', "-C", str(directory), *images, "--", prompt,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        try:
            await asyncio.wait_for(process.communicate(), CODEX_TIMEOUT)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError("Codex nie zdążył ustawić produktów.")
    placed = directory / "placed.png"
    if not placed.is_file() or placed.is_symlink():
        raise RuntimeError("Codex nie zapisał obrazu z produktami.")
    return placed


def product_kept(cutout: Path, placed: Path) -> bool | None:
    """True if the product's own details are found in the result, None if it has too few details to judge."""
    import numpy as np
    from skimage.feature import ORB, match_descriptors
    from skimage.measure import ransac
    from skimage.transform import AffineTransform

    def features(image: Image.Image, n: int):
        gray = np.asarray(image.convert("L"), dtype=float) / 255
        orb = ORB(n_keypoints=n, fast_threshold=0.05)
        try:
            orb.detect_and_extract(gray)
        except RuntimeError:
            return None, None
        return orb.keypoints, orb.descriptors

    with Image.open(cutout) as source:
        rgba = source.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        flat.thumbnail((500, 500))
    with Image.open(placed) as result:
        scene = result.convert("RGB")
        scene.thumbnail((1000, 1000))
    kp1, d1 = features(flat, 300)
    if d1 is None or len(d1) < 40:
        return None
    kp2, d2 = features(scene, 3000)
    if d2 is None:
        return False
    matches = match_descriptors(d1, d2, cross_check=True, max_ratio=0.8)
    if len(matches) < 8:
        return False
    model, inliers = ransac((kp1[matches[:, 0]][:, ::-1], kp2[matches[:, 1]][:, ::-1]), AffineTransform,
                            min_samples=3, residual_threshold=4, max_trials=500)
    return inliers is not None and int(inliers.sum()) >= 10


def products_kept(brief: dict, placed: Path) -> bool:
    """Every product that can be judged must be recognisable in the edited image."""
    results = [product_kept(Path(i["cutout"]), placed) for i in brief["items"] if i.get("cutout")]
    print(f"[Real] products kept: {results}", flush=True)
    return all(r is not False for r in results)


def compose_placed(brief: dict, placed: Path, output: Path) -> None:
    """Title on top, product names at the bottom; the products are already in the picture."""
    from PIL import ImageDraw, ImageOps
    from core.editorial import fade, fitted_text, place_title, save_jpg
    with Image.open(placed) as source:
        canvas = ImageOps.fit(source.convert("RGBA"), (1000, 1500), Image.Resampling.LANCZOS)
    fade(canvas, 0, 625, 220, 0)
    fade(canvas, 1300, 200, 0, 215)
    place_title(canvas, brief)
    draw = ImageDraw.Draw(canvas)
    draw.line(((84, 1347), (916, 1347)), fill="#9E9B86", width=1)
    names = [i["type"].capitalize() for i in brief["items"][:3]]
    for n, name in enumerate(names):
        center = round(86 + (n + 0.5) * 828 / len(names))
        fitted_text(draw, name, "label", (center, 1394), 25, 245)
    save_jpg(canvas, output)
