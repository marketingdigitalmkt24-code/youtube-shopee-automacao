#!/usr/bin/env python3
"""Artes do Instagram (post de imagem, capa/fim do carrossel e Stories) no estilo do canal.

Laranja Shopee com raios e pontos, selo "ACHADINHO SHOPEE!", a foto OFICIAL do anúncio em
destaque, nome curto do produto (Anton), o código do site e "link na bio".
Nunca desenha preço nem promessa (o preço muda). Fotos do carrossel: só as do próprio anúncio,
sem edição além de encaixar no quadrado com fundo branco.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from thumbnails import (ANTON, INK, ORANGE, POPPINS, WHITE, YELLOW, _background, _font, _photo_card,
                        _starburst, _wrap, short_headline)

FEED = (1080, 1350)     # post de imagem (4:5, ocupa mais a tela do feed)
SQUARE = (1080, 1080)   # carrossel (todos os itens no mesmo formato)
STORY = (1080, 1920)    # Stories


def _cover_background(size: tuple[int, int]) -> Image.Image:
    base = _background()
    scale = max(size[0] / base.width, size[1] / base.height)
    base = base.resize((round(base.width * scale), round(base.height * scale)), Image.Resampling.LANCZOS)
    left = max(0, int(base.width * 0.70 - size[0] / 2))  # raios do lado da foto
    left = min(left, base.width - size[0])
    top = (base.height - size[1]) // 2
    return base.crop((left, top, left + size[0], top + size[1]))


def _centered(d: ImageDraw.ImageDraw, y: int, text: str, fnt, width: int, fill, stroke=0, stroke_fill=None):
    w = d.textbbox((0, 0), text, font=fnt, stroke_width=stroke)[2]
    d.text(((width - w) / 2, y), text, font=fnt, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)


def make_instagram_card(photo: Path, product_name: str, output: Path, keyword: str = "",
                        code: int | str | None = None, size: tuple[int, int] = FEED) -> Path:
    width, height = size
    img = _cover_background(size).convert("RGBA")
    story = height >= 1700
    top = 230 if story else 40   # Stories: topo e rodapé ficam livres para a interface do Instagram
    d = ImageDraw.Draw(img)

    # selo + categoria
    _starburst(d, 150, top + 110, 108, 84, 16, YELLOW, INK)
    sf = _font(POPPINS, 29)
    for i, word in enumerate(("ACHADINHO", "SHOPEE!")):
        w = d.textbbox((0, 0), word, font=sf)[2]
        d.text((150 - w / 2, top + 76 + i * 35), word, font=sf, fill=INK)
    if keyword:
        kf = _font(POPPINS, 30)
        label = str(keyword).strip().upper()[:26]
        kw = d.textbbox((0, 0), label, font=kf)[2]
        d.rounded_rectangle((290, top + 86, 290 + kw + 44, top + 140), radius=27, fill=WHITE)
        d.text((312, top + 92), label, font=kf, fill=ORANGE)

    # medidas do bloco de baixo (nome + código + CTA) para a foto ocupar só o espaço que sobra
    headline = short_headline(product_name, max_words=5, max_chars=30).upper()
    hsize = 92 if not story else 104
    while hsize > 50:
        hf = _font(ANTON, hsize)
        if len(_wrap(d, headline, hf, width - 120)) <= 2:
            break
        hsize -= 6
    hf = _font(ANTON, hsize)
    lines = _wrap(d, headline, hf, width - 120)[:2]
    if square := (height < 1200):
        lines = lines[:1]
    cf = _font(ANTON, 110 if story else (80 if square else 92))
    tf = _font(POPPINS, 44 if story else (32 if square else 38))
    block = int(len(lines) * hsize * 1.08) + 14 + (cf.size + 58 if code else 0) + tf.size + 36
    bottom = 250 if story else 36
    photo_top = top + 190
    side = min(860 if story else 700, height - bottom - block - photo_top - 70)
    card = _photo_card(photo, (side, side), 48).rotate(3, resample=Image.Resampling.BICUBIC, expand=True)
    img.alpha_composite(card, ((width - card.width) // 2, photo_top))
    d = ImageDraw.Draw(img)
    y = height - bottom - block

    for i, line in enumerate(lines):
        _centered(d, y, line, hf, width, YELLOW if i else WHITE, stroke=6, stroke_fill=INK)
        y += int(hsize * 1.08)
    y += 14
    if code:
        label = f"CÓDIGO {code}"
        cw = d.textbbox((0, 0), label, font=cf)[2]
        box_h = cf.size + 40
        d.rounded_rectangle(((width - cw) / 2 - 40, y, (width + cw) / 2 + 40, y + box_h), radius=30,
                            fill=YELLOW, outline=INK, width=6)
        _centered(d, y + 10, label, cf, width, INK)
        y += box_h + 18
        cta = "DIGITE NO SITE · LINK NA BIO"
    else:
        cta = "LINK NA BIO"
    tw = d.textbbox((0, 0), cta, font=tf)[2]
    d.rounded_rectangle(((width - tw) / 2 - 34, y, (width + tw) / 2 + 34, y + tf.size + 36), radius=36,
                        fill=INK, outline=WHITE, width=4)
    _centered(d, y + 14, cta, tf, width, YELLOW)

    output.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(output, "JPEG", quality=92, optimize=True)
    return output


def make_carousel_photo(photo: Path, output: Path, size: tuple[int, int] = SQUARE) -> Path:
    """Foto oficial do anúncio encaixada (sem cortar) no quadrado com fundo branco."""
    with Image.open(photo) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    image = ImageOps.contain(image, (size[0] - 40, size[1] - 40), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", size, WHITE)
    canvas.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, "JPEG", quality=92, optimize=True)
    return output


def make_carousel_cover(photos: list[Path], keyword: str, count: int, output: Path,
                        size: tuple[int, int] = SQUARE) -> Path:
    """Capa do carrossel: "N ACHADINHOS DE <CATEGORIA>" + grade com as fotos oficiais + "ARRASTA".

    A capa é o que para o dedo no feed; cada foto é a oficial do produto do slide correspondente.
    """
    width, height = size
    img = _cover_background(size).convert("RGBA")
    d = ImageDraw.Draw(img)
    topic = "" if "shopee" in str(keyword).casefold() else f" DE {str(keyword).strip().upper()}"
    title = f"{count} ACHADINHOS{topic}"
    tsize = 96
    while tsize > 52:
        tf = _font(ANTON, tsize)
        lines = _wrap(d, title, tf, width - 100)
        if len(lines) <= 2:
            break
        tsize -= 6
    y = 40
    for i, line in enumerate(lines[:2]):
        _centered(d, y, line, tf, width, YELLOW if i else WHITE, stroke=6, stroke_fill=INK)
        y += int(tsize * 1.25)
    sub = _font(POPPINS, 36)
    _centered(d, y, "NA SHOPEE", sub, width, INK)
    y += 70
    usable = [Path(p) for p in photos if Path(p).is_file()][:4]
    if usable:
        bottom_reserved = 120
        cell = min((width - 120) // 2, (height - y - bottom_reserved - 40) // 2)
        cols = 2 if len(usable) > 1 else 1
        rows = (len(usable) + cols - 1) // cols
        grid_w = cols * cell + (cols - 1) * 10
        left = (width - grid_w) // 2 - 30
        for n, photo in enumerate(usable):
            card = _photo_card(photo, (cell - 20, cell - 20), 30, border=8)
            img.alpha_composite(card, (left + (n % cols) * (cell + 10), y + (n // cols) * (cell + 10) - 20))
        y += rows * (cell + 10)
    d = ImageDraw.Draw(img)
    cf = _font(POPPINS, 40)
    cta = "ARRASTA PARA O LADO"
    cw = d.textbbox((0, 0), cta, font=cf)[2]
    box = ((width - cw) / 2 - 50, height - 110, (width + cw) / 2 + 70, height - 30)
    d.rounded_rectangle(box, radius=40, fill=INK, outline=WHITE, width=4)
    d.text((box[0] + 34, box[1] + 14), cta, font=cf, fill=YELLOW)
    ax = box[2] - 52
    d.polygon([(ax, box[1] + 24), (ax + 28, box[1] + 40), (ax, box[1] + 56)], fill=YELLOW)
    output.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(output, "JPEG", quality=92, optimize=True)
    return output
