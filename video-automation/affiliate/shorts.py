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


def slot_has_horizontal(slot: int, date: str = "") -> bool:
    """Horário com vídeo horizontal. Com data: segue a agenda variável do dia (daily_plan)."""
    import os

    if int(slot)==11:
        return False
    override = os.getenv("SHOPEE_HORIZONTAL_SLOTS", "").strip()
    if override:
        allowed = {int(part) for part in re.findall(r"\d+", override)}
        return int(slot) in allowed or int(slot) == 11
    if int(slot) == 11:
        return True
    if date:
        from daily_plan import horizontal_slots
        return int(slot) in horizontal_slots(date)
    return int(slot) in HORIZONTAL_SLOTS
# Área segura: a interface do Shorts cobre ~ 330 px embaixo e ~ 150 px à direita.
SAFE_RIGHT = SW - 150


SHOT_SECONDS = 1.25  # um corte a cada ~1,25 s (Short de até 10 s = 6 a 8 cortes)
SHORT_MAX_SECONDS = 10.0  # Short curto: produto + onde comprar, sem perder o contexto
SHORT_CODE_MAX_SECONDS = 15.0  # com o código do produto falado dígito a dígito (voz normal)


def shot_count(duration: float) -> int:
    """Quantos cortes cabem na narração (mín. 6, máx. 16)."""
    import math

    return max(6, min(16, math.ceil(duration / SHOT_SECONDS)))


