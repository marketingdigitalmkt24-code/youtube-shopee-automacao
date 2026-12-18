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
from zoneinfo import ZoneInfo

import edge_tts
import requests
from youtube_agent_research import (build_tags, choose_variant, hashtags_line, load_learnings,
                                    log_seo, relevant_suggestions, research_keyword, seo_audit,
                                    trim_words)
from PIL import Image, ImageDraw

from video_common import (
    W, H, build_srt, used_content_ids,
)

SCHEDULE = [(8, 0), (9, 30), (11, 0), (12, 30), (14, 0), (15, 30), (17, 0), (18, 30), (20, 0), (21, 30), (16, 30)]
OUT = Path("video-automation/output/affiliate/shopee")
VOICE = os.getenv("AFFILIATE_TTS_VOICE", "pt-BR-AntonioNeural")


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
    # Medidas e volumes saem do nome curto ("1L/ 1,5L/ 2L", "21,6CM*16,6CM", "500ml").
    unit = r"(?:metros?|polegadas?|cm|mm|m|ml|l|litros?|kg|g)(?![a-zà-ÿ])"
    name = re.sub(
        rf"(?i)\b\d+(?:[,.]\d+)?\s*{unit}(?:\s*[*x×/]\s*\d+(?:[,.]\d+)?\s*{unit})*",
        " ", name,
    )
    # Barras que sobraram sem palavra dos dois lados ("Térmica / /"), mantendo "Prata/Preto".
    name = re.sub(r"(?<![\w])/|/(?![\w])", " ", name)
    # Opções de quantidade do vendedor no início ("2/5/10 Pcs", "1 Unidade", "Kit 3 Peças")
    # não identificam o produto e roubam o espaço do título/miniatura.
    name = re.sub(
        r"(?i)^\s*(?:kit\s+(?:c/\s*|com\s+|de\s+)?)?\d+(?:\s*/\s*\d+)*\s*"
        r"(?:pcs|p[cç]s|pe[cç]as?|unidades?|unid|und|un|pares?)\b\.?\s*(?:de\s+)?",
        "", name,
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
        # Não terminar o título numa palavra solta ("... Case A", "... Kit de").
        dangling = {"a", "o", "e", "de", "da", "do", "das", "dos", "com", "para", "em", "pra", "c/"}
        parts = compact.split()
        while len(parts) > 2 and parts[-1].casefold() in dangling:
            parts.pop()
        compact = " ".join(parts)
    return compact or name[:max_chars].rstrip() or "Produto Shopee"


def infer_product_category(product_name: str, source_keyword: str) -> str:
    """Prefer product-title evidence over a broad API search bucket."""
    from variety import identify
    if identify(product_name)[0]=="informática":
        return "informática"
    tokens = words(product_name)
    kitchen_terms = {
        "tampa", "tampas", "alimento", "alimentos", "cozinha", "pote", "potes",
        "panela", "panelas", "talher", "talheres", "utensilio", "utensilios",
        "descartavel", "descartaveis", "garrafa", "garrafas", "copos", "prato",
        "pratos", "forma", "forminha", "assadeiras", "omeleteira", "torneira", "airfryer",
        "liquidificador", "cafeteira", "sanduicheira", "chaleira", "frigideira", "termica",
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
        "catraca", "soquete", "soquetes", "trena", "parafuso", "parafusos",
    }
    if tokens & tool_terms:
        return "ferramentas"
    pet_terms = {"cachorro", "cães", "cao", "gato", "gatos", "coleira", "racao", "pet"}
    if tokens & pet_terms:
        return "pet"
    organization_terms = {"organizador", "organizadores", "organizadora", "organizadoras", "gaveta",
                          "gavetas", "colmeia", "cabide", "cabides", "prateleira", "nicho", "nichos"}
    if tokens & organization_terms:
        return "organização"
    decor_terms = {"almofada", "almofadas", "tapete", "tapetes", "cortina", "cortinas", "quadro",
                   "quadros", "luminaria", "abajur", "vaso", "vasos", "decoracao", "decorativo", "decorativa"}
    if tokens & decor_terms:
        return "casa e decoração"
    toy_terms = {"brinquedo", "brinquedos", "boneca", "bonecas", "carrinho", "pelucia", "pelucias",
                 "aviao", "planador", "lego", "quebra", "cabeca", "miniatura", "miniaturas", "craque"}
    if tokens & toy_terms:
        return "brinquedos"
    baby_terms = {"bebe", "bebes", "maternidade", "fralda", "fraldas", "mamadeira", "chupeta", "enxoval"}
    if tokens & baby_terms:
        return "bebês e crianças"
    beauty_terms = {"maquiagem", "batom", "perfume", "creme", "skincare", "serum",
                    "retinal", "retinol", "hidratante", "shampoo", "condicionador", "protetor", "cilios"}
    if tokens & beauty_terms:
        return "beleza"
    fashion_terms = {"vestido", "camiseta", "calca", "calça", "sapato", "tenis", "tênis", "bolsa",
                     "biquini", "maio", "sunga", "blusa", "saia", "cropped", "camisa", "pijama",
                     "bota", "sandalia", "chinelo", "jaqueta", "moletom", "conjunto"}
    if tokens & fashion_terms:
        return "moda"
    allowed_categories = {
        "casa e decoração", "cozinha", "organização", "eletrônicos", "beleza",
        "acessórios", "pet", "ferramentas", "moda", "utilidades domésticas",
        "celulares e acessórios", "informática", "áudio e vídeo", "esportes e lazer",
        "brinquedos", "bebês e crianças", "papelaria", "automotivo", "jardinagem",
        "saúde e cuidados pessoais",
    }
    # Sem evidência no título, a busca por categoria da Shopee nem sempre acerta (ex.: avião de
    # brinquedo na busca "cozinha"). Só usa a categoria da busca se o título também a menciona.
    keyword = source_keyword.casefold().strip()
    if keyword in allowed_categories and words(keyword) & tokens:
        return source_keyword
    return "achadinhos shopee"


def hashtag(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    parts = re.findall(r"[A-Za-z0-9]+", normalized)
    return "#" + "".join(part[:1].upper() + part[1:] for part in parts) if parts else ""


def fetch_product_gallery_images(product_url: str, item_id: str, output_dir: Path, primary_image: Path,
                                 max_images: int = 8, primary_image_url: str = "") -> list[Path]:
    """Fetch additional public gallery images from the official Shopee product page.

    This uses an ordinary unauthenticated HTTPS page request only: no cookies,
    account session, private endpoints, or anti-bot bypass. If the page does not
    expose usable gallery assets, the official Affiliate API image remains the fallback.
    """
    from urllib.parse import urlparse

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

    # Regra 2 do canal: só fotos do PRÓPRIO anúncio. A página também traz banners e
    # produtos recomendados, então nada de varrer todas as URLs de imagem: usamos só a
    # lista "images" do item — a que contém a foto principal do anúncio, se conhecida.
    primary_key = urlparse(str(primary_image_url or "")).path.rsplit("/", 1)[-1].split("_tn")[0]
    arrays = []
    for match in re.finditer(r"""["'](?:images|imageList|image_list)["']\s*:\s*\[([^\]]{1,12000})\]""", page, re.IGNORECASE):
        keys = [key for key in re.findall(r"""["']([^"']+)["']""", match.group(1))
                if re.fullmatch(r"[A-Za-z0-9_-]{8,}", key)]
        if keys:
            arrays.append(keys)
    own = []
    if primary_key:
        own = next((keys for keys in arrays if primary_key in keys), [])
    elif arrays:
        own = arrays[0]
    if not own:
        print("PRODUCT_GALLERY_NOT_FOUND: galeria do anúncio não identificada; usando a foto principal.")
        return [primary_image]
    urls = list(dict.fromkeys("https://down-br.img.susercontent.com/file/" + key for key in own))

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
    keyword: str = "",
):
    """Click-oriented "Achadinhos Shopee" thumbnail from the official listing photos.

    See thumbnails.py: orange sunburst, product photo as the hero, short
    product headline, category pill and "link na descrição" call to action.
    """
    from thumbnails import make_shopee_thumbnail

    make_shopee_thumbnail([product_image, *(product_visuals or [])], product_name, output, keyword=keyword)


_SLIDE_BACKGROUND: Image.Image | None = None


def _shopee_slide_background() -> Image.Image:
    """Fundo laranja Shopee (raios + pontos), o mesmo visual da thumbnail, em 1920x1080."""
    global _SLIDE_BACKGROUND
    if _SLIDE_BACKGROUND is None:
        from thumbnails import _background

        _SLIDE_BACKGROUND = _background().resize((W, H), Image.Resampling.LANCZOS)
    return _SLIDE_BACKGROUND.copy()


def _photo_hero(path: Path, size: tuple[int, int]) -> Image.Image:
    """Cartão branco com a foto oficial inteira (sem cortar o produto) e sombra."""
    from thumbnails import _photo_card

    return _photo_card(path, size, 48, border=18)


def make_story_slides(product_name: str, keyword: str, image_path: Path, output_dir: Path,
                      benefit: str, gallery_images: list[Path] | None = None) -> list[Path]:
    """Roteiro em 4 cenas no estilo do canal: laranja Shopee + foto oficial em destaque.

    Cada cena mostra UMA foto oficial do anúncio, grande, para o espectador ver o produto
    (no lugar da antiga grade de 4 miniaturas). Nunca mostra preço nem promessa.
    """
    from thumbnails import ANTON, INK, ORANGE, POPPINS, WHITE, YELLOW, _font, _starburst, _wrap

    photos = [Path(p) for p in (gallery_images or []) if Path(p).is_file()] or [image_path]
    category = str(keyword or "").strip()
    scenes = [
        ("ACHADINHO DA SHOPEE", product_name, f"Categoria: {category}" if category else "Veja este achadinho"),
        ("POR QUE VALE OLHAR", benefit, "Veja as fotos oficiais do anúncio"),
        ("CONFIRA OS DETALHES", "Medidas, material e o que acompanha estão no anúncio.", "Preço e frete atualizados na Shopee"),
        ("GOSTOU?", "LINK NA DESCRIÇÃO", "É o primeiro link da descrição"),
    ]
    slides = []
    for index, (eyebrow, headline, subline) in enumerate(scenes):
        canvas = _shopee_slide_background()
        photo = photos[index % len(photos)] if index < 3 else photos[0]
        hero = _photo_hero(photo, (820, 820)).rotate(-3 if index % 2 else 3, resample=Image.Resampling.BICUBIC, expand=True)
        canvas.paste(hero, (1010, 50), hero)
        draw = ImageDraw.Draw(canvas)

        # Selo "ACHADINHO SHOPEE!" (marca do canal) em todas as cenas.
        _starburst(draw, 170, 150, 125, 98, 16, YELLOW, INK)
        sticker_font = _font(POPPINS, 34)
        for line_index, word in enumerate(("ACHADINHO", "SHOPEE!")):
            width = draw.textbbox((0, 0), word, font=sticker_font)[2]
            draw.text((170 - width / 2, 108 + line_index * 42), word, font=sticker_font, fill=INK)

        eyebrow_font = _font(POPPINS, 34)
        eyebrow_width = draw.textbbox((0, 0), eyebrow, font=eyebrow_font)[2]
        draw.rounded_rectangle((330, 120, 330 + eyebrow_width + 56, 184), radius=32, fill=WHITE)
        draw.text((358, 127), eyebrow, font=eyebrow_font, fill=ORANGE)

        # Título em Anton (mesma fonte da thumbnail), última linha em amarelo.
        text = str(headline).upper() if index in (0, 3) else str(headline)
        family = ANTON if index in (0, 3) else POPPINS
        size = 118 if index in (0, 3) else 68
        while size > 40:
            font = _font(family, size)
            lines = _wrap(draw, text, font, 880)
            if len(lines) <= 4 and len(lines) * size * 1.12 <= 500:
                break
            size -= 4
        font = _font(family, size)
        lines = _wrap(draw, text, font, 880)[:4]
        y = 250 + max(0, (500 - int(len(lines) * size * 1.12)) // 2)
        for line_index, line in enumerate(lines):
            color = YELLOW if (index in (0, 3) and line_index == len(lines) - 1) else WHITE
            draw.text((76, y + 5), line, font=font, fill=(90, 20, 0), stroke_width=6, stroke_fill=(90, 20, 0))
            draw.text((72, y), line, font=font, fill=color, stroke_width=6, stroke_fill=INK)
            y += int(size * 1.12)

        sub_font = _font(POPPINS, 36)
        sub_width = draw.textbbox((0, 0), subline, font=sub_font)[2]
        draw.rounded_rectangle((72, 780, 72 + sub_width + 120 if index == 3 else 72 + sub_width + 56, 850), radius=35, fill=INK, outline=WHITE, width=4)
        draw.text((100, 790), subline, font=sub_font, fill=YELLOW)
        if index == 3:
            arrow_x = 100 + sub_width + 22
            draw.polygon([(arrow_x, 802), (arrow_x + 40, 802), (arrow_x + 20, 836)], fill=YELLOW)

        slide = output_dir / f"story-slide-{index + 1}.jpg"
        canvas.save(slide, "JPEG", quality=93, optimize=True)
        slides.append(slide)
    return slides


def render_story_video(slides: list[Path], audio: Path, subtitles: Path, output: Path, duration: float,
                       size: tuple[int, int] = (1920, 1080), subtitle_style: str = "",
                       fade: float = 0.45, zoom_amount: float = 0.07, insert=None, code_info=None):
    """Renderiza as cenas com zoom lento (Ken Burns), transições suaves, narração e legendas.

    size=(1080, 1920) gera o Short vertical; subtitle_style substitui o estilo padrão.
    """
    import subprocess

    if len(slides)==1 and slides[0].suffix==".mp4":
        count,segment,last=1,1.2,"base"
        inputs=["-i",str(slides[0])]
        filters=[f"[0:v]fps=30,scale={size[0]}:{size[1]},setsar=1[base]"]
    else:
        count = max(1, len(slides))
        fade = fade if count > 1 else 0.0
        # Cada cena dura o mesmo; as transições se sobrepõem, então somamos o tempo delas.
        segment = max(1.0 if fade == 0 else 2.5, (duration + fade * (count - 1)) / count)
        frames = int(round(segment * 30))
        inputs, filters = [], []
        for index, slide in enumerate(slides):
            inputs.extend(["-loop", "1", "-framerate", "30", "-t", f"{segment:.3f}", "-i", str(slide)])
            zoom_in = index % 2 == 0
            zoom = (f"1.0+{zoom_amount}*on/{frames}" if zoom_in
                    else f"{1 + zoom_amount:.3f}-{zoom_amount}*on/{frames}")
            filters.append(
                f"[{index}:v]scale={int(size[0] * 1.2)}:{int(size[1] * 1.2)},"
                f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={size[0]}x{size[1]}:fps=30,"
                f"trim=duration={segment:.3f},setpts=PTS-STARTPTS,fps=30,format=yuv420p[v{index}]"
            )
        last = "v0"
        transitions = ["fade", "slideleft", "fade", "slideleft"]
        if fade == 0 and count > 1:
            # Cortes secos (ritmo de Shorts): concatena os planos em sequência.
            filters.append("".join(f"[v{index}]" for index in range(count)) + f"concat=n={count}:v=1:a=0[cut]")
            last = "cut"
        for index in range(1, count if fade > 0 else 1):
            offset = index * (segment - fade)
            label = f"x{index}"
            filters.append(
                f"[{last}][v{index}]xfade=transition={transitions[index % len(transitions)]}:"
                f"duration={fade:.2f}:offset={offset:.3f},fps=30[{label}]"
            )
            last = label
    extra_inputs = []
    if insert and duration >= 4:
        path, mode = insert
        w,h=size
        start=min(1.35,duration*.17) if h>w else 2.0
        length=min(duration-start-max(2.1,2*segment if h>w else 3),
                   6 if mode=="footage" else 3.0)
        if mode=="footage":
            start=0.0
            length=min(24,duration-max(2.8,duration*.23))
        if length>1:
            extra_inputs=["-i",str(path)]
            speed=1 if mode=="footage" else length/3
            filters.append(f"[{count+1}:v]setpts=(PTS-STARTPTS)*{speed:.5f},fps=30,"
                           f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x15213B,"
                           f"setsar=1,trim=duration={length:.3f},setpts=PTS-STARTPTS+{start:.3f}/TB[demo]")
            filters.append(f"[{last}][demo]overlay=eof_action=pass:repeatlast=0:enable='between(t,{start:.3f},{start+length:.3f})'[usedemo]")
            last="usedemo"
    if code_info:
        from PIL import ImageFont
        code=str(code_info["code"])
        if not code.isdecimal():
            raise ValueError("Código do site inválido")
        vertical=size[1]>size[0]
        real_demo=bool(insert and insert[1]=="footage")
        badge=Image.new("RGBA",(580,152 if real_demo else 100),(0,0,0,0))
        draw=ImageDraw.Draw(badge)
        draw.rounded_rectangle((2,2,577,97),44,fill="#13203B",outline="#FFAB41",width=5)
        font=ImageFont.truetype("DejaVuSans-Bold.ttf",54)
        draw.text((290,50),"CÓDIGO "+code,font=font,anchor="mm",fill="white")
        if real_demo:
            draw.rounded_rectangle((10,101,570,151),20,fill="#13203B")
            draw.text((290,126),"achadinhosnainternet.online",font=ImageFont.truetype("DejaVuSans-Bold.ttf",30),
                      anchor="mm",fill="#FFCC73")
        path=output.with_suffix(".badge.png")
        badge.save(path)
        idx=count+1+int(bool(extra_inputs))
        extra_inputs.extend(["-i",str(path)])
        pos="(W-w)/2:122" if vertical else "W-w-44:36"
        filters.append(f"[{last}][{idx}:v]overlay={pos}:eof_action=repeat:repeatlast=1[withcode]")
        last="withcode"
    subtitle_path = str(subtitles.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    style = subtitle_style or (
        "FontName=DejaVu Sans,FontSize=17,PrimaryColour=&H00FFFFFF,OutlineColour=&H40080D16,"
        "BorderStyle=3,Outline=2,Shadow=0,Alignment=2,MarginV=14,WrapStyle=0"
    )
    filters.append(f"[{last}]subtitles=filename='{subtitle_path}':force_style='{style}'[vout]")
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", *inputs, "-i", str(audio), *extra_inputs,
        "-filter_complex", ";".join(filters), "-map", "[vout]", "-map", f"{count}:a",
        "-t", f"{duration:.3f}", "-r", "30",
        "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output),
    ], check=True)
    if not output.is_file() or output.stat().st_size < 100_000:
        raise RuntimeError("O vídeo de apresentação está ausente ou abaixo do tamanho mínimo.")


async def make_audio(text: str, path: Path, rate: str = "+3%"):
    await edge_tts.Communicate(text, VOICE, rate=rate).save(str(path))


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


def build_product_search_title(display_name: str, keyword: str, hook: str = "") -> str:
    """Título para busca: produto + "Shopee" (termo de altíssima busca) + gancho + categoria.

    Ex.: "Mini Processador Elétrico da Shopee: vale a pena? | cozinha".
    O nome do produto fica no início; se não couber, o gancho sai antes do produto ser cortado.
    """
    name = build_display_product_name(display_name)
    keyword = str(keyword).strip()
    suffix = f" | {keyword}" if keyword else ""
    if hook.lower() == "achadinho da shopee":
        base, hook = f"Achadinho da Shopee: {name}", ""
    else:
        base = name if "shopee" in name.lower() else f"{name} da Shopee"
    for candidate in (f"{base}: {hook}{suffix}" if hook else "", f"{base}{suffix}"):
        if candidate and len(candidate) <= 100:
            return candidate
    return f"{trim_words(base, 100 - len(suffix))}{suffix}"


SHORT_SUBTITLE_STYLE = (
    # PlayRes padrão do SRT é 384x288: Alignment=2 + MarginV=58 põe a legenda na parte de baixo
    # da foto (~ y 1380-1530 px), acima da interface do Shorts e abaixo do CTA. Em BorderStyle=3
    # a cor da caixa vem de OutlineColour.
    "FontName=DejaVu Sans,FontSize=11,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H40080D16,"
    "BorderStyle=3,Outline=2,Shadow=0,Alignment=2,MarginV=58,MarginL=24,MarginR=24,WrapStyle=0"
)


def build_short_package(day: Path, stem: str, display_name: str, keyword: str, benefit: str,
                        photos: list[Path], main_title: str, affiliate_url: str, hashtags: str,
                        slot: int = 11, platform: str = "youtube", date: str = "",
                        code_info: dict | None = None, item_id="", demo_name="") -> dict:
    """Gera o Short vertical do mesmo produto (narração própria, até 10 s).

    Em horários só de Short (sem vídeo horizontal) o Short não fala de "vídeo completo".
    """
    from shorts import (SHORT_CODE_MAX_SECONDS, SHORT_MAX_SECONDS, build_short_description, build_short_narration,
                        build_short_title, choose_short_hook, make_short_slides, shot_count, slot_has_horizontal)
    import zlib

    from product_code import code_line

    has_full_video = slot_has_horizontal(slot, date)
    # Mesmo gancho para o mesmo produto em todas as redes (A/B medido pelo título do Short).
    hook = choose_short_hook(zlib.crc32(f"{display_name}|{date}".encode("utf-8")) + slot)
    label = platform if platform in ("facebook", "instagram") else "short"
    short_dir = day / f"{stem}-{label}"
    short_dir.mkdir(parents=True, exist_ok=True)
    audio = short_dir / f"{label}.mp3"
    subtitles = short_dir / f"{label}.srt"
    video = day / f"{stem}-{label}.mp4"

    def audio_seconds() -> float:
        probe = __import__("subprocess").run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
            capture_output=True, text=True, check=True,
        )
        return float(probe.stdout.strip())

    # Até SHORT_MAX_SECONDS: acelera a voz e, se ainda passar, encurta o nome falado.
    duration = 0.0
    # No Instagram a fala tem o código: começa na velocidade normal para os dígitos ficarem claros.
    spoken = bool((code_info or {}).get("code")) and platform in ("youtube", "instagram")
    rates = (((0, "+0%"), (0, "+10%"), (3, "+10%"), (2, "+15%"), (2, "+20%")) if spoken
             else ((0, "+15%"), (0, "+25%"), (4, "+25%"), (3, "+30%"), (2, "+35%")))
    # Sem código: até 10 s. Com o código falado (Short do YouTube e Reels) há folga: até 15 s.
    max_seconds = SHORT_CODE_MAX_SECONDS if spoken or platform == "instagram" else SHORT_MAX_SECONDS
    for max_words, rate in rates:
        narration = build_short_narration(display_name, keyword, benefit, has_full_video=has_full_video,
                                          max_words=max_words, platform=platform,
                                          code=(code_info or {}).get("code"), hook=hook)
        asyncio.run(make_audio(narration, audio, rate=rate))
        duration = audio_seconds()
        if duration <= max_seconds:
            break
    if duration > max_seconds:
        raise RuntimeError(f"Narração do {label} acima de {max_seconds:.0f}s ({duration:.1f}s).")
    print(f"{label.upper()}_NARRATION: {duration:.1f}s | {narration}", flush=True)
    build_srt(narration, duration, subtitles)
    from showcase import showcase
    from shorts import comment_keyword
    cta={"youtube":"Acesse o site pelo canal" if code_info else "Veja o link na descrição",
         "facebook":"Abra o link da descrição","instagram":"Acesse o link na bio"}[platform]
    if platform in ("facebook","instagram") and comment_keyword():
        cta=f"Comente {comment_keyword()}"
    if code_info and platform!="facebook" and not (platform=="instagram" and comment_keyword()):
        cta={"instagram":"Link na bio","youtube":"Link no canal","facebook":"Link na descrição"}[platform]+f" • Código {code_info['code']}"
    base,mode,source=showcase(demo_name or display_name,photos,short_dir,duration,True,platform,item_id,cta,display_name)
    insert=(source,"footage") if source else None
    print(f"PRODUCT_SHOWCASE: {platform} {mode}")
    render_story_video([base], audio, subtitles, video, duration, insert=insert,code_info=code_info, size=(1080, 1920),
                       subtitle_style=SHORT_SUBTITLE_STYLE)
    return {
        "video": str(video), "subtitles": str(subtitles),
        "title": build_short_title(main_title, display_name, hook),
        "hook": hook,
        "description_template": build_short_description(affiliate_url, display_name, keyword, hashtags,
                                                        has_full_video=has_full_video,
                                                        code_line=code_line(code_info)),
        "product_code": (code_info or {}).get("code"),
        "spoken_keyword": keyword, "video_width": 1080, "video_height": 1920,
        "has_full_video": has_full_video,
    }


