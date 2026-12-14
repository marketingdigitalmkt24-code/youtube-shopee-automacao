#!/usr/bin/env python3
"""Publica na página do Facebook o vídeo vertical do produto do horário.

- Vídeo próprio do Facebook: no fim fala/mostra "clique no link da descrição" (lá o link é clicável).
- Link de rastreio da Shopee (sub_ids facebook / data / horário) na descrição.
- 5 posts por dia (FACEBOOK_SLOTS, padrão 1,3,5,7,9) para não parecer spam; slot 11 = teste.
- Idempotência: marcador facebook-AAAA-MM-DD-slot-NN-product-ID.json no arquivo do mês
  (teste: test-facebook-...). Sem FACEBOOK_PAGE_ID/FACEBOOK_PAGE_TOKEN, não faz nada.
O YouTube não muda: este script roda depois dos uploads do YouTube e nunca os afeta.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import requests

from shorts import slot_posts_facebook
from upload_youtube import probe_media
from video_common import release_marker_exists, upload_release_marker

GRAPH = "https://graph.facebook.com/v21.0"
GRAPH_VIDEO = "https://graph-video.facebook.com/v21.0"


def facebook_marker_name(date: str, slot: int, content_id: str, test: bool) -> str:
    return f"{'test-' if test else ''}facebook-{date}-slot-{int(slot):02d}-product-{content_id}.json"


def validate_facebook(metadata: dict) -> dict:
    package = metadata.get("facebook") or {}
    video = Path(str(package.get("video") or ""))
    if not video.is_file() or video.stat().st_size < 100_000:
        raise RuntimeError("Vídeo do Facebook ausente ou abaixo do tamanho mínimo.")
    image, audio, duration = probe_media(video)
    if not image or (image.get("width"), image.get("height")) != (1080, 1920) or not audio:
        raise RuntimeError("Vídeo do Facebook precisa ser vertical 1080x1920 com narração.")
    if not 3 <= duration <= 90:
        raise RuntimeError(f"Duração do vídeo do Facebook fora de 3-90 s: {duration:.1f}s.")
    description = str(package.get("description") or "")
    link = str(package.get("tracking_url") or "")
    if not link.startswith("https://") or link not in description.splitlines()[1]:
        raise RuntimeError("Link de rastreio ausente da 2ª linha da descrição do Facebook.")
    print(f"FACEBOOK_VIDEO_OK: {video.name} | {duration:.1f}s | link={link}", flush=True)
    return package


def publish_video(page_id: str, token: str, video: Path, title: str, description: str) -> str:
    with video.open("rb") as handle:
        response = requests.post(
            f"{GRAPH_VIDEO}/{page_id}/videos",
            data={"access_token": token, "title": title[:250], "description": description,
                  "published": "true"},
            files={"source": (video.name, handle, "video/mp4")}, timeout=600,
        )
    payload = response.json() if response.content else {}
    if response.status_code >= 400 or not payload.get("id"):
        error = (payload.get("error") or {}).get("message") or response.text[:200]
        raise RuntimeError(f"Facebook recusou o vídeo: {error}")
    return str(payload["id"])


def page_token(page_id: str, token: str) -> str:
    """Token da página para publicar vídeo.

    Se o secret tem um token de USUÁRIO (ex.: o mesmo token cadastrado para o Instagram),
    troca pelo token da página via /{page_id}?fields=access_token (precisa de pages_show_list).
    Em qualquer falha devolve o token original (o erro aparece na publicação).
    """
    try:
        me = requests.get(f"{GRAPH}/me", params={"fields": "id", "access_token": token}, timeout=30).json()
        if str(me.get("id") or "") == page_id:
            return token
        page = requests.get(f"{GRAPH}/{page_id}", params={"fields": "access_token", "access_token": token},
                            timeout=30).json()
        derived = str(page.get("access_token") or "")
        if derived:
            print("FACEBOOK_PAGE_TOKEN_DERIVED: token de usuário trocado pelo token da página.", flush=True)
            return derived
    except (requests.RequestException, ValueError):
        pass
    return token


def token_report(page_id: str, token: str) -> str:
    """Diagnóstico só de leitura (nunca mostra o token): tipo, validade, escopos e se é da página certa."""
    parts = []
    try:
        me = requests.get(f"{GRAPH}/me", params={"fields": "id,name", "access_token": token}, timeout=30).json()
        if me.get("id"):
            kind = "token da PÁGINA certa" if str(me["id"]) == page_id else f"token de outro perfil/página ({me.get('name')})"
            parts.append(f"{kind}")
        else:
            parts.append(f"/me falhou: {(me.get('error') or {}).get('message', '')[:120]}")
        info = requests.get(f"{GRAPH}/debug_token", params={"input_token": token, "access_token": token},
                            timeout=30).json().get("data") or {}
        if info:
            expires = info.get("expires_at") or 0
            parts.append(f"tipo={info.get('type')} válido={info.get('is_valid')} "
                         f"expira={'nunca' if not expires else expires}")
            scopes = set(info.get("scopes") or [])
            parts.append("escopos=" + ",".join(sorted(scopes)))
            missing = [s for s in ("pages_manage_posts", "pages_read_engagement", "pages_show_list")
                       if s not in scopes]
            if missing:
                parts.append("FALTAM=" + ",".join(missing))
    except (requests.RequestException, ValueError) as error:
        parts.append(f"diagnóstico indisponível ({str(error)[:80]})")
    return " | ".join(parts)


def video_permalink(video_id: str, token: str) -> str:
    try:
        response = requests.get(f"{GRAPH}/{video_id}", params={"fields": "permalink_url", "access_token": token},
                                timeout=30)
        link = str(response.json().get("permalink_url") or "")
        return f"https://www.facebook.com{link}" if link.startswith("/") else link
    except (requests.RequestException, ValueError):
        return ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--slot", type=int, choices=range(1, 12), required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--test", action="store_true", help="post de teste (marcador test-facebook-...)")
    args = parser.parse_args(argv)
    page_id = os.getenv("FACEBOOK_PAGE_ID", "").strip()
    token = os.getenv("FACEBOOK_PAGE_TOKEN", "").strip()
    if not page_id or not token:
        print("FACEBOOK_SKIPPED: configure FACEBOOK_PAGE_ID e FACEBOOK_PAGE_TOKEN.", flush=True)
        return 0
    if not slot_posts_facebook(args.slot, args.date):
        print(f"FACEBOOK_SKIPPED: horário {args.slot} não posta no Facebook (5 posts/dia).", flush=True)
        return 0
    root = Path(f"video-automation/output/affiliate/shopee/{args.date}")
    found = []
    for sidecar in root.glob("*.json"):
        try:
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(metadata.get("date")) == args.date and int(metadata.get("slot", 0)) == args.slot:
            found.append(metadata)
    if len(found) != 1:
        raise RuntimeError(f"Esperado um produto para {args.date} slot {args.slot}; encontrados {len(found)}.")
    metadata = found[0]
    package = validate_facebook(metadata)
    content_id = str(metadata.get("content_id") or "")
    marker = facebook_marker_name(args.date, args.slot, content_id, test=args.test)
    token = page_token(page_id, token)
    if args.dry_run:
        print(f"FACEBOOK_TOKEN_CHECK: {token_report(page_id, token)}", flush=True)
        print("FACEBOOK_DRY_RUN_OK: vídeo e descrição validados; nada publicado.", flush=True)
        return 0
    if release_marker_exists("shopee", args.date, marker):
        print(f"FACEBOOK_SKIP_DUPLICATE: {marker}", flush=True)
        return 0
    try:
        video_id = publish_video(page_id, token, Path(package["video"]), package["title"], package["description"])
    except RuntimeError as error:
        hint = ""
        if any(word in str(error) for word in ("permission", "impersonat", "expired", "Session", "token")):
            hint = (" Token da página expirado ou sem permissão: gere um token de página que NÃO expira "
                    "(token de usuário de longa duração -> /me/accounts) com pages_manage_posts, "
                    "pages_read_engagement e pages_show_list e atualize o secret FACEBOOK_PAGE_TOKEN.")
        print(f"FACEBOOK_TOKEN_CHECK: {token_report(page_id, token)}", flush=True)
        print(f"::error::Facebook não publicou {args.date} slot {args.slot}: {str(error)[:300]}{hint}", flush=True)
        raise
    permalink = video_permalink(video_id, token)
    upload_release_marker("shopee", args.date, marker, {
        "platform": "facebook", "facebook_video_id": video_id, "permalink": permalink,
        "date": args.date, "slot": args.slot, "content_id": content_id, "title": package["title"],
        "tracking_url": package["tracking_url"], "tracking_sub_ids": package.get("tracking_sub_ids", []),
        "test": args.test,
    })
    print(f"FACEBOOK_PUBLISH_OK: {permalink or video_id}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
