#!/usr/bin/env python3
"""Publica no Instagram (Reels) o vídeo vertical do produto do horário.

- Conta profissional do Instagram vinculada à página do Facebook. Token: INSTAGRAM_ACCESS_TOKEN
  (ou o FACEBOOK_PAGE_TOKEN, se ele tiver instagram_basic + instagram_content_publish).
  Conta: INSTAGRAM_ACCOUNT_ID ou descoberta pela página (instagram_business_account).
  Token do "Login do Instagram" (começa com IGAA) usa graph.instagram.com.
- Upload direto do arquivo (upload_type=resumable em rupload.facebook.com): não precisa de URL pública.
- Mesmos horários do Facebook (3 a 5 por dia; INSTAGRAM_SLOTS fixa outros); slot 11 = teste.
- Idempotência: marcador instagram-AAAA-MM-DD-slot-NN-product-ID.json (teste: test-instagram-...).
Roda depois do YouTube/Facebook (continue-on-error) e nunca os afeta.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

from shorts import slot_posts_instagram
from upload_youtube import probe_media
from video_common import release_marker_exists, upload_release_marker

VERSION = "v21.0"


def credentials() -> tuple[str, str]:
    token = os.getenv("INSTAGRAM_ACCESS_TOKEN", "").strip() or os.getenv("FACEBOOK_PAGE_TOKEN", "").strip()
    return token, os.getenv("INSTAGRAM_ACCOUNT_ID", "").strip()


def graph_host(token: str) -> str:
    return "https://graph.instagram.com" if token.startswith("IG") else "https://graph.facebook.com"


def api_error(response: requests.Response) -> str:
    try:
        error = response.json().get("error") or {}
        return str(error.get("message") or response.text[:200])
    except ValueError:
        return response.text[:200]


def resolve_account(token: str, account_id: str) -> tuple[str, str]:
    """(id, @usuário) da conta profissional do Instagram."""
    host = graph_host(token)
    if account_id:
        response = requests.get(f"{host}/{VERSION}/{account_id}", params={"fields": "id,username",
                                                                          "access_token": token}, timeout=30)
    elif host.endswith("instagram.com"):
        response = requests.get(f"{host}/{VERSION}/me", params={"fields": "user_id,username",
                                                               "access_token": token}, timeout=30)
    else:
        page_id = os.getenv("FACEBOOK_PAGE_ID", "").strip()
        if not page_id:
            raise RuntimeError("Sem INSTAGRAM_ACCOUNT_ID e sem FACEBOOK_PAGE_ID para descobrir a conta.")
        response = requests.get(f"{host}/{VERSION}/{page_id}", params={
            "fields": "instagram_business_account{id,username}", "access_token": token}, timeout=30)
        if response.status_code < 400:
            account = response.json().get("instagram_business_account") or {}
            if not account.get("id"):
                raise RuntimeError("A página do Facebook não tem conta do Instagram profissional vinculada "
                                   "(ou o token não tem instagram_basic).")
            return str(account["id"]), str(account.get("username") or "")
    if response.status_code >= 400:
        raise RuntimeError(f"Instagram recusou o token/conta: {api_error(response)}")
    data = response.json()
    return str(data.get("user_id") or data.get("id")), str(data.get("username") or "")


def validate_instagram(metadata: dict) -> dict:
    package = metadata.get("instagram") or {}
    video = Path(str(package.get("video") or ""))
    if not video.is_file() or video.stat().st_size < 100_000:
        raise RuntimeError("Vídeo do Instagram ausente ou abaixo do tamanho mínimo.")
    image, audio, duration = probe_media(video)
    if not image or (image.get("width"), image.get("height")) != (1080, 1920) or not audio:
        raise RuntimeError("Reels precisa ser vertical 1080x1920 com narração.")
    if not 3 <= duration <= 90:
        raise RuntimeError(f"Duração do Reels fora de 3-90 s: {duration:.1f}s.")
    caption = str(package.get("caption") or "")
    if not caption or len(caption) > 2200 or caption.count("#") > 30:
        raise RuntimeError("Legenda do Instagram vazia, longa demais ou com hashtags demais.")
    print(f"INSTAGRAM_VIDEO_OK: {video.name} | {duration:.1f}s | código={package.get('product_code') or '-'}",
          flush=True)
    return package


TRIAL_VERSION = "v23.0"  # Reels de teste (trial_params) exigem uma versão mais nova da Graph API


def trial_reels_enabled() -> bool:
    return os.getenv("INSTAGRAM_TRIAL_REELS", "1").strip() != "0"


def publish_media(token: str, account_id: str, video: Path, caption: str = "", kind: str = "REELS",
                  trial: bool = False) -> str:
    """Reels (com legenda) ou Stories (vídeo vertical, sem legenda) por upload direto do arquivo.

    trial=True: "Reels de teste" do Instagram (mostrado primeiro só para quem NÃO segue a conta;
    graduation_strategy=SS_PERFORMANCE: o Instagram compartilha com os seguidores se for bem).
    Se a conta/API não aceitar, publica como Reels normal (INSTAGRAM_TRIAL_FALLBACK).
    """
    host = graph_host(token)
    fields = {"media_type": kind, "upload_type": "resumable", "access_token": token}
    version = VERSION
    if kind == "REELS":
        fields.update({"caption": caption, "share_to_feed": "true"})
        if trial:
            fields.pop("share_to_feed")
            fields["trial_params"] = json.dumps({"graduation_strategy": "SS_PERFORMANCE"})
            version = TRIAL_VERSION
    response = requests.post(f"{host}/{version}/{account_id}/media", data=fields, timeout=60)
    if trial and (response.status_code >= 400 or not response.json().get("id")):
        print(f"::warning::INSTAGRAM_TRIAL_FALLBACK: Reels de teste recusado ({api_error(response)[:200]}); "
              "publicando como Reels normal.", flush=True)
        return publish_media(token, account_id, video, caption, kind, trial=False)
    if response.status_code >= 400 or not response.json().get("id"):
        raise RuntimeError(f"Instagram recusou o {kind}: {api_error(response)}")
    publish_media.last_trial = bool(trial)
    if trial:
        print("INSTAGRAM_TRIAL_REEL: enviado como Reels de teste (só não seguidores primeiro).", flush=True)
    container = str(response.json()["id"])
    upload_uri = str(response.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/{VERSION}/{container}")
    data = video.read_bytes()
    response = requests.post(upload_uri, data=data, timeout=600, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))})
    if response.status_code >= 400:
        raise RuntimeError(f"Instagram recusou o envio do arquivo: {api_error(response)}")
    for _ in range(60):  # até ~5 min processando
        time.sleep(5)
        status = requests.get(f"{host}/{VERSION}/{container}", params={
            "fields": "status_code,status", "access_token": token}, timeout=30).json()
        if status.get("status_code") == "FINISHED":
            break
        if status.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram não processou o vídeo: {status.get('status')}")
    else:
        raise RuntimeError("Instagram demorou demais para processar o vídeo.")
    response = requests.post(f"{host}/{VERSION}/{account_id}/media_publish",
                             data={"creation_id": container, "access_token": token}, timeout=60)
    if response.status_code >= 400 or not response.json().get("id"):
        raise RuntimeError(f"Instagram não publicou: {api_error(response)}")
    return str(response.json()["id"])


def publish_reel(token: str, account_id: str, video: Path, caption: str) -> str:
    return publish_media(token, account_id, video, caption, "REELS")



def recent_match(token, account_id, caption):
    """Confere o feed real antes de enviar. Nunca deduz publicação só pelo título."""
    import re
    def keys(text):
        return set(re.findall(r"\bcódigo\s*[:\-]?\s*(\d{3,})\b", text.casefold()))
    def clean(text):
        return " ".join(re.sub(r"(?<!\S)#\w+", "", text).casefold().split())
    target = keys(caption)
    response = requests.get(f"{graph_host(token)}/{VERSION}/{account_id}/media",
                            params={"fields": "id,caption", "limit": 100},
                            headers={"Authorization": "Bearer " + token}, timeout=30)
    if response.status_code != 200 or "data" not in response.json():
        raise RuntimeError("Consulta ao feed indisponível. Envio suspenso para evitar repetição.")
    for row in response.json()["data"]:
        previous = row.get("caption") or ""
        if (target & keys(previous)) or (clean(caption) and clean(previous) == clean(caption)):
            return True
    return False


def caption_experiment(text, day, slot):
    """Alterna pares de horários para incluir testes e Reels normais nos dois grupos."""
    import re
    from datetime import date
    without = (date.fromisoformat(str(day)).toordinal() + (int(slot) - 1) // 2) % 2 == 0
    if without:
        text = re.sub(r"(?<!\S)#[\w]+", "", text).strip()
    print("IG_CAPTION_GROUP:", "com_hashtags" if re.search(r"(?<!\S)#\w+", text) else "sem_hashtags")
    return text


def fill_profile(caption: str, username: str) -> str:
    from shorts import PROFILE_PLACEHOLDER

    handle = f"@{username}" if username else "o nosso perfil"
    return caption.replace(PROFILE_PLACEHOLDER, handle)


def publishing_quota(token: str, account_id: str) -> str:
    """Só leitura: exige instagram_content_publish; confirma a permissão sem publicar."""
    try:
        response = requests.get(f"{graph_host(token)}/{VERSION}/{account_id}/content_publishing_limit",
                                params={"fields": "quota_usage,config", "access_token": token}, timeout=30)
    except requests.RequestException as error:
        return f"não verificado ({str(error)[:100]})"
    if response.status_code >= 400:
        return f"SEM PERMISSÃO para publicar: {api_error(response)[:200]}"
    data = (response.json().get("data") or [{}])[0]
    total = (data.get("config") or {}).get("quota_total", "?")
    return f"ok ({data.get('quota_usage', 0)}/{total} posts nas últimas 24 h)"


def permalink(token: str, media_id: str) -> str:
    try:
        response = requests.get(f"{graph_host(token)}/{VERSION}/{media_id}",
                                 params={"fields": "permalink", "access_token": token}, timeout=30)
        return str(response.json().get("permalink") or "")
    except (requests.RequestException, ValueError):
        return ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--slot", type=int, choices=range(1, 12), required=True)
    parser.add_argument("--dry-run", action="store_true", help="valida vídeo e conta; não publica")
    parser.add_argument("--test", action="store_true", help="post de teste (marcador test-instagram-...)")
    args = parser.parse_args(argv)
    token, account_id = credentials()
    if not token:
        print("INSTAGRAM_SKIPPED: configure INSTAGRAM_ACCESS_TOKEN (ou FACEBOOK_PAGE_TOKEN com Instagram).",
              flush=True)
        return 0
    if not slot_posts_instagram(args.slot, args.date):
        print(f"INSTAGRAM_SKIPPED: horário {args.slot} não posta no Instagram.", flush=True)
        return 0
    found = []
    for sidecar in Path(f"video-automation/output/affiliate/shopee/{args.date}").glob("*.json"):
        try:
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(metadata.get("date")) == args.date and int(metadata.get("slot", 0)) == args.slot:
            found.append(metadata)
    if len(found) != 1:
        raise RuntimeError(f"Esperado um produto para {args.date} slot {args.slot}; encontrados {len(found)}.")
    metadata = found[0]
    package = validate_instagram(metadata)
    package = dict(package, caption=caption_experiment(package["caption"], args.date, args.slot))
    try:
        account_id, username = resolve_account(token, account_id)
    except (RuntimeError, requests.RequestException) as error:
        print(f"::error::Instagram: {str(error)[:300]} Gere o token com instagram_basic e "
              "instagram_content_publish (página vinculada) e atualize o secret.", flush=True)
        raise
    print(f"INSTAGRAM_ACCOUNT_OK: @{username or '?'} ({account_id})", flush=True)
    content_id = str(metadata.get("content_id") or "")
    marker = f"{'test-' if args.test else ''}instagram-{args.date}-slot-{args.slot:02d}-product-{content_id}.json"
    if args.dry_run:
        print(f"INSTAGRAM_PUBLISH_PERMISSION: {publishing_quota(token, account_id)}", flush=True)
        for line in fill_profile(package["caption"], username).splitlines():
            print(f"INSTAGRAM_CAPTION| {line}", flush=True)
        print("INSTAGRAM_DRY_RUN_OK: vídeo, legenda e conta validados; nada publicado.", flush=True)
        return 0
    if release_marker_exists("shopee", args.date, marker):
        print(f"INSTAGRAM_SKIP_DUPLICATE: {marker}", flush=True)
        return 0
    if not args.test and recent_match(token, account_id, package["caption"]):
        print("INSTAGRAM_SKIP_DUPLICATE: código ou legenda já consta no feed.")
        return 0
    try:
        media_id = publish_reel(token, account_id, Path(package["video"]), fill_profile(package["caption"], username))
    except (RuntimeError, requests.RequestException) as error:
        print(f"::error::Instagram não publicou {args.date} slot {args.slot}: {str(error)[:300]}", flush=True)
        raise
    try:
        link = permalink(token, media_id)
    except Exception:
        link = ""
    upload_release_marker("shopee", args.date, marker, {
        "platform": "instagram", "instagram_media_id": media_id, "permalink": link, "account": username,
        "date": args.date, "slot": args.slot, "content_id": content_id,
        "product_code": package.get("product_code"), "test": args.test,
    })
    print(f"INSTAGRAM_PUBLISH_OK: {link or media_id}", flush=True)
    if args.slot != 11:
        publish_story(token, account_id, package, args, content_id)
    return 0


def publish_story(token: str, account_id: str, package: dict, args, content_id: str) -> None:
    """Stories com o mesmo vídeo vertical (código na tela). Falha aqui nunca desfaz o Reels."""
    if os.getenv("INSTAGRAM_STORIES", "1").strip() == "0":
        return
    marker = f"{'test-' if args.test else ''}instagram-story-{args.date}-slot-{args.slot:02d}-product-{content_id}.json"
    if release_marker_exists("shopee", args.date, marker):
        print(f"INSTAGRAM_STORY_SKIP_DUPLICATE: {marker}", flush=True)
        return
    try:
        story_id = publish_media(token, account_id, Path(package["video"]), kind="STORIES")
    except (RuntimeError, requests.RequestException) as error:
        print(f"::warning::Stories não publicado ({args.date} slot {args.slot}): {str(error)[:300]}", flush=True)
        return
    upload_release_marker("shopee", args.date, marker, {
        "platform": "instagram_story", "instagram_media_id": story_id, "date": args.date, "slot": args.slot,
        "content_id": content_id, "product_code": package.get("product_code"), "test": args.test,
    })
    print(f"INSTAGRAM_STORY_OK: {story_id}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