DEFAULT_SITE_URL = "https://marketingdigitalmkt24-code.github.io/youtube-shopee-automacao/"


def live_site_url() -> str:
    """Vitrine no GitHub Pages: só entra na descrição quando o site já está no ar."""
    try:
        response = requests.head(DEFAULT_SITE_URL, timeout=8, allow_redirects=True)
        if response.status_code != 200:
            return ""
        # Com domínio próprio configurado no GitHub Pages, o github.io redireciona: usa o domínio final.
        final = str(getattr(response, "url", "") or DEFAULT_SITE_URL)
        return final if final.startswith("https://") else DEFAULT_SITE_URL
    except requests.RequestException:
        return ""


def build_facebook_package(day: Path, stem: str, display_name: str, keyword: str, benefit: str,
                           photos: list[Path], title: str, affiliate_url: str, product: dict,
                           date: str, slot: int, code_info: dict | None = None) -> dict | None:
    """Vídeo vertical do Facebook (fala "clica no link da descrição") com link de rastreio.

    Só é gerado quando a página está configurada (FACEBOOK_PAGE_ID) e o horário posta no
    Facebook (5 por dia). O link de rastreio leva sub_ids facebook/data/horário para o
    relatório de conversões da Shopee; o YouTube continua com o link de afiliado de sempre.
    """
    from fetch_shopee_products import generate_tracking_link, tracking_sub_ids
    from shorts import build_facebook_description, slot_posts_facebook

    if not os.getenv("FACEBOOK_PAGE_ID", "").strip() or not slot_posts_facebook(slot, date):
        return None
    sub_ids = tracking_sub_ids("facebook", date, slot)
    tracking_url = generate_tracking_link(
        str(product.get("product_url") or ""), sub_ids,
        os.getenv("SHOPEE_APP_ID", "").strip(), os.getenv("SHOPEE_APP_SECRET", "").strip(),
    )
    if not tracking_url:
        print("FACEBOOK_TRACKING_FALLBACK: usando o link de afiliado sem sub_ids.", flush=True)
    hashtags = hashtags_line(["#AchadinhosShopee", hashtag(display_name), hashtag(keyword), "#Shopee"], limit=4)
    package = build_short_package(day, stem, display_name, keyword, benefit, photos, title,
                                  affiliate_url, hashtags, slot=slot, platform="facebook", date=date,
                                  code_info=code_info,item_id=product.get("item_id"),demo_name=product.get("name"))
    link = tracking_url or affiliate_url
    from product_code import code_line

    package.update({
        "title": build_display_product_name(display_name)[:90] + " da Shopee",
        "description": build_facebook_description(link, display_name, keyword, benefit, hashtags,
                                                  code_line=code_line(code_info)),
        "tracking_url": link, "tracking_sub_ids": sub_ids if tracking_url else [],
    })
    package.pop("description_template", None)
    print(f"FACEBOOK_READY: {package['video']} | link={link}", flush=True)
    return package


