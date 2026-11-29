#!/usr/bin/env python3
"""Generate an original Shopee product video from the authenticated official affiliate feed."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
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


def current_slot() -> int:
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    return min(
        range(len(SCHEDULE)),
        key=lambda index: abs((now.hour * 60 + now.minute) - (SCHEDULE[index][0] * 60 + SCHEDULE[index][1])),
    ) + 1


def money(value):
    if value is None:
        return None
    return f"R$ {float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", str(value))


def make_scene(product: dict, image_path: Path, output: Path):
    image = gradient_background((24, 21, 30), (66, 35, 22))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((65, 65, 610, 145), radius=24, fill=(255, 120, 30))
    draw.text((98, 82), "ACHADINHOS NA INTERNET", font=get_font(30, True), fill=(20, 18, 16))
    draw.text((72, 220), "ACHADO DO DIA", font=get_font(30, True), fill=(255, 195, 115))
    name = str(product["name"])
    y = draw_wrapped(draw, name, 72, 285, get_font(66, True), (255, 255, 255), 800, 18, 4)
    if product.get("price_min") is not None:
        price = money(product["price_min"])
        draw.rounded_rectangle((70, min(y + 28, 790), 710, min(y + 145, 910)), radius=25, fill=(255, 126, 34))
        draw.text((105, min(y + 48, 810)), price, font=get_font(68, True), fill=(25, 20, 18))
    details = []
    if product.get("sales") is not None:
        details.append(f"{int(float(product['sales'])):,} vendas informadas".replace(",", "."))
    if product.get("shop_name"):
        details.append(str(product["shop_name"])[:42])
    if details:
        draw_wrapped(draw, " • ".join(details), 78, 900, get_font(26, True), (255, 226, 195), 780, 8, 2)

    with Image.open(image_path) as source:
        source = source.convert("RGB")
        source.thumbnail((820, 820), Image.Resampling.LANCZOS)
        card = Image.new("RGB", (900, 900), (255, 255, 255))
        card.paste(source, ((900 - source.width) // 2, (900 - source.height) // 2))
        card = ImageEnhance.Contrast(card).enhance(1.03)
        card = card.filter(ImageFilter.SMOOTH)
    image.paste(card, (940, 95))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((930, 85, 1850, 1005), radius=42, outline=(255, 190, 120), width=8)
    draw.text((1020, 1015), "LINK DO PRODUTO NA DESCRIÇÃO", font=get_font(28, True), fill=(255, 222, 194))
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
    product = next(
        (item for item in products if str(item.get("item_id", "")).strip() not in used),
        None,
    )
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

    price = money(product.get("price_min"))
    sales = product.get("sales")
    name = str(product["name"]).strip()
    shop = str(product.get("shop_name") or "loja da Shopee").strip()
    narration = (
        f"Olha este achadinho da Shopee: {name}. "
        f"O produto aparece na busca de {product.get('keyword') or 'ofertas populares'} e é vendido por {shop}. "
        + (f"O preço encontrado na consulta foi {price}. " if price else "Confira o preço atualizado diretamente na página do produto. ")
        + (f"A API da Shopee informa {int(float(sales))} vendas para este item. " if sales is not None else "")
        + "Antes de comprar, confira as fotos, as avaliações, o vendedor, o frete e o prazo de entrega. "
        + "Preço e disponibilidade podem mudar a qualquer momento. "
        + "Se quiser conferir os detalhes, o link de afiliado deste produto está na descrição. "
        + "Podemos receber uma comissão por compras feitas por esse link, sem custo adicional para você. "
        + "Siga o canal Achadinhos na Internet para descobrir mais produtos interessantes."
    )
    title = f"{name} na Shopee: achadinho para conferir | Achadinhos na Internet"
    title = title[:100]
    site_url = os.getenv("SHOPEE_SITE_URL", "").strip()
    if not site_url:
        feed_url = os.getenv("SHOPEE_FEED_URL", "").strip()
        if feed_url.endswith("/api/youtube-products"):
            site_url = feed_url.removesuffix("/api/youtube-products")
    site_line = f"Veja mais achadinhos: {site_url}\\n\\n" if site_url.startswith("https://") else ""
    description = (
        f"ACHADINHO SHOPEE: {name}\\n\\n"
        + (f"Preço consultado: {price} (pode mudar).\\n" if price else "")
        + f"Confira fotos, detalhes, avaliações, frete e disponibilidade no anúncio oficial:\\n{affiliate_url}\\n\\n"
        + site_line
        + "Aviso: somos afiliados e podemos receber comissão por compras realizadas por determinados links, sem custo adicional para você. "
        + "Os preços e a disponibilidade são definidos pela loja e podem mudar.\\n\\n"
        + "#Shopee #Achadinhos #OfertasShopee #AchadinhosNaInternet"
    )
    tags = list(dict.fromkeys([
        "achadinhos", "achadinhos shopee", "shopee ofertas", "produtos shopee",
        "ofertas online", "compras online", "achados da internet",
        str(product.get("keyword") or ""), *re.findall(r"[A-Za-zÀ-ÿ0-9]+", name.lower()),
    ]))[:20]

    scene = day / f"{stem}-scene.jpg"
    audio = day / f"{stem}.mp3"
    subtitles = day / f"{stem}.srt"
    video = day / f"{stem}.mp4"
    thumbnail = day / f"{stem}.jpg"
    make_scene(product, image_path, scene)
    asyncio.run(make_audio(narration, audio))
    probe = __import__("subprocess").run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        capture_output=True, text=True, check=True,
    )
    duration = float(probe.stdout.strip())
    build_srt(narration, duration, subtitles)
    render_video(scene, audio, subtitles, video)
    make_thumbnail(scene, name, thumbnail, "ACHADINHOS NA INTERNET", (255, 125, 32))

    metadata = {
        "channel": "shopee", "date": args.date, "slot": slot, "content_id": item_id,
        "content_type": "shopee_product", "title": title, "description": description,
        "tags": tags, "video": str(video), "thumbnail": str(thumbnail),
        "subtitles": str(subtitles), "product_id": item_id,
        "affiliate_url": affiliate_url, "source": feed["source"],
        "video_format": "landscape_16_9", "video_width": 1920, "video_height": 1080,
    }
    video.with_suffix(".json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SHOPEE_VIDEO_READY: {video}")
    print(f"SEO_TITLE: {title}")
    print(f"PRODUCT_SOURCE: {feed['source']} | product_id={item_id} | slot={slot}")


if __name__ == "__main__":
    main()
