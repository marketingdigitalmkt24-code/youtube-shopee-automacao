#!/usr/bin/env python3
"""Shorts verticais (1080x1920) do canal "Achadinhos Shopee".

Cada produto do horário gera o vídeo principal (16:9, link clicável na descrição) e um
Short do MESMO produto, publicado logo depois. No Short o YouTube não deixa clicar em
links da descrição, então o Short:
  * leva o link de afiliado na 1ª linha da descrição (dá para copiar);
  * aponta para o vídeo completo (link clicável) na descrição, no texto e na narração.
Mesmo estilo do canal: laranja Shopee, selo "ACHADINHO SHOPEE!", foto oficial, sem preço.
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw

SW, SH = 1080, 1920
MAIN_VIDEO_PLACEHOLDER = "{MAIN_VIDEO_URL}"
CHANNEL_ID = "UC3LvNIrhBVC-BLrbQFjNjfA"
CHANNEL_VIDEOS_URL = f"https://www.youtube.com/channel/{CHANNEL_ID}/videos"

# Agenda diária: 10 Shorts (todos os horários) + 5 vídeos horizontais.
# Horários com vídeo horizontal: 08:00, 11:00, 14:00, 17:00, 20:00 (+ slot 11 de testes).
# Nos outros (09:30, 12:30, 15:30, 18:30, 21:30) o Short é o vídeo do horário.
HORIZONTAL_SLOTS = frozenset({1, 3, 5, 7, 9, 11})


def slot_has_horizontal(slot: int) -> bool:
    import os

    override = os.getenv("SHOPEE_HORIZONTAL_SLOTS", "").strip()
    if override:
        allowed = {int(part) for part in re.findall(r"\d+", override)}
        return int(slot) in allowed or int(slot) == 11
    return int(slot) in HORIZONTAL_SLOTS
# Área segura: a interface do Shorts cobre ~ 330 px embaixo e ~ 150 px à direita.
SAFE_RIGHT = SW - 150


def _vertical_background() -> Image.Image:
    from thumbnails import _background

    base = _background()  # 1280x720
    scale = SH / base.height
    wide = base.resize((int(base.width * scale), SH), Image.Resampling.LANCZOS)
    left = max(0, int(wide.width * 0.62) - SW // 2)  # centro dos raios fica na tela
    left = min(left, wide.width - SW)
    return wide.crop((left, 0, left + SW, SH))


_BACKGROUND: Image.Image | None = None


def short_background() -> Image.Image:
    global _BACKGROUND
    if _BACKGROUND is None:
        _BACKGROUND = _vertical_background()
    return _BACKGROUND.copy()


def make_short_slides(product_name: str, keyword: str, photos: list[Path], output_dir: Path,
                      benefit: str, has_full_video: bool = True) -> list[Path]:
    """3 cenas: produto, motivo, CTA (link na descrição + vídeo completo)."""
    from thumbnails import ANTON, INK, ORANGE, POPPINS, WHITE, YELLOW, _font, _photo_card, _starburst, _wrap

    photos = [Path(p) for p in photos if Path(p).is_file()]
    if not photos:
        raise RuntimeError("Short sem foto oficial do produto.")
    category = str(keyword or "").strip()
    scenes = [
        ("ACHADINHO DA SHOPEE", product_name.upper(), ANTON, f"Categoria: {category}" if category else ""),
        ("POR QUE VALE OLHAR", benefit, POPPINS, "Fotos oficiais do anúncio"),
        ("QUER COMPRAR?", "LINK NA DESCRIÇÃO", ANTON,
         "e no vídeo completo do canal" if has_full_video else "é o primeiro link da descrição"),
    ]
    slides = []
    for index, (eyebrow, headline, family, subline) in enumerate(scenes):
        canvas = short_background()
        draw = ImageDraw.Draw(canvas)
        _starburst(draw, 175, 300, 120, 94, 16, YELLOW, INK)
        sticker = _font(POPPINS, 32)
        for line_index, word in enumerate(("ACHADINHO", "SHOPEE!")):
            width = draw.textbbox((0, 0), word, font=sticker)[2]
            draw.text((175 - width / 2, 260 + line_index * 40), word, font=sticker, fill=INK)
        eyebrow_font = _font(POPPINS, 34)
        eyebrow_width = draw.textbbox((0, 0), eyebrow, font=eyebrow_font)[2]
        draw.rounded_rectangle((330, 268, 330 + eyebrow_width + 56, 332), radius=32, fill=WHITE)
        draw.text((358, 275), eyebrow, font=eyebrow_font, fill=ORANGE)

        is_poster = family == ANTON
        size = 120 if is_poster else 64
        while size > 40:
            font = _font(family, size)
            lines = _wrap(draw, headline, font, SAFE_RIGHT - 70)
            if len(lines) <= 3 and len(lines) * size * 1.12 <= 300:
                break
            size -= 4
        font = _font(family, size)
        lines = _wrap(draw, headline, font, SAFE_RIGHT - 70)[:3]
        y = 410 + max(0, (300 - int(len(lines) * size * 1.12)) // 2)
        for line_index, line in enumerate(lines):
            color = YELLOW if (is_poster and line_index == len(lines) - 1) else WHITE
            draw.text((74, y + 5), line, font=font, fill=(90, 20, 0), stroke_width=6, stroke_fill=(90, 20, 0))
            draw.text((70, y), line, font=font, fill=color, stroke_width=6, stroke_fill=INK)
            y += int(size * 1.12)
        if subline:
            sub_font = _font(POPPINS, 34)
            sub_width = draw.textbbox((0, 0), subline, font=sub_font)[2]
            draw.rounded_rectangle((70, 742, 70 + sub_width + 56, 806), radius=32, fill=INK, outline=WHITE, width=4)
            draw.text((98, 749), subline, font=sub_font, fill=YELLOW)

        photo = photos[index % len(photos)] if index < 2 else photos[0]
        # Foto abaixo da faixa da legenda (~ 850-960 px) e acima da interface do Shorts.
        card = _photo_card(photo, (640, 560), 44, border=16)
        card = card.rotate(-2 if index % 2 else 2, resample=Image.Resampling.BICUBIC, expand=True)
        canvas.paste(card, ((SW - card.width) // 2 - 40, 985), card)
        slide = output_dir / f"short-slide-{index + 1}.jpg"
        canvas.save(slide, "JPEG", quality=93, optimize=True)
        slides.append(slide)
    return slides


def build_short_narration(intro: str, benefit: str, has_full_video: bool = True) -> str:
    where = ("na descrição e no vídeo completo do canal" if has_full_video
             else "na primeira linha da descrição")
    return (
        "Achadinho da Shopee! "
        f"{intro} "
        f"{benefit} "
        f"O link para comprar está {where}. "
        "Siga o canal para ver mais achadinhos."
    )


def build_short_title(main_title: str, display_name: str) -> str:
    """Título do Short: o do vídeo principal (já otimizado para busca) + #shorts."""
    tag = " #shorts"
    title = str(main_title or display_name).strip()
    if len(title) + len(tag) > 100:
        # corta pelo gancho/categoria antes de cortar o nome do produto
        title = re.split(r"\s+\|\s+", title)[0]
    if len(title) + len(tag) > 100:
        title = title[: 100 - len(tag)].rsplit(" ", 1)[0]
    return title + tag