def instagram_configured() -> bool:
    return any(os.getenv(name, "").strip() for name in
               ("INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_ACCOUNT_ID", "FACEBOOK_PAGE_ID"))


def build_instagram_package(day: Path, stem: str, display_name: str, keyword: str, benefit: str,
                            photos: list[Path], title: str, affiliate_url: str, date: str, slot: int,
                            code_info: dict | None = None, searches: list[str] | None = None, item_id="", demo_name="") -> dict | None:
    """Reels do Instagram: fala e mostra o código do produto no site (link na legenda não é clicável)."""
    from shorts import build_instagram_caption, slot_posts_instagram

    if not instagram_configured() or not slot_posts_instagram(slot, date):
        return None
    hashtags = hashtags_line(["#AchadinhosShopee", hashtag(display_name), hashtag(keyword), "#Shopee"], limit=4)
    package = build_short_package(day, stem, display_name, keyword, benefit, photos, title, affiliate_url,
                                  hashtags, slot=slot, platform="instagram", date=date, code_info=code_info,item_id=item_id,demo_name=demo_name)
    package.update({"caption": build_instagram_caption(display_name, keyword, benefit, hashtags, code_info,
                                                              searches)})
    for key in ("description_template", "title"):
        package.pop(key, None)
    print(f"INSTAGRAM_READY: {package['video']} | código={(code_info or {}).get('code') or 'sem código (link na bio)'}",
          flush=True)
    return package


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
    from product_motion import footage, kind
    from fetch_shopee_products import is_eligible_product
    from variety import recent,key,reserve
    from buying_intent import ranked,score,evidence
    products=ranked(products)
    seen=recent(args.date)
    available=[p for p in products if str(p.get("item_id","")).strip() not in used and key(p["name"]) not in seen]
    if not available:
        from fetch_shopee_products import KEYWORDS,fetch_products,rank_products
        for offset in range(1,5):
            try:
                offers=fetch_products(KEYWORDS[(slot+offset)%len(KEYWORDS)],os.environ["SHOPEE_APP_ID"],os.environ["SHOPEE_APP_SECRET"])
            except (RuntimeError,requests.RequestException):
                continue
            available=[p for p in ranked(offers) if str(p["item_id"]) not in used and key(p["name"]) not in seen]
            if available:
                break
    from international_demos import approved, prepare
    def priority(p):
        trend=bool(p.get("trending_topic") or p.get("viral_reference") or p.get("viral_match"))
        return (score(p),approved(p) or bool(footage(p.get("item_id"))),trend,p.get("viral_match")=="link",
                bool(p.get("recent_candidate")),bool(footage(p.get("item_id"))),kind(str(p.get("name","")))!="detail")
    # Preserve ranking within each group and limit reordering to the first offers.
    product = max(available,key=priority,default=None)
    if product is None:
        raise RuntimeError("Sem oferta inédita com preço, demanda, avaliação e comissão válidos.")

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
        str(product.get("product_url") or ""), item_id, day, image_path, max_images=8,
        primary_image_url=image_url,
    )
    visual_images = gallery_images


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
    benefit = highlights.get(keyword.lower(), "Confira se esta opção atende ao que você procura.")
    print("OFFER_SELECTED",item_id,score(product),evidence(product))
    rating = product.get("rating")
    rating_line = ""
    try:
        rating_value = float(rating)
        if 0 < rating_value <= 5:
            rating_line = f"A avaliação informada no anúncio é de {rating_value:.1f} de 5 estrelas. "
    except (TypeError, ValueError):
        pass

    from product_code import code_line, fetch_product_code

    prepare(product)
    code_info = fetch_product_code(product, slot)
    if not code_info and os.getenv("GITHUB_WORKFLOW")!="Shopee YouTube automation validation":
        raise RuntimeError("Sem código do site. Publicação suspensa para evitar vídeo sem código.")
    trending_topic = str(product.get("trending_topic") or "").strip()
    from shorts import buying_tip
    narration = (
        "Achadinho da Shopee! "
        f"{build_product_keyword_intro(display_name, keyword)} "
        f"{benefit} "
        f"{buying_tip(display_name, keyword)} "
        f"{evidence(product)} "
        "Para ver o preço atualizado e comprar, use o primeiro link da descrição deste vídeo. "
        "Se gostou, deixe seu like e inscreva-se no canal para acompanhar mais achadinhos."
    )

    # YouTube Agent Skill: buscas reais (autocomplete) do produto e da categoria na Shopee.
    learnings = load_learnings("shopee")
    research = research_keyword(display_name, "shopee",
                                extra_seeds=[f"{display_name} shopee", f"{keyword} shopee"])
    hook = choose_variant("shopee", ["vale a pena?", "veja antes de comprar", "achadinho da Shopee"],
                          seed=int(item_id) + slot, learnings=learnings)
    title = build_product_search_title(display_name, keyword, hook)
    suggestions = relevant_suggestions(research, f"{display_name} {keyword}", "shopee", learnings)

    site_url = os.getenv("SHOPEE_SITE_URL", "").strip()
    if not site_url:
        feed_url = os.getenv("SHOPEE_FEED_URL", "").strip()
        if feed_url.endswith("/api/youtube-products"):
            site_url = feed_url.removesuffix("/api/youtube-products")

    # Link na 1ª linha (visível antes de "mais") e o nome do produto + "Shopee" na 2ª.
    description_parts = [
        f"🛒 COMPRE AQUI (link oficial Shopee): {affiliate_url}",
        f"{display_name} da Shopee — {keyword}: confira preço, frete e avaliações no link acima.",
        *([code_line(code_info)] if code_info else []),
        "",
        f"{benefit} {buying_tip(display_name, keyword)}",
        *( [f"Avaliação informada no anúncio: {rating_value:.1f}/5 estrelas."] if rating_line else [] ),
    ]
    if site_url.startswith("https://"):
        description_parts.extend(["", "Mais achadinhos da internet:", site_url])

    # SEO (YouTube + Google): perguntas que as pessoas buscam e variações reais do autocomplete.
    # Só respostas que o anúncio comprova (onde comprar / o que conferir); nada de preço ou promessa.
    related = [q for q in suggestions if q.casefold() != display_name.casefold()][:5]
    description_parts.extend([
        "",
        "PERGUNTAS FREQUENTES",
        f"Onde comprar {display_name}? No link oficial da Shopee no início desta descrição.",
        f"{display_name} vale a pena? Veja as fotos do anúncio no vídeo e confira avaliações, medidas e o que acompanha antes de decidir.",
        f"Qual o preço de {display_name}? O preço muda com frequência: confira o valor atualizado direto na Shopee pelo link.",
    ])
    if related:
        description_parts.extend(["", "Buscas relacionadas: " + " · ".join(related)])
    if not site_url:
        site_url = live_site_url()
    if site_url.startswith("https://") and "Mais achadinhos da internet:" not in description_parts:
        description_parts.extend(["", "Mais achadinhos da internet:", site_url])
    description_parts.extend([
        "",
        "Antes de comprar, confira as informações, avaliações do vendedor, frete e prazo de entrega no anúncio oficial.",
        "",
        "TRANSPARÊNCIA:",
        "Este vídeo contém link de afiliado. Podemos receber uma comissão por compras realizadas pelo link, sem custo adicional para você.",
    ])

    description_parts.extend([
        "",
        f"👉 Link para comprar {display_name}: {affiliate_url}",
        "Inscreva-se no canal e ative o sininho para ver novos achadinhos da Shopee todos os dias.",
        "",
        hashtags_line(["#AchadinhosShopee", hashtag(display_name), hashtag(keyword), "#Shopee"], limit=4),
    ])
    description = "\n".join(description_parts)

    tags = build_tags([
        display_name, f"{display_name} shopee", f"{keyword} shopee", keyword,
        *suggestions[:10], f"{display_name} vale a pena", "achadinhos shopee", "achadinhos da shopee",
        "shopee", "produtos shopee", "compras online",
        *sorted(words(name)), *sorted(words(keyword)),
    ], max_tags=20, channel="shopee")
    audit = seo_audit(title, description, tags, display_name, link=affiliate_url, channel="shopee",
                      suffix=f" | {keyword}")
    log_seo(audit, research)

    audio = day / f"{stem}.mp3"
    subtitles = day / f"{stem}.srt"
    video = day / f"{stem}.mp4"
    thumbnail = day / f"{stem}.jpg"
    asyncio.run(make_audio(narration, audio))
    probe = __import__("subprocess").run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        capture_output=True, text=True, check=True,
    )
    duration = float(probe.stdout.strip())
    build_srt(narration, duration, subtitles)
    from showcase import showcase
    demo_dir=day/f"{stem}-motion"
    demo_dir.mkdir(exist_ok=True)
    base,mode,source=showcase(original_name,visual_images,demo_dir,duration,False,"youtube",item_id,
                              "Abra o primeiro link da descrição",display_name)
    insert=(source,"footage") if source else None
    render_story_video([base], audio, subtitles, video, duration,insert=insert,code_info=code_info)
    make_product_thumbnail(image_path, display_name, thumbnail, product_visuals=visual_images, keyword=keyword)
    short_hashtags = hashtags_line(["#AchadinhosShopee", hashtag(display_name), hashtag(keyword), "#Shopee"], limit=4)
    short = build_short_package(
        day, stem, display_name, keyword, benefit, visual_images, title, affiliate_url, short_hashtags,
        slot=slot, date=args.date, code_info=code_info,item_id=item_id,demo_name=original_name,
    )
    # Facebook e Instagram são extras: um erro neles nunca impede o vídeo do YouTube.
    try:
        facebook = build_facebook_package(day, stem, display_name, keyword, benefit, visual_images, title,
                                          affiliate_url, product, args.date, slot, code_info=code_info)
    except Exception as error:  # noqa: BLE001
        print(f"::warning::FACEBOOK_PACKAGE_SKIPPED: {str(error)[:200]}", flush=True)
        facebook = None
    try:
        instagram = build_instagram_package(day, stem, display_name, keyword, evidence(product), visual_images, title,
                                            affiliate_url, args.date, slot, code_info=code_info,
                                            searches=related,item_id=item_id,demo_name=original_name)
    except Exception as error:  # noqa: BLE001
        print(f"::warning::INSTAGRAM_PACKAGE_SKIPPED: {str(error)[:200]}", flush=True)
        instagram = None

    metadata = {
        "channel": "shopee", "date": args.date, "slot": slot, "content_id": item_id,
        "content_type": "shopee_product", "title": title, "primary_keyword": keyword,
        "youtube_agent_research": research, "seo_audit": audit, "title_hook": hook,
        "spoken_keyword": keyword, "description": description,
        "tags": tags, "video": str(video), "thumbnail": str(thumbnail),
        "subtitles": str(subtitles), "product_id": item_id,
        "affiliate_url": affiliate_url, "source": feed["source"],
        "discovery_mode": feed.get("discovery_mode", "shopee_category_fallback"),
        "trending_topic": trending_topic or None,
        "trend_match_terms": product.get("trend_match_terms", []),
        "original_product_name": original_name,
        "display_product_name": display_name,
        "demo_mode":mode,
        "product_gallery_images_used": len(gallery_images),
        "product_visual_variants_used": len(visual_images),
        "product_visual_mode": "official_gallery" if len(gallery_images) > 1 else "single_photo_showcase",
        "video_format": "landscape_16_9", "video_width": 1920, "video_height": 1080,
        "short": short,
        "facebook": facebook,
        "instagram": instagram,
        "product_code": code_info,
    }
    video.with_suffix(".json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    if os.getenv("RESERVE_PRODUCT_FAMILY")=="true":
        reserve(args.date,[product["name"]])
    print(f"SHOPEE_VIDEO_READY: {video}")
    print(f"SHOPEE_SHORT_READY: {short['video']} | {short['title']}")
    print(f"SEO_TITLE: {title}")
    print(f"SEO_TAGS: {', '.join(tags)}")
    print(f"PRODUCT_GALLERY_PHOTOS_USED: {len(gallery_images)}")
    print(f"PRODUCT_VISUAL_VARIANTS_USED: {len(visual_images)}")
    print(f"PRODUCT_SOURCE: {feed['source']} | product_id={item_id} | slot={slot}")


if __name__ == "__main__":
    main()
