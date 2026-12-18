#!/usr/bin/env python3
"""Posts extras do Instagram ao longo do dia: imagem, carrossel, Reels e Stories intercalados.

- Soma ~30 itens/dia com os Reels + Stories dos horários do YouTube (upload_instagram.py).
  INSTAGRAM_EXTRA_PER_DAY (padrão 22; 0 desliga) itens entre 07:15 e 23:15 de Brasília, no rodízio
  PATTERN (story, carrossel, story, imagem, story, reels).
- Cada item é um produto diferente da API oficial da Shopee (não repete no mês), com o código do
  site (product_code.py) na arte, na fala (Reels) e na legenda; o link de compra fica na bio.
- Só fotos oficiais do anúncio (regra 2). Nunca preço nem promessa na arte.
- Imagens: a API do Instagram só aceita imagem por URL pública. A arte vai como foto NÃO publicada
  da página do Facebook (CDN da Meta), é usada pelo Instagram e apagada logo depois.
- Idempotência: marcador instagram-extra-AAAA-MM-DD-NN-<formato>-item-ID.json no arquivo do mês
  ("item", não "product", para não tirar produtos do rodízio do YouTube).
- `due` (heartbeat): diz qual item está na hora; itens perdidos há mais de 75 min são pulados
  (nada de rajada de posts atrasados).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")
PATTERN = ("story", "carousel", "story", "image", "story", "reels")
START_MINUTE, END_MINUTE = 7 * 60 + 15, 23 * 60 + 15
LATE_LIMIT_MINUTES = 75
OUT = Path("video-automation/output/affiliate/shopee")
CHANNEL = "shopee"


def per_day() -> int:
    try:
        return max(0, min(60, int(os.getenv("INSTAGRAM_EXTRA_PER_DAY", "22") or 22)))
    except ValueError:
        return 22


def schedule(count: int | None = None) -> list[tuple[int, str, int]]:
    """[(índice 1.., formato, minuto do dia)] distribuídos entre 07:15 e 23:15."""
    count = per_day() if count is None else count
    if count <= 0:
        return []
    step = (END_MINUTE - START_MINUTE) / max(1, count - 1)
    return [(i + 1, PATTERN[i % len(PATTERN)], round(START_MINUTE + i * step)) for i in range(count)]


def marker_prefix(date: str, index: int, test: bool = False) -> str:
    return f"{'test-' if test else ''}instagram-extra-{date}-{index:02d}-"


def marker_name(date: str, index: int, kind: str, item_id: str, test: bool = False) -> str:
    return f"{marker_prefix(date, index, test)}{kind}-item-{item_id}.json"


def done_indexes(names: set[str], date: str) -> set[int]:
    found = set()
    for name in names:
        match = re.match(rf"instagram-extra-{re.escape(date)}-(\d\d)-", name)
        if match:
            found.add(int(match.group(1)))
    return found


def due_item(now: datetime, done: set[int], count: int | None = None) -> tuple[int, str] | None:
    """O item mais recente já na hora e ainda não publicado (até LATE_LIMIT_MINUTES de atraso)."""
    minute = now.hour * 60 + now.minute
    candidates = [(index, kind) for index, kind, at in schedule(count)
                  if at <= minute <= at + LATE_LIMIT_MINUTES and index not in done]
    return candidates[-1] if candidates else None


def ledger_names(date: str, include_items: bool = False) -> set[str]:
    from video_common import find_monthly_release, list_release_assets

    repository, session, release = find_monthly_release(CHANNEL, date, create=False)
    if release is None:
        return set()
    assets = list_release_assets(session, repository, release)
    names = {str(item.get("name") or "") for item in assets}
    if include_items:
        from video_common import carousel_ids
        names.update(f"slide-item-{item}.json" for item in carousel_ids(session, assets))
    return names


# ---------------------------------------------------------------- produto
def pick_product(date: str, index: int, names: set[str]) -> dict:
    return pick_products(date, index, names, 1)[0]


def pick_products(date: str, index: int, names: set[str], count: int) -> list[dict]:
    """Produtos novos (não repetem no mês) da mesma categoria; o carrossel usa vários."""
    from fetch_shopee_products import KEYWORDS, fetch_products, rank_products

    app_id, secret = os.getenv("SHOPEE_APP_ID", ""), os.getenv("SHOPEE_APP_SECRET", "")
    if not app_id or not secret:
        raise RuntimeError("Configure SHOPEE_APP_ID e SHOPEE_APP_SECRET.")
    from video_common import used_content_ids
    used = used_content_ids("shopee",date,"product")
    for name in names:
        match = re.search(r"-(?:product|item)-([A-Za-z0-9_-]+)\.json$", name)
        if match:
            used.add(match.group(1))
    from variety import recent,key,themed
    seen=recent(date)
    if count==1:
        from fetch_shopee_products import trends_first
        hits,_,_=trends_first(app_id,secret,date)
        for product in hits:
            item=str(product.get("item_id") or "")
            if (item.isdigit() and item not in used and key(product["name"]) not in seen and str(product.get("affiliate_url","")).startswith("https://")
                    and str(product.get("image_url","")).startswith("https://")):
                return [product]
    day_number = datetime.strptime(date, "%Y-%m-%d").timetuple().tm_yday
    pool=[]
    for attempt in range(6):
        keyword = KEYWORDS[(day_number * 7 + index + attempt * 7) % len(KEYWORDS)]
        try:
            products = rank_products(fetch_products(keyword, app_id, secret))
        except RuntimeError as error:
            print(f"INSTAGRAM_EXTRA_FEED_RETRY: {keyword}: {str(error)[:120]}", flush=True)
            continue
        if count>1:
            pool.extend(products)
            batch=themed(pool,seen,used,count)
            if batch:
                return batch
            continue
        chosen = []
        for product in products:
            if key(product["name"]) in seen:
                continue
            item_id = str(product.get("item_id") or "").strip()
            if (item_id.isdigit() and item_id not in used
                    and str(product.get("affiliate_url", "")).startswith("https://")
                    and str(product.get("image_url", "")).startswith("https://")):
                product.setdefault("keyword", keyword)
                chosen.append(product)
                used.add(item_id)
                if len(chosen) == count:
                    return chosen
        if chosen and count > 1 and len(chosen) >= 3:
            return chosen
    raise RuntimeError("A API da Shopee não trouxe produto novo para o post extra.")


def prepare(product: dict, date: str, index: int, kind: str, gallery: bool = True) -> dict:
    """Baixa as fotos oficiais e monta nome, categoria, código e legenda."""
    import requests
    from PIL import Image

    from generate_shopee_video import (build_display_product_name, clean_product_name,
                                       fetch_product_gallery_images, hashtag, infer_product_category)
    from product_code import fetch_product_code
    from shorts import build_instagram_caption
    from youtube_agent_research import hashtags_line

    if kind=="reels":
        from international_demos import prepare as prepare_demo
        prepare_demo(product)
    item_id = str(product["item_id"])
    folder = OUT / date / f"instagram-extra-{index:02d}-{kind}-{item_id}"
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "source.jpg"
    response = requests.get(str(product["image_url"]), timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    source.write_bytes(response.content)
    with Image.open(source) as check:
        check.verify()
    photos = [source] if not gallery else fetch_product_gallery_images(str(product.get("product_url") or ""), item_id, folder, source,
                                          max_images=6, primary_image_url=str(product["image_url"]))
    name = clean_product_name(str(product["name"]), str(product.get("shop_name") or ""))
    from variety import identify
    category=identify(product["name"])[0]
    keyword = category or infer_product_category(name, str(product.get("keyword") or "ofertas e produtos online"))
    display_name = build_display_product_name(name)
    code_info = fetch_product_code(product, (index - 1) % 10 + 1)
    if kind=="reels" and not code_info:
        raise RuntimeError("Reel sem código do site. Aguarde nova tentativa.")
    benefit = "Veja as fotos do anúncio e confira medidas, materiais e o que acompanha antes de escolher."
    hashtags = hashtags_line(["#AchadinhosShopee", hashtag(display_name), hashtag(keyword), "#Shopee"], limit=4)
    caption = build_instagram_caption(display_name, keyword, benefit, hashtags, code_info)
    return {"item_id": item_id, "demo_name":product.get("name"), "folder": folder, "photos": photos, "display_name": display_name,
            "keyword": keyword, "code_info": code_info, "benefit": benefit, "hashtags": hashtags,
            "caption": caption, "affiliate_url": str(product["affiliate_url"])}


def build_media(info: dict, kind: str, date: str, index: int) -> list[Path]:
    """Arquivos do post: imagens (JPEG) ou o vídeo do Reels."""
    from instagram_cards import FEED, SQUARE, STORY, make_instagram_card

    folder, photos = info["folder"], info["photos"]
    code = (info["code_info"] or {}).get("code")
    if kind == "image":
        return [make_instagram_card(photos[0], info["display_name"], folder / "post.jpg", info["keyword"], code, FEED)]
    if kind == "story":
        return [make_instagram_card(photos[0], info["display_name"], folder / "story.jpg", info["keyword"], code,
                                    STORY)]
    if kind == "carousel":  # capa "N achadinhos" + um produto por slide, cada um com a foto oficial e o código
        from instagram_cards import make_carousel_cover

        cover = make_carousel_cover([item["photos"][0] for item in info["items"]], info["keyword"],
                                    len(info["items"]), folder / "carousel-00.jpg")
        return [cover] + [make_instagram_card(item["photos"][0], item["display_name"], folder / f"carousel-{i:02d}.jpg",
                                    item["keyword"], (item["code_info"] or {}).get("code"), SQUARE)
                for i, item in enumerate(info["items"], start=1)]
    if kind == "reels":
        from generate_shopee_video import build_short_package

        package = build_short_package(folder, f"extra-{index:02d}", info["display_name"], info["keyword"],
                                      info["benefit"], photos, "", info["affiliate_url"], info["hashtags"],
                                      slot=11, platform="instagram", date=date, code_info=info["code_info"],item_id=info["item_id"],demo_name=info.get("demo_name"))
        return [Path(package["video"])]
    raise ValueError(kind)


CAROUSEL_SIZE = 5


def carousel_caption(items: list[dict]) -> str:
    """Legenda do carrossel "N achadinhos": cada produto com o seu código do site."""
    from shorts import PROFILE_PLACEHOLDER, comment_keyword

    keyword = str(items[0]["keyword"] or "").strip()
    topic = "" if "shopee" in keyword.casefold() else f" de {keyword}"
    lines = [f"{len(items)} achadinhos{topic} da Shopee 🛒 (arraste para o lado)",
             f"👉 Para comprar: toque em {PROFILE_PLACEHOLDER}, clique no link da biografia e digite o código no site.",
             (f"💬 Comenta {comment_keyword()} que eu te mando os links no direct!" if comment_keyword()
              else f"💬 Qual dos {len(items)} você escolheria? Conta o número nos comentários!"),
             ""]
    for number, item in enumerate(items, start=1):
        code = (item["code_info"] or {}).get("code")
        lines.append(f"{number}. {item['display_name']}" + (f" — código {code}" if code else ""))
    names = [f"{item['display_name']} shopee" for item in items[:3]]
    lines += ["", "Confira preço, frete, medidas e avaliações no anúncio antes de comprar.",
              "", "Buscas: " + " · ".join(dict.fromkeys([*names, *([f"{keyword} shopee"] if topic else []),
                                                         "achadinhos da shopee"])),
              "", "Salve para ver depois e siga para mais achadinhos todos os dias.",
              "Contém link de afiliado: podemos receber comissão por compras feitas pelo link, sem custo extra.",
              "", " ".join(dict.fromkeys([*items[0]["hashtags"].split(), "#achadinhos", "#achadinhosshopee"][:5]))]
    return "\n".join(lines)[:2200]


# ---------------------------------------------------------------- publicação
def host_images(paths: list[Path]) -> tuple[list[str], list[str]]:
    """Sobe as artes como fotos NÃO publicadas da página e devolve as URLs da CDN da Meta."""
    import requests

    from upload_facebook import GRAPH, page_token

    page_id = os.getenv("FACEBOOK_PAGE_ID", "").strip()
    token = page_token(page_id, os.getenv("FACEBOOK_PAGE_TOKEN", "").strip())
    if not page_id or not token:
        raise RuntimeError("FACEBOOK_PAGE_ID/FACEBOOK_PAGE_TOKEN são necessários para hospedar as imagens.")
    urls, ids = [], []
    for path in paths:
        with path.open("rb") as handle:
            response = requests.post(f"{GRAPH}/{page_id}/photos", data={"published": "false", "access_token": token},
                                     files={"source": (path.name, handle, "image/jpeg")}, timeout=120)
        photo_id = str((response.json() if response.content else {}).get("id") or "")
        if response.status_code >= 400 or not photo_id:
            raise RuntimeError(f"Facebook não hospedou a imagem: {response.text[:200]}")
        ids.append(photo_id)
        images = requests.get(f"{GRAPH}/{photo_id}", params={"fields": "images", "access_token": token},
                              timeout=30).json().get("images") or []
        best = max(images, key=lambda item: int(item.get("width") or 0), default={})
        if not str(best.get("source") or "").startswith("https://"):
            raise RuntimeError("Facebook não devolveu a URL da imagem hospedada.")
        urls.append(str(best["source"]))
    return urls, ids


def delete_hosted(ids: list[str]) -> None:
    import requests

    from upload_facebook import GRAPH, page_token

    token = page_token(os.getenv("FACEBOOK_PAGE_ID", "").strip(), os.getenv("FACEBOOK_PAGE_TOKEN", "").strip())
    for photo_id in ids:
        try:
            requests.delete(f"{GRAPH}/{photo_id}", params={"access_token": token}, timeout=30)
        except Exception:  # noqa: BLE001 - limpeza nunca derruba o post
            pass


def wait_container(host: str, container: str, token: str) -> None:
    import requests

    for _ in range(60):
        status = requests.get(f"{host}/{container}", params={"fields": "status_code,status", "access_token": token},
                              timeout=30).json()
        if status.get("status_code") in (None, "FINISHED"):
            return
        if status.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram não processou a mídia: {status.get('status')}")
        time.sleep(4)
    raise RuntimeError("Instagram demorou demais para processar a mídia.")


def publish_images(token: str, account_id: str, kind: str, urls: list[str], caption: str) -> str:
    import requests

    from upload_instagram import VERSION, api_error, graph_host

    host = f"{graph_host(token)}/{VERSION}"

    def create(fields: dict) -> str:
        response = requests.post(f"{host}/{account_id}/media", data={**fields, "access_token": token}, timeout=60)
        if response.status_code >= 400 or not response.json().get("id"):
            raise RuntimeError(f"Instagram recusou o {kind}: {api_error(response)}")
        return str(response.json()["id"])

    if kind == "carousel":
        children = [create({"image_url": url, "is_carousel_item": "true"}) for url in urls[:10]]
        for child in children:
            wait_container(host, child, token)
        container = create({"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption})
    elif kind == "story":
        container = create({"media_type": "STORIES", "image_url": urls[0]})
    else:
        container = create({"image_url": urls[0], "caption": caption})
    wait_container(host, container, token)
    response = requests.post(f"{host}/{account_id}/media_publish",
                             data={"creation_id": container, "access_token": token}, timeout=60)
    if response.status_code >= 400 or not response.json().get("id"):
        raise RuntimeError(f"Instagram não publicou o {kind}: {api_error(response)}")
    return str(response.json()["id"])


def run(date: str, index: int, kind: str, dry_run: bool, test: bool) -> int:
    from upload_instagram import (credentials, fill_profile, permalink, publish_media, publishing_quota,
                                  resolve_account, trial_reels_enabled)

    names = ledger_names(date, include_items=True)
    if not test and index in done_indexes(names, date):
        print(f"INSTAGRAM_EXTRA_SKIP_DUPLICATE: {date} item {index:02d} já publicado.", flush=True)
        return 0
    if kind == "carousel":
        items = [prepare(product, date, index, kind, gallery=False)
                 for product in pick_products(date, index, names, CAROUSEL_SIZE)]
        categories={item["keyword"] for item in items}
        if len(categories)!=1 or len(items)<3:
            raise RuntimeError("Carrossel incoerente")
        import hashlib
        if len({hashlib.sha256(Path(i["photos"][0]).read_bytes()).digest() for i in items})!=len(items):
            raise RuntimeError("Imagem repetida no carrossel")
        print("CAROUSEL_VERIFIED:",items[0]["keyword"],[i["display_name"] for i in items])
        info = {**items[0], "items": items, "caption": carousel_caption(items)}
    else:
        info = prepare(pick_product(date, index, names), date, index, kind)
    media = build_media(info, kind, date, index)
    print(f"INSTAGRAM_EXTRA_READY: {date} #{index:02d} {kind} | {info['display_name']} | "
          f"código={(info['code_info'] or {}).get('code') or 'sem'} | arquivos={len(media)}", flush=True)
    token, account = credentials()
    if not token:
        print("INSTAGRAM_EXTRA_SKIPPED: configure INSTAGRAM_ACCESS_TOKEN ou FACEBOOK_PAGE_TOKEN.", flush=True)
        return 0
    account_id, username = resolve_account(token, account)
    from upload_instagram import caption_experiment
    caption = caption_experiment(fill_profile(info["caption"], username), date, index)
    if dry_run:
        print(f"INSTAGRAM_PUBLISH_PERMISSION: {publishing_quota(token, account_id)}", flush=True)
        for line in caption.splitlines()[:3]:
            print(f"INSTAGRAM_EXTRA_CAPTION| {line}", flush=True)
        print("INSTAGRAM_EXTRA_DRY_RUN_OK: arte/vídeo e conta validados; nada publicado.", flush=True)
        return 0
    if not test and kind != "story":
        from upload_instagram import recent_match
        if recent_match(token, account_id, caption):
            from video_common import upload_release_marker
            upload_release_marker(CHANNEL, date, marker_prefix(date, index) + "skipped.json",
                                  {"status": "skipped", "reason": "existing_product"})
            print("INSTAGRAM_EXTRA_SKIP_DUPLICATE: produto já localizado no feed.")
            return 0
    if not test:
        from variety import reserve
        reserve(date,[i["demo_name"] for i in info.get("items",[info])])
    # Reels extras = "Reels de teste" (só não seguidores primeiro); os Reels dos horários do YouTube
    # seguem normais -> no dia eles se intercalam (normal 08:00, teste ~11:00, normal 14:00, teste ~15:40...).
    trial = kind == "reels" and trial_reels_enabled()
    if kind == "reels":
        media_id = publish_media(token, account_id, media[0], caption, "REELS", trial=trial)
    else:
        urls, hosted = host_images(media)
        try:
            media_id = publish_images(token, account_id, kind, urls, caption)
        except RuntimeError as exc:
            if not test and kind != "story" and "Instagram não publicou o" in str(exc):
                # A Meta pode criar o post e ainda responder com erro de limite.
                # Reservar o horário antes de devolver o erro ao controle de pausa.
                from video_common import upload_release_marker
                upload_release_marker(CHANNEL, date, marker_prefix(date, index) + "uncertain.json",
                                      {"status": "unconfirmed", "items": [x["item_id"] for x in info.get("items", [info])]})
            raise
        finally:
            try:
                delete_hosted(hosted)
            except Exception:
                print("Limpeza das imagens temporárias pendente.")
    try:
        link = permalink(token, media_id)
    except Exception:
        print("Instagram publicou, registrando pelo ID sem permalink.")
        link = ""
    from video_common import upload_release_marker

    upload_release_marker(CHANNEL, date, marker_name(date, index, kind, info["item_id"], test), {
        "platform": "instagram", "format": kind, "instagram_media_id": media_id, "permalink": link,
        "date": date, "index": index, "content_id": info["item_id"], "product": info["display_name"],
        "trial_reel_requested": trial, "trial_reel": bool(trial and getattr(publish_media, "last_trial", False)),
        "code": (info["code_info"] or {}).get("code"), "test": test,
        "items": [item["item_id"] for item in info.get("items", [])],
    })
    print(f"INSTAGRAM_EXTRA_PUBLISH_OK: #{index:02d} {kind} {link or media_id}", flush=True)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    due = sub.add_parser("due", help="imprime o item na hora (ou nada) — usado pelo heartbeat")
    due.add_argument("--date", default="")
    post = sub.add_parser("run")
    post.add_argument("--date", default="")
    post.add_argument("--index", type=int, default=0, help="0 = o item na hora agora")
    post.add_argument("--kind", choices=("image", "carousel", "reels", "story"), default="")
    post.add_argument("--dry-run", action="store_true")
    post.add_argument("--test", action="store_true", help="publica já (marcador test-...)")
    args = parser.parse_args(argv)
    now = datetime.now(TZ)
    date = args.date or now.date().isoformat()
    if args.command == "due":
        if per_day() == 0:
            return 0
        names = ledger_names(date)
        if any(int(m.group(1)) > now.timestamp() for name in names
               if (m := re.fullmatch(r"meta-pause-(\d+)\.json", name))):
            print("META_COOLDOWN: aguardando nova tentativa de extras.")
            return 0
        item = due_item(now, done_indexes(names, date))
        if item:
            print(f"INSTAGRAM_EXTRA_DUE={item[0]}")
        return 0
    plan = {index: kind for index, kind, _ in schedule()}
    index = args.index
    if not index:
        item = due_item(now, set())
        if not item:
            print("INSTAGRAM_EXTRA_NOTHING_DUE: nenhum post extra na hora agora.", flush=True)
            return 0
        index = item[0]
    kind = args.kind or plan.get(index) or PATTERN[(index - 1) % len(PATTERN)]
    try:
        return run(date, index, kind, args.dry_run, args.test)
    except RuntimeError as exc:
        if not (args.test or args.dry_run) and "application request limit reached" in str(exc).lower():
            from video_common import upload_release_marker
            until = int(time.time()) + 1200
            upload_release_marker(CHANNEL, date, f"meta-pause-{until}.json", {"until": until})
        raise


if __name__ == "__main__":
    sys.exit(main())
