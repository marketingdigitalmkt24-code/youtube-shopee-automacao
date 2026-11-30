#!/usr/bin/env python3
"""Generate clean, SEO-focused Shopee product videos from the official affiliate feed."""
from __future__ import annotations

import argparse
import asyncio
import html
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
from youtube_agent_research import research_keyword
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from video_common import (
    W, H, gradient_background, get_font, draw_wrapped, build_srt,
    render_video, make_thumbnail, used_content_ids,
)

SCHEDULE = [(8, 0), (9, 30), (11, 0), (12, 30), (14, 0), (15, 30), (17, 0), (18, 30), (20, 0), (21, 30), (16, 30)]
OUT = Path("video-automation/output/affiliate/shopee")
VOICE = os.getenv("AFFILIATE_TTS_VOICE", "pt-BR-AntonioNeural")
OPENVERSE_API = "https://api.openverse.org/v1/images/"


def current_slot() -> int:
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    return min(
        range(len(SCHEDULE)),
        key=lambda index: abs((now.hour * 60 + now.minute) - (SCHEDULE[index][0] * 60 + SCHEDULE[index][1])),
    ) + 1


def money(value) -> str:
    """Brazilian currency formatter kept for legacy tests; never used in video copy."""
    formatted = f"{float(value):,.2f}"
    return "R$ " + formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", str(value))


def words(value: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", value.lower())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return {w for w in re.findall(r"[a-z0-9]{3,}", normalized) if w not in {
        "com", "para", "uma", "uns", "das", "dos", "the", "and", "por", "sem"
    }}


def image_match_words(value: str) -> set[str]:
    """Remove numeric and generic catalog terms before image relevance scoring."""
    generic = {
        "kit", "kits", "unidade", "unidades", "unit", "units", "peca", "pecas",
        "piece", "pieces", "pack", "set", "produto", "produtos", "product",
        "products", "original", "novo", "nova", "new", "oferta", "promocao", "ate", "até",
        "shopee", "item", "items", "pcs", "unid",
    }
    return {token for token in words(value) if not token.isdigit() and token not in generic}


def clean_product_name(value: str, shop_name: str = "") -> str:
    """Remove seller noise, including a recognizable seller-name suffix."""
    name = unicodedata.normalize("NFKC", str(value or ""))
    seller = unicodedata.normalize("NFKC", str(shop_name or "")).strip()
    if seller:
        # Only remove a trailing seller fragment when at least two meaningful
        # seller tokens match the end of the product title and cover >=60% of
        # the seller name. This avoids deleting single-word product brands.
        title_tokens = re.findall(r"[\w]+", name.casefold(), flags=re.UNICODE)
        seller_tokens = re.findall(r"[\w]+", seller.casefold(), flags=re.UNICODE)
        if len(seller_tokens) >= 2 and title_tokens:
            matched = 0
            for count in range(min(len(title_tokens), len(seller_tokens)), 1, -1):
                trailing = title_tokens[-count:]
                seller_prefix = seller_tokens[:count]
                if all(
                    left == right or left.startswith(right) or right.startswith(left)
                    for left, right in zip(trailing, seller_prefix)
                ):
                    matched = count
                    break
            if matched >= 2 and matched / len(seller_tokens) >= 0.60:
                name = re.sub(
                    r"(?i)(?:\s*[,;|–—-]\s*|\s+)" + r"[\s,;|–—-]*".join(
                        re.escape(token) for token in re.findall(r"[\w]+", name, flags=re.UNICODE)[-matched:]
                    ) + r"\s*$",
                    "", name,
                )
    # Remove seller-generated suffixes that describe kit contents/packaging rather than
    # the product itself, while keeping useful model, size, color and quantity details.
    name = re.sub(r"\((?=[^)]*(?:não acompanha|nao acompanha|não incluso|nao incluso|sem caixa|caixa não inclusa|caixa nao inclusa))[^)]*\)", " ", name, flags=re.IGNORECASE)
    name = re.sub(r"\[(?=[^]]*(?:não acompanha|nao acompanha|não incluso|nao incluso|sem caixa|caixa não inclusa|caixa nao inclusa))[^]]*\]", " ", name, flags=re.IGNORECASE)
    name = re.sub(
        r"(?i)\s*[,;|–—-]\s*(?=(?:kit(?:'|’)?s?\s+(?:podem|pode)\s+conter|"
        r"podem\s+conter|pode\s+conter|itens?\s+que\s+podem\s+conter|"
        r"observa[cç][aã]o\s*:|aten[cç][aã]o\s*:|n[aã]o\s+acompanha|"
        r"nao\s+acompanha|produto\s+sortido|envio\s+aleat[oó]rio)).*$",
        "", name,
    )
    name = re.sub(r"(?i)\b(?:frete\s+gr[aá]tis|pronta\s+entrega|envio\s+imediato|promo[cç][aã]o|oferta\s+imperd[ií]vel|original\s+100%)\b", " ", name)
    name = re.sub(r"[|•·]+", " ", name)
    name = re.sub(r"\s+[-–—:]\s*$", "", name)
    name = re.sub(r"\s+", " ", name).strip(" -–—|,.;:/")
    # Remove a repeated trailing quantity range when the same range is already
    # stated earlier in the product title.
    trailing_range = re.search(
        r"(?i)\s+(?:com|contendo|acompanha)\s+(\d+)\s*(?:a|á|ate|até|-)\s*(\d+)\s+(?:unidades?|unid|pecas?|peças?)\s*$",
        name,
    )
    if trailing_range:
        first, second = trailing_range.group(1), trailing_range.group(2)
        earlier = name[:trailing_range.start()]
        range_pattern = rf"(?i)\b{re.escape(first)}\s*(?:a|á|ate|até|-)\s*{re.escape(second)}\b"
        if re.search(range_pattern, earlier):
            name = earlier.rstrip(" -–—|,.;:/")
    return name[:180].strip() or "Produto Shopee"



