#!/usr/bin/env python3
"""Click-oriented thumbnails for the "Achadinhos Shopee" channel (1280x720).

Style (different from the Instagram-tips and VivaLeve channels):
  * Shopee orange sunburst background with halftone dots ("oferta" feel);
  * the official product photo is the hero: big white card on the right,
    tilted, with a drop shadow, plus a small second photo bubble;
  * yellow "ACHADINHO!" starburst sticker;
  * short product headline (2-5 words, cleaned from the seller title) in a
    condensed poster font (Anton), white with the last line in yellow;
  * category pill + "LINK NA DESCRIÇÃO" call to action.
No price or performance claims are drawn (prices change; claims must be true).
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

TW, TH = 1280, 720
HERE = Path(__file__).resolve().parent
ANTON = HERE / "fonts" / "Anton-Regular.ttf"
POPPINS = HERE / "fonts" / "Poppins-Bold.ttf"
FALLBACK = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

ORANGE = (238, 77, 45)
ORANGE_2 = (255, 128, 36)
YELLOW = (255, 214, 0)
WHITE = (255, 255, 255)
INK = (24, 12, 8)


def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path if path.exists() else FALLBACK), size=size)


NOISE = re.compile(
    r"(op[cç][oõ]es\s+e\s+detalhes.*$|envio\s+imediato|pronta\s+entrega|frete\s+gr[aá]tis|"
    r"promo[cç][aã]o|original|lan[cç]amento|novo\b|nova\b|\bkit's\b)", re.I)


def short_headline(name: str, max_words: int = 5, max_chars: int = 34) -> str:
    """'Amplificador De Imagem Da Tela Do Celular Lupa 3D 21,6CM*16,6CM' -> 'Amplificador de Tela do Celular'."""
    text = re.split(r"\s[-|–]\s|[|(\[]", str(name))[0]
    text = NOISE.sub(" ", text)
    text = re.sub(r"\b\d+[.,]?\d*\s*(cm|mm|m|ml|l|g|kg|v|w|mah|pol|pcs|un|unidades?)\b\S*", " ", text, flags=re.I)
    text = re.sub(r"\S*\d+[.,]?\d*\s*[x*]\s*\d+\S*", " ", text)
    text = re.sub(r"[^\w\sÀ-ÿ&+]", " ", text)
    words = [w for w in text.split() if not re.fullmatch(r"\d+x|x\d+|\d+", w, flags=re.I)]
    small = {"de", "da", "do", "das", "dos", "para", "com", "e", "em", "a", "o"}
    out: list[str] = []
    for word in words:
        if len(out) >= max_words or len(" ".join(out + [word])) > max_chars:
            break
        out.append(word.lower() if word.lower() in small else word)
    while out and out[-1].lower() in small:
        out.pop()
    return " ".join(out) or str(name)[:max_chars]


def _background() -> Image.Image:
    img = Image.new("RGB", (TW, TH), ORANGE)
    px = img.load()
    for y in range(TH):
        for x in range(TW):
            k = min(1.0, math.hypot(x - 900, y - 330) / 900)
            px[x, y] = tuple(int(ORANGE_2[i] + (ORANGE[i] - ORANGE_2[i]) * k) for i in range(3))
    rays = Image.new("L", (TW, TH), 0)
    d = ImageDraw.Draw(rays)
    cx, cy = 900, 340
    for i in range(18):
        a = i * math.pi * 2 / 18
        d.polygon([(cx, cy), (cx + 1500 * math.cos(a), cy + 1500 * math.sin(a)),
                   (cx + 1500 * math.cos(a + 0.09), cy + 1500 * math.sin(a + 0.09))], fill=36)
    img = Image.composite(Image.new("RGB", (TW, TH), (255, 190, 90)), img, rays)
    dots = Image.new("L", (TW, TH), 0)
    d = ImageDraw.Draw(dots)
    for y in range(0, TH, 22):
        for x in range(0, 520, 22):
            r = max(0.0, 5 - x / 110)
            if r > 0.4:
                d.ellipse((x - r, y - r, x + r, y + r), fill=60)
    return Image.composite(Image.new("RGB", (TW, TH), (150, 30, 10)), img, dots)


def _photo_card(path: Path, size: tuple[int, int], radius: int, border: int = 10) -> Image.Image:
    w, h = size
    card = Image.new("RGBA", (w + 60, h + 60), (0, 0, 0, 0))
    shadow = Image.new("RGBA", card.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((34, 40, w + 34, h + 40), radius=radius, fill=(60, 10, 0, 160))
    card = Image.alpha_composite(card, shadow.filter(ImageFilter.GaussianBlur(14)))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((26, 26, w + 26, h + 26), radius=radius, fill=WHITE)
    with Image.open(path) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
    inner = (w - border * 2, h - border * 2)
    photo = ImageOps.contain(photo, inner, Image.Resampling.LANCZOS)
    mask = Image.new("L", photo.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, photo.width, photo.height), radius=max(8, radius - border), fill=255)
    card.paste(photo, (26 + border + (inner[0] - photo.width) // 2, 26 + border + (inner[1] - photo.height) // 2), mask)
    return card


def _starburst(d, cx, cy, r_out, r_in, points, fill, outline):
    pts = []
    for i in range(points * 2):
        a = math.pi * i / points - math.pi / 2
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    d.polygon(pts, fill=fill, outline=outline)


def _wrap(d, text, fnt, width):
    lines, line = [], ""
    for word in text.split():
        cand = (line + " " + word).strip()
        if d.textbbox((0, 0), cand, font=fnt)[2] <= width:
            line = cand
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def make_shopee_thumbnail(product_images: list[Path], product_name: str, output: Path,
                          keyword: str = "") -> None:
    images = []
    for candidate in product_images:
        try:
            path = Path(candidate)
            if path.is_file():
                with Image.open(path) as check:
                    check.verify()
                if path not in images:
                    images.append(path)
        except (OSError, ValueError):
            continue
    if not images:
        raise RuntimeError("Não há imagem oficial válida para criar a thumbnail do produto.")

    img = _background()
    # hero product card (right), slightly tilted
    hero = _photo_card(images[0], (540, 540), 46).rotate(4, resample=Image.Resampling.BICUBIC, expand=True)
    img.paste(hero, (650, 40), hero)
    if len(images) > 1:
        small = _photo_card(images[1], (220, 220), 110, border=8)
        img.paste(small, (560, 430), small)
    d = ImageDraw.Draw(img)

    # sticker
    _starburst(d, 150, 115, 112, 88, 16, YELLOW, INK)
    sf = _font(POPPINS, 30)
    for i, word in enumerate(("ACHADINHO", "SHOPEE!")):
        w = d.textbbox((0, 0), word, font=sf)[2]
        d.text((150 - w / 2, 80 + i * 36), word, font=sf, fill=INK)

    # headline
    headline = short_headline(product_name).upper()
    size = 132
    while size > 56:
        hf = _font(ANTON, size)
        lines = _wrap(d, headline, hf, 560)
        if len(lines) <= 3 and 245 + len(lines) * size * 1.06 <= 590:
            break
        size -= 6
    hf = _font(ANTON, size)
    lines = _wrap(d, headline, hf, 560)[:3]
    y = 240 + max(0, (590 - 240 - int(len(lines) * size * 1.06)) // 2) - 10
    for i, line in enumerate(lines):
        color = YELLOW if i == len(lines) - 1 else WHITE
        d.text((48, y + 6), line, font=hf, fill=(90, 20, 0), stroke_width=7, stroke_fill=(90, 20, 0))
        d.text((44, y), line, font=hf, fill=color, stroke_width=7, stroke_fill=INK)
        y += int(size * 1.06)

    # category pill + CTA (bottom-left; bottom-right stays free for the duration)
    if keyword:
        kf = _font(POPPINS, 26)
        label = str(keyword).strip().upper()[:28]
        kw = d.textbbox((0, 0), label, font=kf)[2]
        d.rounded_rectangle((290, 92, 290 + kw + 40, 140), radius=24, fill=WHITE)
        d.text((310, 98), label, font=kf, fill=ORANGE)
    cf = _font(POPPINS, 34)
    cta = "LINK NA DESCRIÇÃO"
    cw = d.textbbox((0, 0), cta, font=cf)[2]
    d.rounded_rectangle((44, 612, 44 + cw + 110, 684), radius=36, fill=INK, outline=WHITE, width=4)
    d.text((72, 621), cta, font=cf, fill=YELLOW)
    ax = 72 + cw + 22
    d.polygon([(ax, 634), (ax + 34, 634), (ax + 17, 664)], fill=YELLOW)

    img.save(output, "JPEG", quality=92, optimize=True)
    if output.stat().st_size > 2_000_000:
        img.save(output, "JPEG", quality=80, optimize=True)