def build_short_description(affiliate_url: str, display_name: str, keyword: str,
                            hashtags: str, has_full_video: bool = True) -> str:
    """Link de afiliado na 1ª linha; na 2ª, o vídeo completo (ou o canal, se o horário é só Short)."""
    tags = " ".join(dict.fromkeys([*hashtags.split(), "#shorts"]))
    second = (f"🎬 Vídeo completo com link clicável: {MAIN_VIDEO_PLACEHOLDER}" if has_full_video
              else f"🎬 Mais achadinhos com link clicável: {CHANNEL_VIDEOS_URL}")
    return "\n".join([
        f"🛒 Link para comprar (Shopee): {affiliate_url}",
        second,
        f"{display_name} da Shopee — {keyword}.",
        "",
        "No Shorts o YouTube não deixa clicar no link da descrição: copie o link acima"
        + (" ou abra o vídeo completo, onde o link é clicável." if has_full_video else "."),
        "Confira preço, frete e avaliações do vendedor no anúncio oficial antes de comprar.",
        "",
        "TRANSPARÊNCIA: este vídeo contém link de afiliado. Podemos receber uma comissão por "
        "compras realizadas pelo link, sem custo adicional para você.",
        "",
        tags,
    ])


def fill_main_video_url(description: str, main_video_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", str(main_video_id or "")):
        raise RuntimeError("ID do vídeo principal inválido para o link do Short.")
    return description.replace(MAIN_VIDEO_PLACEHOLDER, f"https://youtu.be/{main_video_id}")