def build_display_product_name(value: str, max_chars: int = 42) -> str:
    """Create a short human-readable product label, not a copy of the seller's SEO title."""
    name = unicodedata.normalize("NFKC", str(value or "")).strip()
    name = re.sub(
        r"(?i)\b\d+(?:[,.]\d+)?\s*(?:metros?|polegadas?|cm|mm|m)"
        r"(?:\s*[*x×]\s*\d+(?:[,.]\d+)?\s*(?:metros?|polegadas?|cm|mm|m))*",
        " ", name,
    )
    name = re.sub(r"\s+", " ", name).strip(" -–—|,.;:/")
    normalized = unicodedata.normalize("NFKD", name.lower())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    tokens = re.findall(r"[a-z0-9]+", normalized)
    # Seller titles often append the author's full name to book titles.
    if "autor" in tokens or "isbn" in tokens or "editora" in tokens or "livro" in tokens or "livros" in tokens:
        prefix = re.split(r"(?i)\b(?:autor|isbn|editora)\b", name, maxsplit=1)[0].strip(" -–—|,.;:/")
        stop_words = {"de", "do", "da", "dos", "das", "e", "a", "o", "com", "para", "em"}
        prefix_words = prefix.split()
        core_words = []
        significant = 0
        for word in prefix_words:
            core_words.append(word)
            normalized_word = unicodedata.normalize("NFKD", word.lower()).encode("ascii", "ignore").decode("ascii")
            if normalized_word not in stop_words:
                significant += 1
            if significant >= 2:
                break
        core = " ".join(core_words)
        return ("Livro " + core)[:max_chars].strip() if core else "Livro"
    # Put the actual product identity first when sellers bury it after generic SEO filler.
    if "lupa" in tokens and ("celular" in tokens or "tela" in tokens):
        return "Lupa 3D para Tela de Celular" if "3d" in tokens else "Lupa para Tela de Celular"
    if "amplificador" in tokens and "celular" in tokens and "lupa" in tokens:
        return "Lupa 3D para Tela de Celular" if "3d" in tokens else "Lupa para Tela de Celular"
    # Preserve the opening phrase, but cap it at a mobile-readable length.
    words_list = name.split()
    compact = ""
    for word in words_list:
        candidate = (compact + " " + word).strip()
        if len(candidate) > max_chars:
            break
        compact = candidate
    if compact and len(compact) < len(name):
        compact = compact.rstrip(" -–—|,.;:/")
    return compact or name[:max_chars].rstrip() or "Produto Shopee"


def infer_product_category(product_name: str, source_keyword: str) -> str:
    """Prefer product-title evidence over a broad API search bucket."""
    tokens = words(product_name)
    kitchen_terms = {
        "tampa", "tampas", "alimento", "alimentos", "cozinha", "pote", "potes",
        "panela", "panelas", "talher", "talheres", "utensilio", "utensilios",
        "descartavel", "descartaveis", "garrafa", "garrafas", "copos", "prato",
        "pratos", "forma", "forminha", "assadeiras",
    }
    if tokens & kitchen_terms:
        return "cozinha"
    book_terms = {"livro", "livros", "autor", "editora", "isbn", "brochura", "encadernado"}
    if tokens & book_terms:
        return "papelaria"
    phone_terms = {"celular", "smartphone", "iphone", "samsung", "xiaomi", "lupa", "carregador", "cabo", "tablet"}
    if tokens & phone_terms:
        return "celulares e acessórios"
    tool_terms = {
        "parafusadeira", "parafusadeiras", "furadeira", "furadeiras", "broca", "brocas",
        "serra", "serras", "alicate", "alicates", "chave", "chaves", "martelete",
        "esmerilhadeira", "lixadeira", "solda", "soldador", "ferramenta", "ferramentas",
    }
    if tokens & tool_terms:
        return "ferramentas"
    pet_terms = {"cachorro", "cães", "cao", "gato", "gatos", "coleira", "racao", "pet"}
    if tokens & pet_terms:
        return "pet"
    beauty_terms = {"maquiagem", "batom", "base", "perfume", "creme", "skincare", "serum"}
    if tokens & beauty_terms:
        return "beleza"
    fashion_terms = {"vestido", "camiseta", "calca", "calça", "sapato", "tenis", "tênis", "bolsa"}
    if tokens & fashion_terms:
        return "moda"
    allowed_categories = {
        "casa e decoração", "cozinha", "organização", "eletrônicos", "beleza",
        "acessórios", "pet", "ferramentas", "moda", "utilidades domésticas",
        "celulares e acessórios", "informática", "áudio e vídeo", "esportes e lazer",
        "brinquedos", "bebês e crianças", "papelaria", "automotivo", "jardinagem",
        "saúde e cuidados pessoais",
    }
    return source_keyword if source_keyword.casefold() in allowed_categories else "achadinhos shopee"


