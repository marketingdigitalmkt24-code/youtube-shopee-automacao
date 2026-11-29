#!/usr/bin/env python3
"""Generate clean, SEO-focused Shopee product videos from the official affiliate feed."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import edge_tts
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from video_common import (
    W, H, gradient_background, get_font, draw_wrapped, build_srt,
    render_video, make_thumbnail, used_content_ids,
)

SCHEDULE = [(8, 0), (9, 30), (11, 0), (12, 30), (14, 0), (15, 30), (17, 0), (18, 30), (20, 0), (21, 30)]
OUT = Path("video-automation/output/affiliate/shopee")
VOICE = os.getenv("AFFILIATE_TTS_VOICE", "pt-BR-AntonioNeural")
OPENVERSE_API = "https://api.openverse.org/v1/images/"


def current_slot() -> int:
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    return min(
        range(len(SCHEDULE)),
        key=lambda index: abs((now.hour * 60 + now.minute) - (SCHEDULE[index][0] * 60 + SCHEDULE[index][1])),
    ) + 1


def safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", str(value))


def words(value: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", value.lower())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return {w for w in re.findall(r"[a-z0-9]{3,}", normalized) if w not in {
        "com", "para", "uma", "uns", "das", "dos", "the", "and", "por", "sem"
    }}



def clean_product_name(value: str) -> str:
    """Remove seller noise while preserving the product identity and real attributes."""
    name = unicodedata.normalize("NFKC", str(value or ""))
    # Remove parenthetical/bracketed seller notes, especially packaging disclaimers.
    name = re.sub(r"\([^)]{0,100}\)|\[[^]]{0,100}\]|\{[^}]{0,100}\}", " ", name)
    name = re.sub(r"(?i)\b(?:frete\s+gr[aá]tis| pronta\s+entrega|envio\s+imediato|promo[cç][aã]o|oferta\s+imperd[ií]vel|original\s+100%)\b", " ", name)
    name = re.sub(r"[|•·]+", " ", name)
    name = re.sub(r"\s+[-–—:]\s*$", "", name)
    name = re.sub(r"\s+", " ", name).strip(" -–—|,.;:/")
    # Keep a sensible display title without inventing product details.
    return name[:180].strip() or "Produto Shopee"


def hashtag(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    parts = re.findall(r"[A-Za-z0-9]+", normalized)
    return "#" + "".join(part[:1].upper() + part[1:] for part in parts) if parts else ""


def search_similar_images(product_name: str, official_image: Path, output_dir: Path) -> list[dict]:
    """Find optional, licensed related visuals; the official listing image stays primary."""
    product_words = words(product_name)
    # Broad-to-specific queries work better than submitting a long seller-generated title.
    normalized_query = unicodedata.normalize("NFKD", product_name.lower())\n    normalized_query = "".join(ch for ch in normalized_query if not unicodedata.combining(ch))\n    tokens = [w for w in re.findall(r"[a-z0-9]+", normalized_query) if len(w) >= 3]
    queries = list(dict.fromkeys([" ".join(tokens[:5]), " ".join(tokens[:3]), " ".join(tokens[-3:])]))
    results_by_url = {}
    for query in [q for q in queries if q]:
        try:
            response = requests.get(
                OPENVERSE_API,
                params={"q": query, "license": "cc0,by,by-sa", "page_size": 20},
                headers={"User-Agent": "ShopeeVideoAutomation/1.1 (licensed product visual search)"},
                timeout=18,
            )
            response.raise_for_status()
            for item in response.json().get("results", []):
                key = str(item.get("foreign_landing_url") or item.get("url") or "")
                if key:
                    results_by_url[key] = item
        except (requests.RequestException, ValueError, TypeError):
            continue
    if not results_by_url:
        print("OPENVERSE_SEARCH_EMPTY: nenhuma imagem licenciada retornada; usando imagem oficial.")
        return []

    ranked = []
    for item in results_by_url.values():
        title = str(item.get("title") or "")
        license_code = str(item.get("license") or "").lower()
        image_url = str(item.get("thumbnail") or item.get("url") or "")
        landing = str(item.get("foreign_landing_url") or "")
        if license_code not in {"cc0", "by", "by-sa"}:
            continue
        if not image_url.startswith("https://") or not landing.startswith("https://"):
            continue
        overlap = len(product_words & words(title))
        # A generic image can be useful as a supplementary illustration, but require
        # at least one meaningful product keyword and never replace the official photo.
        if overlap < 1:
            continue
        ranked.append((overlap, item))
    ranked.sort(key=lambda pair: pair[0], reverse=True)

    downloaded = []
    for index, (_, item) in enumerate(ranked[:2], start=1):
        target = output_dir / f"similar-{index}.jpg"
        try:
            image_response = requests.get(
                item.get("thumbnail") if str(item.get("thumbnail", "")).startswith("https://") else item.get("url"),
                headers={"User-Agent": "Mozilla/5.0"}, timeout=18,
            )
            image_response.raise_for_status()
            if not image_response.headers.get("Content-Type", "").lower().startswith("image/"):
                continue
            target.write_bytes(image_response.content)
            with Image.open(target) as check:
                if check.width < 180 or check.height < 180:
                    target.unlink(missing_ok=True)
                    continue
                check.verify()
            downloaded.append({
                "path": str(target), "title": str(item.get("title") or "Imagem relacionada"),
                "creator": str(item.get("creator") or "autor não informado"),
                "license": str(item.get("license") or "").upper(),
                "url": str(item.get("foreign_landing_url") or ""),
            })
        except (requests.RequestException, OSError, ValueError):
            target.unlink(missing_ok=True)
    print(f"SIMILAR_IMAGES_FOUND: {len(downloaded)} imagem(ns) Creative Commons; queries={len(queries)}.")
    return downloaded


def make_product_thumbnail(scene: Path, product_name: str, output: Path):
    with Image.open(scene) as source:
        image = source.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((30, 510, 1250, 690), radius=24, fill=(12, 15, 22), outline=(255, 255, 255), width=3)
    font = get_font(48, True)
    lines = []
    for word in product_name.split():
        candidate = (lines[-1] + " " + word).strip() if lines else word
        if draw.textbbox((0, 0), candidate, font=font)[2] <= 1120:
            if lines:
                lines[-1] = candidate
            else:
                lines.append(candidate)
        else:
            lines.append(word)
    while len(lines) > 2 and font.size > 34:
        font = get_font(font.size - 4, True)
        lines = []
        for word in product_name.split():
            candidate = (lines[-1] + " " + word).strip() if lines else word
            if draw.textbbox((0, 0), candidate, font=font)[2] <= 1120:
                if lines:
                    lines[-1] = candidate
                else:
                    lines.append(candidate)
            else:
                lines.append(word)
    y = 535
    for line in lines[:2]:
        draw.text((65, y), line, font=font, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
        y += font.size + 8
    image.save(output, "JPEG", quality=94, optimize=True)


def make_scene(product_name: str, image_path: Path, similar_images: list[dict], output: Path):
    image = gradient_background((18, 22, 31), (47, 34, 29))
    draw = ImageDraw.Draw(image)

    # Product name is the only text placed in the visual.
    draw_wrapped(draw, product_name, 72, 70, get_font(54, True), (255, 255, 255), 790, 14, 4)

    def fit_card(path: Path, size: tuple[int, int], background=(255, 255, 255)):
        with Image.open(path) as source:
            source = source.convert("RGB")
            source.thumbnail(size, Image.Resampling.LANCZOS)
            card = Image.new("RGB", size, background)
            card.paste(source, ((size[0] - source.width) // 2, (size[1] - source.height) // 2))
            return ImageEnhance.Contrast(card).enhance(1.04).filter(ImageFilter.SMOOTH)

    # Exact product image from the official Shopee affiliate listing.
    main_card = fit_card(image_path, (980, 900))
    image.paste(main_card, (870, 90))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((860, 80, 1860, 1000), radius=34, outline=(255, 255, 255), width=5)

    # Similar web images are supplementary only and appear only when a relevant,
    # downloadable Creative Commons result is found.
    for index, item in enumerate(similar_images[:2]):
        x = 75 + index * 365
        y = 560
        try:
            card = fit_card(Path(item["path"]), (320, 320))
            image.paste(card, (x, y))
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle((x - 5, y - 5, x + 325, y + 325), radius=18, outline=(230, 230, 230), width=4)
        except (OSError, ValueError, KeyError):
            continue
    image.save(output, "JPEG", quality=94, optimize=True)


async def make_audio(text: str, path: Path):
    await edge_tts.Communicate(text, VOICE, rate="+3%").save(str(path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--products-json", type=Path, required=True)
    parser.add_argument("--date", default=datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat())
    parser.add_argument("--slot", type=int, choices=range(1, 11), default=None)
    args = parser.parse_args()
    slot = args.slot or current_slot()
    feed = json.loads(args.products_json.read_text(encoding="utf-8"))
    if feed.get("ok") is not True or feed.get("source") != "Shopee Affiliate API productOfferV2":
        raise RuntimeError("A origem do produto não foi validada como API oficial da Shopee.")
    products = feed.get("products") or []
    if not products:
        raise RuntimeError("A API da Shopee não retornou produtos.")
    used = used_content_ids("shopee", args.date, "product")
    product = next((item for item in products if str(item.get("item_id", "")).strip() not in used), None)
    if product is None:
        raise RuntimeError("Todos os produtos retornados já foram publicados neste mês; nenhum vídeo repetido foi criado.")

    item_id = str(product.get("item_id", "")).strip()
    affiliate_url = str(product.get("affiliate_url", "")).strip()
    image_url = str(product.get("image_url", "")).strip()
    if not item_id.isdigit() or not affiliate_url.startswith("https://") or not image_url.startswith("https://"):
        raise RuntimeError("Produto sem ID, imagem ou link de afiliado oficial válido.")

    day = OUT / args.date
    day.mkdir(parents=True, exist_ok=True)
    stem = f"{slot:02d}-product-{safe_id(item_id)}"
    image_path = day / f"{stem}-source.jpg"
    response = requests.get(image_url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    if not response.headers.get("Content-Type", "").lower().startswith("image/"):
        raise RuntimeError("A URL oficial do produto não retornou uma imagem.")
    image_path.write_bytes(response.content)
    with Image.open(image_path) as check:
        if check.width < 200 or check.height < 200:
            raise RuntimeError("A imagem do produto possui resolução insuficiente.")
        check.verify()

    name = str(product["name"]).strip()
    keyword = str(product.get("keyword") or "ofertas e produtos online").strip()
    similar_images = search_similar_images(name, image_path, day)

    # No price, sales count or shop name is spoken or displayed.
    narration = (
        f"{name}. "
        f"Veja este produto encontrado na Shopee, na categoria {keyword}. "
        "Confira as fotos, os detalhes, as avaliações do vendedor, o frete e a disponibilidade diretamente no anúncio. "
        "O link para consultar o produto está na descrição deste vídeo. "
        "Podemos receber uma comissão por compras feitas pelo link de afiliado, sem custo adicional para você."
    )

    # Keep the YouTube title strictly equal to the product name.
    title = name[:100]

    site_url = os.getenv("SHOPEE_SITE_URL", "").strip()
    if not site_url:
        feed_url = os.getenv("SHOPEE_FEED_URL", "").strip()
        if feed_url.endswith("/api/youtube-products"):
            site_url = feed_url.removesuffix("/api/youtube-products")

    description_parts = [
        name,
        "",
        f"Conheça {name}. Veja fotos, características, avaliações e disponibilidade deste produto na Shopee.",
        "",
        "LINK DO PRODUTO:",
        affiliate_url,
    ]
    if site_url.startswith("https://"):
        description_parts.extend(["", "Mais achadinhos:", site_url])

    description_parts.extend([
        "",
        "Antes de comprar, confira as informações, avaliações do vendedor, frete e prazo de entrega no anúncio oficial.",
        "",
        "TRANSPARÊNCIA:",
        "Este vídeo contém link de afiliado. Podemos receber uma comissão por compras realizadas pelo link, sem custo adicional para você.",
    ])

    credits = [
        f"{item['title']} — {item['creator']} — licença {item['license']}: {item['url']}"
        for item in similar_images
        if item.get("url")
    ]
    if credits:
        description_parts.extend(["", "CRÉDITOS DAS IMAGENS COMPLEMENTARES:", *credits])

    relevant_hashtags = []
    for candidate in [hashtag(name), hashtag(keyword), "#Shopee", "#Achadinhos"]:
        if candidate and candidate.lower() not in {value.lower() for value in relevant_hashtags}:
            relevant_hashtags.append(candidate)
    description_parts.extend(["", " ".join(relevant_hashtags[:5])])
    description = "\n".join(description_parts)

    tag_candidates = [
        name, f"{name} shopee", keyword, "shopee", "achadinhos shopee",
        "produtos shopee", "compras online", "ofertas online",
        *sorted(words(name)),
        *sorted(words(keyword)),
    ]
    tags = list(dict.fromkeys(tag.strip() for tag in tag_candidates if tag.strip()))[:20]

    scene = day / f"{stem}-scene.jpg"
    audio = day / f"{stem}.mp3"
    subtitles = day / f"{stem}.srt"
    video = day / f"{stem}.mp4"
    thumbnail = day / f"{stem}.jpg"
    make_scene(name, image_path, similar_images, scene)
    asyncio.run(make_audio(narration, audio))
    probe = __import__("subprocess").run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        capture_output=True, text=True, check=True,
    )
    duration = float(probe.stdout.strip())
    build_srt(narration, duration, subtitles)
    render_video(scene, audio, subtitles, video)
    make_product_thumbnail(scene, name, thumbnail)

    metadata = {
        "channel": "shopee", "date": args.date, "slot": slot, "content_id": item_id,
        "content_type": "shopee_product", "title": title, "description": description,
        "tags": tags, "video": str(video), "thumbnail": str(thumbnail),
        "subtitles": str(subtitles), "product_id": item_id,
        "affiliate_url": affiliate_url, "source": feed["source"],
        "original_product_name": original_name,\n        "similar_images": [{k: v for k, v in item.items() if k != "path"} for item in similar_images],
        "video_format": "landscape_16_9", "video_width": 1920, "video_height": 1080,
    }
    video.with_suffix(".json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SHOPEE_VIDEO_READY: {video}")
    print(f"SEO_TITLE: {title}")
    print(f"SEO_TAGS: {', '.join(tags)}")
    print(f"SIMILAR_IMAGES_USED: {len(similar_images)}")
    print(f"PRODUCT_SOURCE: {feed['source']} | product_id={item_id} | slot={slot}")


if __name__ == "__main__":
    main()