def _cover(photo: Image.Image, size: tuple[int, int]) -> Image.Image:
    from PIL import ImageOps

    return ImageOps.fit(photo, size, Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def _native_frame(photo_path: Path, framing: int) -> Image.Image:
    """Quadro 9:16 "nativo": a foto oficial ocupa a tela; o fundo é a mesma foto desfocada.

    framing alterna o enquadramento a cada corte: 0 = produto inteiro, 1 = mais perto (centro),
    2 = detalhe de cima, 3 = detalhe de baixo. Só a foto do anúncio é usada.
    """
    from PIL import ImageEnhance, ImageFilter, ImageOps

    with Image.open(photo_path) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
    background = _cover(photo, (SW // 4, SH // 4)).filter(ImageFilter.GaussianBlur(6))
    background = ImageEnhance.Brightness(background.resize((SW, SH), Image.Resampling.BICUBIC)).enhance(0.55)
    width, height = photo.size
    if framing == 0:
        crop = photo
    else:
        scale = 0.72 if framing == 1 else 0.62
        cw, ch = int(width * scale), int(height * scale)
        cx = (width - cw) // 2
        cy = {1: (height - ch) // 2, 2: int(height * 0.08), 3: height - ch - int(height * 0.08)}[framing]
        crop = photo.crop((cx, max(0, cy), cx + cw, max(0, cy) + ch))
    hero = ImageOps.contain(crop, (SW, 1240), Image.Resampling.LANCZOS)
    background.paste(hero, ((SW - hero.width) // 2, 330 + (1240 - hero.height) // 2))
    return background


# Gancho dos 2 primeiros segundos (o que mais decide a retenção no Shorts/Reels/Facebook):
# chave -> (fala, texto do 1º corte, título do Short). Sem promessa sobre o produto.
SHORT_HOOKS = {
    "olha esse achadinho": ("Olha esse achadinho da Shopee!", "OLHA ESSE ACHADINHO!", "Olha esse achadinho: {name} da Shopee"),
    "você conhecia": ("Você conhecia?", "VOCÊ CONHECIA ESSE?", "Você conhecia? {name} da Shopee"),
    "achei na shopee": ("Achei na Shopee!", "ACHEI NA SHOPEE!", "Achei na Shopee: {name}"),
    "para tudo": ("Para tudo!", "PARA TUDO!", "Para tudo! {name} da Shopee"),
}


def comment_keyword() -> str:
    """Palavra do "Comenta QUERO que eu te mando o link" (vazio = recurso desligado ou sem permissão)."""
    try:
        from comment_dm import config

        cfg = config()
        return cfg["keyword"] if cfg["enabled"] else ""
    except Exception:  # noqa: BLE001 - nunca derruba a geração
        return ""


def choose_short_hook(seed: int, learnings: dict | None = None) -> str:
    """A/B dos ganchos: rodízio até ter dados; depois o melhor em 3 de 4 (short_hook_scores do SEO)."""
    from youtube_agent_research import choose_variant, load_learnings

    learnings = learnings if learnings is not None else load_learnings("shopee")
    return choose_variant("shopee", list(SHORT_HOOKS), seed,
                          {"hook_scores": (learnings or {}).get("short_hook_scores") or {}})


def make_short_slides(product_name: str, keyword: str, photos: list[Path], output_dir: Path,
                      benefit: str, has_full_video: bool = True, shots: int = 8,
                      platform: str = "youtube", code_info: dict | None = None, hook: str = "") -> list[Path]:
    """Cortes rápidos em tela cheia: abre com o nome do produto e fecha com o CTA do link.

    Com código do produto (site achadinhosnainternet.online), os 2 últimos cortes mostram
    "CÓDIGO 1234"; no Instagram (link não clicável) o código é o próprio título final.
    """
    from thumbnails import ANTON, INK, ORANGE, POPPINS, WHITE, YELLOW, _font, _starburst, _wrap

    photos = [Path(p) for p in photos if Path(p).is_file()]
    if not photos:
        raise RuntimeError("Short sem foto oficial do produto.")
    shots = max(4, int(shots))
    category = str(keyword or "").strip()
    slides = []
    for index in range(shots):
        last = index >= shots - 2
        photo = photos[0] if index in (0, shots - 1) else photos[index % len(photos)]
        framing = 0 if index in (0, shots - 1) else (index % 4)
        canvas = _native_frame(photo, framing)
        draw = ImageDraw.Draw(canvas)

        # Selo do canal, pequeno, em todos os cortes (marca sem tapar o produto).
        _starburst(draw, 120, 210, 92, 72, 16, YELLOW, INK)
        sticker = _font(POPPINS, 24)
        for line_index, word in enumerate(("ACHADINHO", "SHOPEE!")):
            width = draw.textbbox((0, 0), word, font=sticker)[2]
            draw.text((120 - width / 2, 180 + line_index * 30), word, font=sticker, fill=INK)

        if index == 0 or last or (hook in SHORT_HOOKS and index == 1):
            if index == 0 and hook in SHORT_HOOKS:
                headline = SHORT_HOOKS[hook][1]  # gancho na tela; o nome entra no 2º corte
            elif index <= 1:
                headline = product_name.upper()
            elif platform in ("facebook", "instagram") and comment_keyword():
                headline = f"COMENTA {comment_keyword()}"
            elif platform == "instagram":
                headline = f"CÓDIGO {code_info['code']}" if code_info else "LINK NA BIO"
            else:
                headline = "LINK NA DESCRIÇÃO"
            size = 112
            while size > 56:
                font = _font(ANTON, size)
                lines = _wrap(draw, headline, font, SAFE_RIGHT - 230)
                if len(lines) <= 2:
                    break
                size -= 6
            font = _font(ANTON, size)
            lines = _wrap(draw, headline, font, SAFE_RIGHT - 230)[:2]
            y = 140
            for line_index, line in enumerate(lines):
                color = YELLOW if line_index == len(lines) - 1 else WHITE
                draw.text((244, y + 4), line, font=font, fill=(60, 15, 0), stroke_width=7, stroke_fill=(60, 15, 0))
                draw.text((240, y), line, font=font, fill=color, stroke_width=7, stroke_fill=INK)
                y += int(size * 1.08)
        elif category:
            pill_font = _font(POPPINS, 34)
            label = category.upper()[:28]
            width = draw.textbbox((0, 0), label, font=pill_font)[2]
            draw.rounded_rectangle((240, 182, 240 + width + 56, 246), radius=32, fill=WHITE)
            draw.text((268, 189), label, font=pill_font, fill=ORANGE)

        if last:
            if platform in ("facebook", "instagram") and comment_keyword():
                cta = "te mando o link no " + ("Messenger" if platform == "facebook" else "direct")
            elif platform == "facebook":  # no Facebook o link da descrição é clicável
                cta = "clique no link da descrição"
            elif platform == "instagram":
                cta = f"digite no site {code_info['site_label']}" if code_info else "achadinhos com link na bio"
            else:
                cta = "é o primeiro link da descrição" if not has_full_video or index == shots - 1 else "e no vídeo completo do canal"
            cta_font = _font(POPPINS, 38)
            width = draw.textbbox((0, 0), cta, font=cta_font)[2]
            left = (SW - width - 110) // 2
            draw.rounded_rectangle((left, 1600 - 330, left + width + 110, 1600 - 250), radius=40, fill=ORANGE, outline=WHITE, width=4)
            draw.text((left + 32, 1600 - 322), cta, font=cta_font, fill=WHITE)
            arrow = left + width + 52
            draw.polygon([(arrow, 1600 - 307), (arrow + 36, 1600 - 307), (arrow + 18, 1600 - 275)], fill=YELLOW)
            if code_info and platform != "instagram":
                # Código do produto acima do CTA: quem não consegue clicar busca no site.
                code_font = _font(ANTON, 72)
                label = f"CÓDIGO {code_info['code']}"
                width = draw.textbbox((0, 0), label, font=code_font)[2]
                left = (SW - width - 80) // 2
                draw.rounded_rectangle((left, 1600 - 470, left + width + 80, 1600 - 360), radius=28,
                                       fill=YELLOW, outline=INK, width=5)
                draw.text((left + 40, 1600 - 462), label, font=code_font, fill=INK)
                site_font = _font(POPPINS, 30)
                site = f"busque no site {code_info['site_label']}"
                width = draw.textbbox((0, 0), site, font=site_font)[2]
                draw.text(((SW - width) // 2, 1600 - 235), site, font=site_font, fill=WHITE,
                          stroke_width=4, stroke_fill=INK)

        prefix = platform if platform in ("facebook", "instagram") else "short"
        slide = output_dir / f"{prefix}-slide-{index + 1:02d}.jpg"
        canvas.save(slide, "JPEG", quality=92, optimize=True)
        slides.append(slide)
    return slides


def short_product_name(display_name: str, max_words: int = 0) -> str:
    words = str(display_name or "").split()
    return " ".join(words[:max_words]) if max_words and len(words) > max_words else " ".join(words)


def build_short_narration(display_name: str, keyword: str, benefit: str = "", has_full_video: bool = True,
                          max_words: int = 0, platform: str = "youtube", code: int | str | None = None,
                          hook: str = "") -> str:
    """Roteiro de até ~10 s: o quê (produto + categoria) e onde comprar (canal + link).

    A categoria (palavra-chave principal) é sempre falada; o benefício longo fica só na tela
    e no vídeo horizontal, para caber em 10 s sem perder o contexto.
    """
    name = short_product_name(display_name, max_words)
    keyword = str(keyword or "").strip()
    if hook in SHORT_HOOKS:  # gancho primeiro (retenção), depois o produto e a categoria (busca)
        opener = f"{SHORT_HOOKS[hook][0]} {name}, em {keyword}!" if keyword else f"{SHORT_HOOKS[hook][0]} {name}!"
    else:
        opener = (f"{keyword[:1].upper()}{keyword[1:]}: {name}!" if "shopee" in keyword.casefold()
                  else f"Achadinho da Shopee em {keyword}: {name}!")
    keyword_dm = comment_keyword() if platform in ("facebook", "instagram") else ""
    if keyword_dm:  # pessoa comenta -> recebe o link no privado (comment_dm.py)
        where = "no Messenger" if platform == "facebook" else "no direct"
        cta = f"Comenta {keyword_dm.lower()} que eu te mando o link {where}!"
    elif platform == "facebook":
        cta = "Clica no link da descrição pra comprar!"
    elif platform == "instagram":
        from product_code import spoken_code

        cta = (f"Visita o site pelo link na bio e digita o código: {spoken_code(code)}!" if code
               else "O link pra comprar tá na bio!")
    elif code:  # Short do YouTube com código: canal + código falado, como no Instagram
        from product_code import spoken_code

        cta = f"Visita o link do site que está no canal e busca o código do produto: {spoken_code(code)}!"
    elif has_full_video:
        cta = "Pra comprar, entra no canal e clica no link do vídeo completo!"
    else:
        cta = "O link pra comprar está na descrição. Entra no canal pra ver mais!"
    return f"{opener} {cta}"


def build_short_title(main_title: str, display_name: str, hook: str = "") -> str:
    """Título do Short: com gancho, "gancho + produto da Shopee" (o gancho é medido pelo título);
    sem gancho, o do vídeo principal (já otimizado para busca). Sempre + #shorts."""
    tag = " #shorts"
    title = str(main_title or display_name).strip()
    if hook in SHORT_HOOKS:
        title = SHORT_HOOKS[hook][2].format(name=str(display_name).strip())
    if len(title) + len(tag) > 100:
        # corta pelo gancho/categoria antes de cortar o nome do produto
        title = re.split(r"\s+\|\s+", title)[0]
    if len(title) + len(tag) > 100:
        title = title[: 100 - len(tag)].rsplit(" ", 1)[0]
    return title + tag


def buying_tip(name: str, category: str) -> str:
    product = f"{name} {category}".casefold()
    checks = [
        (r"carregador|power bank|cabo usb", "Compare a potência e o tipo de conector com as especificações do seu aparelho."),
        (r"organizador|prateleira|armário", "Meça o espaço disponível e compare altura, largura e profundidade com as medidas do anúncio."),
        (r"lençol|edredom|cama|colchão", "Compare as medidas do colchão com as da opção escolhida e confira quais peças vêm no kit."),
        (r"tênis|sandália|calçado", "Compare o comprimento do pé em centímetros com a tabela do vendedor."),
        (r"vestido|camiseta|calça|blusa", "Confira a tabela de medidas e veja nas avaliações como a peça veste."),
        (r"cozinha|forma|panela", "Confira as dimensões, o material e as instruções de uso do fabricante."),
    ]
    return next((tip for pattern, tip in checks if re.search(pattern, product)),
                "Compare as opções disponíveis e confira as fotos nas avaliações antes de escolher.")


def build_short_description(affiliate_url: str, display_name: str, keyword: str,
                            hashtags: str, has_full_video: bool = True, code_line: str = "") -> str:
    """Link de afiliado na 1ª linha; na 2ª, o vídeo completo (ou o canal, se o horário é só Short)."""
    tags = " ".join(dict.fromkeys([*hashtags.split(), "#shorts"]))
    second = (f"🎬 Vídeo completo com link clicável: {MAIN_VIDEO_PLACEHOLDER}" if has_full_video
              else f"🎬 Mais achadinhos com link clicável: {CHANNEL_VIDEOS_URL}")
    return "\n".join([
        f"🛒 Link para comprar (Shopee): {affiliate_url}",
        second,
        *([code_line] if code_line else []),
        f"{display_name} da Shopee — {keyword}. Confira as opções e o frete para o seu CEP.",
        buying_tip(display_name, keyword),
        "💬 Preço ou avaliações? Conte nos comentários o que pesa mais na sua escolha.",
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


FACEBOOK_SLOTS = frozenset({1, 3, 5, 7, 9, 11})  # 5 posts/dia: ritmo seguro para a página


def slot_posts_facebook(slot: int, date: str = "") -> bool:
    """Facebook posta nos horários com vídeo horizontal do dia (3 a 5 posts, varia por dia)."""
    import os

    override = os.getenv("FACEBOOK_SLOTS", "").strip()
    if override:
        return int(slot) in {int(part) for part in re.findall(r"\d+", override)} or int(slot) == 11
    if date:
        return slot_has_horizontal(slot, date)
    return int(slot) in FACEBOOK_SLOTS


def build_facebook_description(tracking_url: str, display_name: str, keyword: str, benefit: str,
                               hashtags: str, code_line: str = "") -> str:
    """Post do Facebook: link de rastreio clicável no topo e no fim, sem preço nem promessa."""
    tags = " ".join(dict.fromkeys(hashtags.split()))
    return "\n".join([
        f"✨ Achadinho da Shopee: {display_name}",
        f"🛒 Confira preço e frete na Shopee: {tracking_url}",
        *([code_line] if code_line else []),
        (f"💬 Comenta {comment_keyword()} que eu te mando o link no Messenger!" if comment_keyword()
         else "💬 Que detalhe você gostaria de ver de perto? Conte nos comentários!"),
        "",
        f"{benefit}".strip(),
        buying_tip(display_name, keyword),
        "",
        f"👉 Veja {display_name} na Shopee: {tracking_url}",
        "",
        "Este post contém link de afiliado: podemos receber comissão por compras feitas pelo link, "
        "sem custo extra para você.",
        "",
        tags,
    ])


def slot_posts_instagram(slot: int, date: str = "") -> bool:
    """Instagram: mesmos horários do Facebook (3 a 5 por dia); INSTAGRAM_SLOTS fixa outros."""
    import os

    override = os.getenv("INSTAGRAM_SLOTS", "").strip()
    if override:
        return int(slot) in {int(part) for part in re.findall(r"\d+", override)} or int(slot) == 11
    return slot_posts_facebook(slot, date)


PROFILE_PLACEHOLDER = "{PERFIL_INSTAGRAM}"


def build_instagram_caption(display_name: str, keyword: str, benefit: str, hashtags: str,
                            code_info: dict | None = None, searches: list[str] | None = None) -> str:
    """Legenda do Reels com SEO do Instagram (a busca do Instagram lê a legenda).

    1ª linha = o que a pessoa busca (produto + "da Shopee" + categoria); depois o caminho para
    comprar: perfil -> link da bio (link na legenda não é clicável) e o código do site.
    Palavras-chave em frases naturais, buscas relacionadas e até 5 hashtags relevantes.
    O @perfil entra no lugar de PROFILE_PLACEHOLDER na hora de publicar.
    """
    name = str(display_name or "").strip()
    keyword = str(keyword or "").strip()
    category = "" if "shopee" in keyword.casefold() else f" de {keyword}"
    lines = [
        f"{name} da Shopee: achadinho{category} 🛒",
        *([f"💬 Comenta {comment_keyword()} que eu te mando o link no direct!"] if comment_keyword() else []),
        f"👉 Para comprar: toque em {PROFILE_PLACEHOLDER} e clique no link da biografia.",
    ]
    if code_info:
        lines.append(f"🔎 No site, digite o código {code_info['code']} ({code_info['site_label']}).")
    lines += [
        *([] if comment_keyword() else ["💬 Preço ou avaliações? Conte nos comentários o que pesa mais na sua escolha."]),
        "",
        f"{benefit}".strip(),
        buying_tip(name, keyword),
        f"Confira o preço de {name} com frete para o seu CEP.",
    ]
    extra = [q for q in (searches or []) if q and q.casefold() != name.casefold()][:4]
    seo_terms = list(dict.fromkeys([f"{name} shopee", *([f"{keyword} shopee"] if category else []),
                                    *extra, "achadinhos da shopee"]))
    lines += ["", "Buscas: " + " · ".join(seo_terms)]
    lines += ["", "Salve para comparar depois e siga o perfil para ver mais achadinhos da internet.",
              "Contém link de afiliado: podemos receber comissão por compras feitas pelo link, sem custo extra."]
    tags = list(dict.fromkeys([*hashtags.split(), "#achadinhos", "#achadinhosshopee"]))[:5]
    lines += ["", " ".join(tags)]
    return "\n".join(lines)[:2200]


def fill_main_video_url(description: str, main_video_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", str(main_video_id or "")):
        raise RuntimeError("ID do vídeo principal inválido para o link do Short.")
    return description.replace(MAIN_VIDEO_PLACEHOLDER, f"https://youtu.be/{main_video_id}")