def hashtag(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    parts = re.findall(r"[A-Za-z0-9]+", normalized)
    return "#" + "".join(part[:1].upper() + part[1:] for part in parts) if parts else ""


def search_similar_images(product_name: str, official_image: Path, output_dir: Path) -> list[dict]:
    """Find licensed product-related visuals from Wikimedia Commons and Openverse."""
    product_words = image_match_words(product_name)
    normalized_query = unicodedata.normalize("NFKD", product_name.lower())
    normalized_query = "".join(ch for ch in normalized_query if not unicodedata.combining(ch))
    tokens = [w for w in re.findall(r"[a-z0-9]+", normalized_query) if len(w) >= 3]
    queries = list(dict.fromkeys([
        " ".join(tokens[:5]), " ".join(tokens[:3]), " ".join(tokens[-3:]),
        " ".join(tokens[:2]), " ".join(tokens[-2:]),
    ]))
    results_by_url = {}

    # Openverse: only CC0, CC-BY and CC-BY-SA results are eligible.
    for query in [q for q in queries if q]:
        try:
            response = requests.get(
                OPENVERSE_API,
                params={"q": query, "license": "cc0,by,by-sa", "page_size": 30},
                headers={"User-Agent": "ShopeeVideoAutomation/1.2 (licensed product visual search)"},
                timeout=18,
            )
            response.raise_for_status()
            for item in response.json().get("results", []):
                item = dict(item)
                item["_source"] = "Openverse"
                key = str(item.get("foreign_landing_url") or item.get("url") or "")
                if key:
                    results_by_url[key] = item
        except (requests.RequestException, ValueError, TypeError):
            continue

    # Wikimedia Commons public API. Filter metadata strictly; never use NC or ND.
    for query in [q for q in queries[:4] if q]:
        try:
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query", "generator": "search", "gsrsearch": query,
                    "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo",
                    "iiprop": "url|extmetadata", "iiurlwidth": 1000,
                    "format": "json", "origin": "*",
                },
                headers={"User-Agent": "ShopeeVideoAutomation/1.2 (licensed product visual search)"},
                timeout=18,
            )
            response.raise_for_status()
            pages = (response.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                info = (page.get("imageinfo") or [{}])[0]
                metadata = info.get("extmetadata") or {}
                license_code = str((metadata.get("LicenseShortName") or {}).get("value") or "").strip()
                license_lower = license_code.lower()
                if not any(code in license_lower for code in ("cc0", "cc by", "cc-by")):
                    continue
                if any(blocked in license_lower for blocked in ("nc", "nd", "noncommercial", "noderivatives")):
                    continue
                image_url = str(info.get("thumburl") or info.get("url") or "")
                page_url = str(page.get("canonicalurl") or ("https://commons.wikimedia.org/wiki/" + quote(page.get("title", "").replace(" ", "_"))))
                title = str(page.get("title") or "").replace("File:", "")
                artist = str((metadata.get("Artist") or {}).get("value") or "autor não informado")
                if image_url.startswith("https://") and page_url.startswith("https://"):
                    results_by_url[page_url] = {
                        "title": title, "creator": artist, "license": license_code,
                        "thumbnail": image_url, "url": image_url,
                        "foreign_landing_url": page_url, "_source": "Wikimedia Commons",
                    }
        except (requests.RequestException, ValueError, TypeError):
            continue

    if not results_by_url:
        print("LICENSED_IMAGE_SEARCH_EMPTY: nenhuma imagem licenciada retornada; usando imagem oficial.")
        return []

    ranked = []
    for item in results_by_url.values():
        title = str(item.get("title") or "")
        license_code = str(item.get("license") or "").lower()
        image_url = str(item.get("thumbnail") or item.get("url") or "")
        landing = str(item.get("foreign_landing_url") or "")
        if license_code not in {"cc0", "by", "by-sa"} and not (
            "cc0" in license_code or "cc by" in license_code or "cc-by" in license_code
        ):
            continue
        if any(blocked in license_code for blocked in ("nc", "nd", "noncommercial", "noderivatives")):
            continue
        if not image_url.startswith("https://") or not landing.startswith("https://"):
            continue
        candidate_words = image_match_words(title)
        overlap = len(product_words & candidate_words)
        # At least two product-specific terms must match; numeric coincidences
        # and generic words such as 'kit' are never sufficient.
        if overlap < 2:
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
                "creator": re.sub(
                    r"\s+", " ",
                    html.unescape(re.sub(r"<[^>]+>", " ", str(item.get("creator") or "autor não informado"))),
                ).strip(),
                "license": str(item.get("license") or "").upper(),
                "url": str(item.get("foreign_landing_url") or ""),
                "source": str(item.get("_source") or "Openverse"),
            })
        except (requests.RequestException, OSError, ValueError):
            target.unlink(missing_ok=True)
    print(f"LICENSED_IMAGES_USED: {len(downloaded)} | sources=Openverse,Wikimedia Commons | queries={len(queries)}")
    return downloaded


def fetch_product_gallery_images(product_url: str, item_id: str, output_dir: Path, primary_image: Path, max_images: int = 8) -> list[Path]:
    """Fetch additional public gallery images from the official Shopee product page.

    This uses an ordinary unauthenticated HTTPS page request only: no cookies,
    account session, private endpoints, or anti-bot bypass. If the page does not
    expose usable gallery assets, the official Affiliate API image remains the fallback.
    """
    from urllib.parse import urlparse, urlunparse

    allowed_page_host = lambda host: host == "shopee.com.br" or host.endswith(".shopee.com.br")
    parsed = urlparse(str(product_url or ""))
    if parsed.scheme != "https" or not allowed_page_host((parsed.hostname or "").lower()):
        print("PRODUCT_GALLERY_SKIPPED: URL do anúncio ausente ou fora do domínio oficial.")
        return [primary_image]

    try:
        response = requests.get(
            product_url, headers={"User-Agent": "Mozilla/5.0 (compatible; ShopeeAffiliateVideo/1.0)"},
            timeout=18, allow_redirects=True,
        )
        response.raise_for_status()
        final = urlparse(response.url)
        if final.scheme != "https" or not allowed_page_host((final.hostname or "").lower()):
            print("PRODUCT_GALLERY_SKIPPED: redirecionamento para domínio não permitido.")
            return [primary_image]
        page = html.unescape(response.text)
        for escaped_slash in ("\\\\/", "\\/", "\\u002F", "\\u002f"):
            page = page.replace(escaped_slash, "/")
    except (requests.RequestException, ValueError, AttributeError) as error:
        print(f"PRODUCT_GALLERY_UNAVAILABLE: {type(error).__name__}; usando imagem principal.")
        return [primary_image]

    # The page may expose gallery assets in JSON state or image markup. Only
    # Shopee's public image CDN and Shopee's own image host are accepted.
    candidates = re.findall(r"""(?:https?:)?//[^\s"'<>]+""", page)
    urls = []
    # Shopee pages sometimes store gallery filenames in an image-ID array
    # instead of repeating the complete CDN URL for each photo.
    for match in re.finditer(r"""["'](?:images|imageList|image_list)["']\s*:\s*\[([^\]]{1,12000})\]""", page, re.IGNORECASE):
        for image_key in re.findall(r"""["']([^"']+)["']""", match.group(1)):
            if re.fullmatch(r"[A-Za-z0-9_-]{8,}", image_key):
                urls.append("https://down-br.img.susercontent.com/file/" + image_key)
    for candidate in candidates:
        candidate = candidate.rstrip("),;")
        if candidate.startswith("//"):
            candidate = "https:" + candidate
        parsed_image = urlparse(candidate)
        host = (parsed_image.hostname or "").lower()
        allowed_image_host = host.endswith(".susercontent.com") or host == "susercontent.com" or host == "cf.shopee.com.br"
        if parsed_image.scheme != "https" or not allowed_image_host:
            continue
        if "/file/" not in parsed_image.path:
            continue
        clean_url = urlunparse((parsed_image.scheme, parsed_image.netloc, parsed_image.path, "", "", ""))
        if clean_url not in urls:
            urls.append(clean_url)

    # Shopee product IDs are not consistently encoded in CDN filenames. Keep
    # the first assets exposed by the product page, which normally follow the
    # product's own gallery before recommendation modules.
    gallery = [primary_image]
    seen_hashes = set()
    try:
        seen_hashes.add(__import__("hashlib").sha256(primary_image.read_bytes()).hexdigest())
    except OSError:
        pass
    for index, url in enumerate(urls[:max_images * 3], start=1):
        if len(gallery) >= max_images:
            break
        target = output_dir / f"product-gallery-{index}.jpg"
        try:
            image_response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=18)
            image_response.raise_for_status()
            if not image_response.headers.get("Content-Type", "").lower().startswith("image/"):
                continue
            payload = image_response.content
            digest = __import__("hashlib").sha256(payload).hexdigest()
            if digest in seen_hashes:
                continue
            target.write_bytes(payload)
            with Image.open(target) as check:
                if check.width < 200 or check.height < 200:
                    target.unlink(missing_ok=True)
                    continue
                check.verify()
            seen_hashes.add(digest)
            gallery.append(target)
        except (requests.RequestException, OSError, ValueError):
            target.unlink(missing_ok=True)
    print(f"PRODUCT_GALLERY_IMAGES: {len(gallery)} | official Shopee listing")
    return gallery


def create_product_visual_variants(primary_image: Path, output_dir: Path) -> list[Path]:
    """Create honest visual crops from the one official photo when no gallery exists.

    These are framing variations of the same source image, not represented as
    additional product photos or different product angles.
    """
    variants = [primary_image]
    with Image.open(primary_image) as source:
        image = source.convert("RGB")
        width, height = image.size
        # Different focal crops reveal separate areas of the same official
        # photo without pretending they are additional camera angles.
        crops = [(0.50, 0.50, 0.68), (0.36, 0.64, 0.58), (0.68, 0.38, 0.58)]
        for index, (center_x, center_y, scale) in enumerate(crops, start=2):
            crop_width = max(200, int(width * scale))
            crop_height = max(200, int(height * scale))
            center_left = int(width * center_x)
            center_top = int(height * center_y)
            left = min(max(0, center_left - crop_width // 2), max(0, width - crop_width))
            top = min(max(0, center_top - crop_height // 2), max(0, height - crop_height))
            crop = image.crop((left, top, left + crop_width, top + crop_height))
            target = output_dir / f"product-visual-crop-{index}.jpg"
            crop.save(target, "JPEG", quality=95, optimize=True)
            variants.append(target)
    print(f"PRODUCT_VISUAL_VARIANTS: {len(variants)} | source_photos={1}")
    return variants


def make_product_thumbnail(
    product_image: Path,
    product_name: str,
    output: Path,
    product_visuals: list[Path] | None = None,
):
    """Create a free, product-specific 16:9 collage thumbnail from official listing photos."""
    width, height = 1280, 720
    background = Image.new("RGB", (width, height), (18, 20, 29))
    pixels = background.load()

    # Dark-to-warm gradient, with a bright orange glow behind the product collage.
    for y in range(height):
        for x in range(width):
            glow = max(0.0, 1.0 - (((x - 950) / 650) ** 2 + ((y - 330) / 540) ** 2) ** 0.5)
            pixels[x, y] = (
                int(12 + 34 * glow + 5 * y / height),
                int(16 + 19 * glow + 3 * y / height),
                int(25 + 9 * glow),
            )

    draw = ImageDraw.Draw(background)
    draw.rounded_rectangle((42, 34, 440, 104), radius=18, fill=(255, 190, 0))
    draw.text((66, 49), "ACHADINHO SHOPEE", font=get_font(30, True), fill=(20, 23, 30))

    # Product name is the headline; keep it short enough to read on mobile.
    clean = re.sub(r"\s+", " ", product_name).strip()
    words_list = clean.split()
    title_font = get_font(59, True)
    lines = []
    current = ""
    for word in words_list:
        candidate = (current + " " + word).strip()
        if draw.textbbox((0, 0), candidate, font=title_font)[2] <= 565:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
        if len(lines) == 3:
            break
    if current and len(lines) < 3:
        lines.append(current)
    while len(lines) > 2 and title_font.size > 42:
        title_font = get_font(title_font.size - 3, True)
        lines = []
        current = ""
        for word in words_list:
            candidate = (current + " " + word).strip()
            if draw.textbbox((0, 0), candidate, font=title_font)[2] <= 565:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = word
            if len(lines) >= 3:
                break
        if current and len(lines) < 3:
            lines.append(current)

    y = 142
    for index, line in enumerate(lines[:3]):
        fill = (255, 205, 0) if index == len(lines[:3]) - 1 else (255, 255, 255)
        draw.text((48, y), line.upper(), font=title_font, fill=fill,
                  stroke_width=2, stroke_fill=(4, 7, 13))
        y += title_font.size + 12

    # Three useful prompts, without inventing product performance claims.
    bullet_font = get_font(25, True)
    bullets = ("VEJA OS DETALHES", "CONFIRA MEDIDAS E OPÇÕES", "LINK NA DESCRIÇÃO")
    bullet_y = max(365, y + 12)
    for label in bullets:
        draw.ellipse((55, bullet_y + 2, 91, bullet_y + 38), outline=(255, 205, 0), width=5)
        draw.line((64, bullet_y + 20, 73, bullet_y + 29), fill=(255, 205, 0), width=5)
        draw.line((73, bullet_y + 29, 84, bullet_y + 12), fill=(255, 205, 0), width=5)
        draw.text((108, bullet_y + 1), label, font=bullet_font, fill=(255, 255, 255))
        bullet_y += 57

    draw.rounded_rectangle((48, 590, 615, 674), radius=28, fill=(225, 24, 30),
                           outline=(255, 255, 255), width=4)
    draw.text((92, 608), "COMPRE AGORA!", font=get_font(38, True), fill=(255, 255, 255),
              stroke_width=1, stroke_fill=(120, 0, 0))

    # Reuse official product gallery photos (or free crops made from the listing photo).
    # Never fetch paid stock or call an image-generation API.
    candidates = []
    for candidate in (product_visuals or []) + [product_image]:
        try:
            path = Path(candidate)
            if path.is_file() and path not in candidates:
                with Image.open(path) as check:
                    check.verify()
                candidates.append(path)
        except (OSError, ValueError):
            continue
    if not candidates:
        raise RuntimeError("Não há imagem oficial válida para criar a thumbnail do produto.")

    panel_specs = [
        (660, 56, 1228, 386),
        (660, 408, 935, 674),
        (953, 408, 1228, 674),
    ]
    for index, (left, top, right, bottom) in enumerate(panel_specs):
        draw.rounded_rectangle((left, top, right, bottom), radius=28,
                               fill=(250, 249, 245), outline=(255, 255, 255), width=5)
        path = candidates[index % len(candidates)]
        with Image.open(path) as source:
            photo = source.convert("RGB")
            photo.thumbnail((right - left - 28, bottom - top - 28), Image.Resampling.LANCZOS)
            panel = Image.new("RGB", (right - left - 28, bottom - top - 28), (250, 249, 245))
            panel.paste(photo, ((panel.width - photo.width) // 2, (panel.height - photo.height) // 2))
        background.paste(panel, (left + 14, top + 14))

    background.save(output, "JPEG", quality=95, optimize=True)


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



def make_story_slides(product_name: str, keyword: str, image_path: Path, similar_images: list[dict], output_dir: Path, benefit: str, gallery_images: list[Path] | None = None) -> list[Path]:
    """Create a short product-story storyboard using the official listing image."""
    slides = []
    scenes = [
        ("CONHEÇA O PRODUTO", product_name, "Veja os detalhes deste achadinho."),
        ("POR QUE PODE SER ÚTIL?", benefit, f"Categoria: {keyword}"),
        ("OBSERVE OS DETALHES", "Confira medidas, material, recursos e o que acompanha o produto no anúncio.", "Consulte as informações atualizadas na Shopee."),
        ("GOSTOU? VEJA NA SHOPEE", "Link para comprar na descrição", "Curta o vídeo e inscreva-se no canal!"),
    ]
    for index, (eyebrow, headline, subline) in enumerate(scenes):
        canvas = gradient_background((15 + index * 3, 22, 35), (48, 35 + index * 2, 43))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((64, 70, 880, 1010), radius=34, fill=(13, 19, 30), outline=(255, 255, 255), width=3)
        draw.text((112, 135), eyebrow, font=get_font(34, True), fill=(255, 177, 82))
        headline_font = get_font(54 if len(headline) < 55 else 43, True)
        draw_wrapped(draw, headline, 112, 240, headline_font, (255, 255, 255), 690, 18, 7)
        draw_wrapped(draw, subline, 112, 810, get_font(30, False), (220, 228, 238), 690, 12, 3)

        available_gallery = gallery_images or [image_path]
        # Reorder product panels in every scene to create visible movement.
        if len(available_gallery) == 1:
            available_gallery = create_product_visual_variants(image_path, output_dir)
        layouts = [[0, 1, 2, 3], [2, 0, 3, 1], [1, 3, 0, 2], [3, 2, 1, 0]]
        panel_width, panel_height, gap = 444, 420, 18
        start_x, start_y = 944, 116
        for panel_index, image_index in enumerate(layouts[index % len(layouts)]):
            panel_path = available_gallery[image_index % len(available_gallery)]
            with Image.open(panel_path) as source:
                source = source.convert('RGB')
                source.thumbnail((panel_width - 20, panel_height - 20), Image.Resampling.LANCZOS)
                panel = Image.new('RGB', (panel_width, panel_height), (248, 248, 248))
                panel.paste(source, ((panel_width - source.width) // 2, (panel_height - source.height) // 2))
            panel_x = start_x + (panel_index % 2) * (panel_width + gap)
            panel_y = start_y + (panel_index // 2) * (panel_height + gap)
            canvas.paste(panel, (panel_x, panel_y))
            draw = ImageDraw.Draw(canvas)
            draw.rounded_rectangle((panel_x - 4, panel_y - 4, panel_x + panel_width + 4, panel_y + panel_height + 4), radius=20, outline=(255, 255, 255), width=4)
        slide = output_dir / f"story-slide-{index + 1}.jpg"
        canvas.save(slide, "JPEG", quality=93, optimize=True)
        slides.append(slide)
    return slides


def render_story_video(slides: list[Path], audio: Path, subtitles: Path, output: Path, duration: float):
    """Render a four-scene slideshow with narration and synchronized subtitles."""
    concat_file = output.with_suffix(".slides.txt")
    segment = max(3.0, duration / max(1, len(slides)))
    rows = []
    for slide in slides:
        safe_path = str(slide.resolve()).replace("'", "'\\''")
        rows.extend([f"file '{safe_path}'", f"duration {segment:.3f}"])
    safe_last = str(slides[-1].resolve()).replace("'", "'\\''")
    rows.append(f"file '{safe_last}'")
    concat_file.write_text("\n".join(rows), encoding="utf-8")
    subtitle_path = str(subtitles.resolve()).replace(":", "\\:")
    vf = (
        "scale=1920:1080:force_original_aspect_ratio=decrease,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30,"
        "zoompan=z='1.0+0.045*sin(on/115)':"
        "x='iw/2-(iw/zoom/2)+18*sin(on/95)':"
        "y='ih/2-(ih/zoom/2)+12*cos(on/125)':d=1:s=1920x1080:fps=30,"
        f"subtitles=filename='{subtitle_path}':force_style='FontName=DejaVu Sans,FontSize=18,"
        "PrimaryColour=&H00FFFFFF,BackColour=&HCC080D16,BorderStyle=3,Outline=0,"
        "Shadow=0,Alignment=2,MarginV=28,WrapStyle=2'"
    )
    import subprocess
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_file),
        "-i", str(audio), "-vf", vf, "-t", f"{duration:.3f}", "-shortest",
        "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output),
    ], check=True)
    if not output.is_file() or output.stat().st_size < 100_000:
        raise RuntimeError("O vídeo de apresentação está ausente ou abaixo do tamanho mínimo.")


async def make_audio(text: str, path: Path):
    await edge_tts.Communicate(text, VOICE, rate="+3%").save(str(path))


def build_product_keyword_intro(name: str, keyword: str) -> str:
    display_name = build_display_product_name(name)
    return f"Na categoria {str(keyword).strip()}, conheça: {display_name}."


def build_product_seo_title(name: str, keyword: str) -> str:
    """Use a short product label plus the category keyword, never the full seller listing title."""
    name = build_display_product_name(name)
    keyword = str(keyword).strip()
    if not keyword:
        return name[:100]
    suffix = f" | {keyword}"
    if len(suffix) >= 100:
        suffix = f" | {keyword[:90].rstrip()}"
    return f"{name[:100 - len(suffix)].rstrip()}{suffix}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--products-json", type=Path, required=True)
    parser.add_argument("--date", default=datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat())
    parser.add_argument("--slot", type=int, choices=range(1, 12), default=None)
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

    original_name = str(product["name"]).strip()
    name = clean_product_name(original_name, str(product.get("shop_name") or ""))
    source_keyword = str(product.get("keyword") or "ofertas e produtos online").strip()
    keyword = infer_product_category(name, source_keyword)
    display_name = build_display_product_name(name)
    if len(name) > len(display_name):
        print(f"PRODUCT_DISPLAY_NAME_COMPACTED: {name[:120]!r} -> {display_name!r}", flush=True)
    gallery_images = fetch_product_gallery_images(
        str(product.get("product_url") or ""), item_id, day, image_path, max_images=8
    )
    visual_images = gallery_images
    if len(gallery_images) == 1:
        visual_images = create_product_visual_variants(image_path, day)
    similar_images = search_similar_images(name, image_path, day)

    highlights = {
        "casa e decoração": "Uma opção para compor os ambientes e deixar a casa com a sua cara.",
        "cozinha": "Pode trazer praticidade para a rotina e as tarefas da cozinha.",
        "organização": "Pode ajudar a manter objetos e espaços mais organizados.",
        "eletrônicos": "Confira recursos, conexões e compatibilidade para escolher com segurança.",
        "beleza": "Confira composição, modo de uso e indicação diretamente no anúncio.",
        "acessórios": "Um detalhe para complementar o visual e o seu estilo.",
        "pet": "Confira medidas e indicação para o porte e as necessidades do seu pet.",
        "ferramentas": "Pode apoiar tarefas do dia a dia; confira especificações e uso indicado.",
        "moda": "Confira medidas, material e caimento nas informações do anúncio.",
        "utilidades domésticas": "Pode facilitar pequenas tarefas e trazer praticidade para casa.",
        "celulares e acessórios": "Confira compatibilidade, conexões e recursos antes de escolher.",
        "informática": "Confira especificações e compatibilidade com seus equipamentos.",
        "áudio e vídeo": "Veja os recursos de áudio e imagem e confira a compatibilidade.",
        "esportes e lazer": "Uma opção para acompanhar atividades, treinos e momentos de lazer.",
        "brinquedos": "Confira a faixa etária recomendada, materiais e orientações de segurança.",
        "bebês e crianças": "Confira idade indicada, medidas e orientações de segurança no anúncio.",
        "papelaria": "Uma opção prática para estudos, escritório e organização.",
        "automotivo": "Confira modelo, ano e compatibilidade com seu veículo.",
        "jardinagem": "Pode ajudar nos cuidados com plantas e na manutenção do jardim.",
        "saúde e cuidados pessoais": "Confira as características, instruções e indicação de uso do produto.",
    }
    benefit = highlights.get(keyword.lower(), "Veja como este produto pode se encaixar na sua rotina.")
    rating = product.get("rating")
    rating_line = ""
    try:
        rating_value = float(rating)
        if 0 < rating_value <= 5:
            rating_line = f"A avaliação informada no anúncio é de {rating_value:.1f} de 5 estrelas. "
    except (TypeError, ValueError):
        pass

    trending_topic = str(product.get("trending_topic") or "").strip()
    narration = (
        f"{build_product_keyword_intro(display_name, keyword)} "
        f"{benefit} "
        "Observe as imagens e confira no anúncio os materiais, medidas, recursos e o que acompanha o produto. "
        f"{rating_line}"
        "Para ver todos os detalhes e comprar, acesse o link que está na descrição deste vídeo. "
        "Se gostou, deixe seu like e inscreva-se no canal para acompanhar mais achadinhos."
    )

    title = build_product_seo_title(display_name, keyword)
    research = research_keyword(f"{name} {keyword}", "shopee")

    site_url = os.getenv("SHOPEE_SITE_URL", "").strip()
    if not site_url:
        feed_url = os.getenv("SHOPEE_FEED_URL", "").strip()
        if feed_url.endswith("/api/youtube-products"):
            site_url = feed_url.removesuffix("/api/youtube-products")

    description_parts = [
        display_name,
        "",
        "🛒🔥 COMPRE AQUI — LINK OFICIAL DE AFILIADO:",
        f"👉 {affiliate_url}",
        "",
        f"Conheça {display_name}, na categoria {keyword}. {benefit} Veja fotos e confira as características e a disponibilidade diretamente na Shopee.",
        *( [f"Avaliação informada no anúncio: {rating_value:.1f}/5 estrelas."] if rating_line else [] ),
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
    for candidate in [hashtag(display_name), hashtag(keyword), "#Shopee", "#Achadinhos"]:
        if candidate and candidate.lower() not in {value.lower() for value in relevant_hashtags}:
            relevant_hashtags.append(candidate)
    description_parts.extend(["", " ".join(relevant_hashtags[:5])])
    description = "\n".join(description_parts)

    tag_candidates = [
        display_name, f"{display_name} shopee", keyword, "shopee", "achadinhos shopee",
        "produtos shopee", "compras online", "ofertas online",
        *sorted(words(name)),
        *sorted(words(keyword)),
    ]
    tags = list(dict.fromkeys(tag.strip() for tag in tag_candidates if tag.strip()))[:20]

    scene = day / f"{stem}-scene.jpg"
    story_slides = make_story_slides(
        display_name, keyword, image_path, similar_images, day, benefit, gallery_images=visual_images
    )
    audio = day / f"{stem}.mp3"
    subtitles = day / f"{stem}.srt"
    video = day / f"{stem}.mp4"
    thumbnail = day / f"{stem}.jpg"
    make_scene(display_name, image_path, similar_images, scene)
    asyncio.run(make_audio(narration, audio))
    probe = __import__("subprocess").run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        capture_output=True, text=True, check=True,
    )
    duration = float(probe.stdout.strip())
    build_srt(narration, duration, subtitles)
    render_story_video(story_slides, audio, subtitles, video, duration)
    make_product_thumbnail(image_path, display_name, thumbnail, product_visuals=visual_images)

    metadata = {
        "channel": "shopee", "date": args.date, "slot": slot, "content_id": item_id,
        "content_type": "shopee_product", "title": title, "primary_keyword": keyword,
        "youtube_agent_research": research, "spoken_keyword": keyword, "description": description,
        "tags": tags, "video": str(video), "thumbnail": str(thumbnail),
        "subtitles": str(subtitles), "product_id": item_id,
        "affiliate_url": affiliate_url, "source": feed["source"],
        "discovery_mode": feed.get("discovery_mode", "shopee_category_fallback"),
        "trending_topic": trending_topic or None,
        "trend_match_terms": product.get("trend_match_terms", []),
        "original_product_name": original_name,
        "display_product_name": display_name,
        "similar_images": [{k: v for k, v in item.items() if k != "path"} for item in similar_images],
        "product_gallery_images_used": len(gallery_images),
        "product_visual_variants_used": len(visual_images),
        "product_visual_mode": "official_gallery" if len(gallery_images) > 1 else "single_photo_crop_variations",
        "video_format": "landscape_16_9", "video_width": 1920, "video_height": 1080,
    }
    video.with_suffix(".json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SHOPEE_VIDEO_READY: {video}")
    print(f"SEO_TITLE: {title}")
    print(f"SEO_TAGS: {', '.join(tags)}")
    print(f"SIMILAR_IMAGES_USED: {len(similar_images)}")
    print(f"PRODUCT_GALLERY_PHOTOS_USED: {len(gallery_images)}")
    print(f"PRODUCT_VISUAL_VARIANTS_USED: {len(visual_images)}")
    print(f"PRODUCT_SOURCE: {feed['source']} | product_id={item_id} | slot={slot}")


if __name__ == "__main__":
    main()
