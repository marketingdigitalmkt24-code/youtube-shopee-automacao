#!/usr/bin/env python3
"""Publish validated affiliate videos publicly to the explicitly selected YouTube channel."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

from video_common import (assert_media_quality, release_marker_exists, slot_marker_video_id,
                          slot_production_markers, upload_release_marker)

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def verify_uploaded_video(youtube, video_id: str, expected_channel_id: str, expected_privacy: str = "public") -> None:
    """Confirm YouTube persisted the upload on the intended channel with the requested visibility."""
    for attempt in range(5):
        response = youtube.videos().list(part="snippet,status", id=video_id).execute()
        items = response.get("items", [])
        if items:
            item = items[0]
            actual_channel = item.get("snippet", {}).get("channelId", "")
            actual_privacy = item.get("status", {}).get("privacyStatus", "")
            if actual_channel != expected_channel_id:
                raise RuntimeError(f"Upload verification failed: video {video_id} belongs to channel {actual_channel}, expected {expected_channel_id}.")
            if actual_privacy != expected_privacy:
                raise RuntimeError(f"Upload verification failed: video {video_id} privacy is {actual_privacy}, expected {expected_privacy}.")
            print(f"YOUTUBE_UPLOAD_VERIFIED: https://www.youtube.com/watch?v={video_id} | channel={actual_channel} | privacy={actual_privacy}", flush=True)
            return
        if attempt < 4:
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"YouTube upload {video_id} was accepted but could not be read back for verification.")


def validate_spoken_keyword(subtitles: Path, metadata: dict) -> None:
    keyword = str(metadata.get("primary_keyword") or "").strip()
    spoken = str(metadata.get("spoken_keyword") or "").strip()
    if not keyword or spoken.casefold() != keyword.casefold():
        raise RuntimeError("Palavra-chave principal ausente ou diferente da palavra-chave planejada para a narração.")
    subtitle_text = subtitles.read_text(encoding="utf-8").casefold()
    if keyword.casefold() not in subtitle_text:
        raise RuntimeError(f"A palavra-chave principal não aparece na legenda/narração: {keyword}")


def validate_video(video: Path, metadata: dict):
    thumbnail = Path(metadata["thumbnail"])
    subtitles = Path(metadata["subtitles"])
    if not video.is_file() or video.stat().st_size < 100_000:
        raise RuntimeError("MP4 ausente ou abaixo do tamanho mínimo.")
    if not thumbnail.is_file() or thumbnail.stat().st_size < 10_000:
        raise RuntimeError("Thumbnail ausente ou inválida.")
    if not subtitles.is_file() or subtitles.stat().st_size < 20:
        raise RuntimeError("Legendas SRT ausentes ou vazias.")
    validate_spoken_keyword(subtitles, metadata)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,codec_name,width,height,duration",
         "-of", "json", str(video)],
        capture_output=True, text=True, check=True,
    )
    data = json.loads(probe.stdout)
    streams = data.get("streams", [])
    image = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(data.get("format", {}).get("duration", 0))
    if not image or image.get("codec_name") != "h264" or image.get("width") != 1920 or image.get("height") != 1080:
        raise RuntimeError("Vídeo precisa estar em H.264, 1920x1080 e horizontal 16:9.")
    if not audio or audio.get("codec_name") != "aac":
        raise RuntimeError("Trilha de narração AAC ausente.")
    try:
        image_duration = float(image.get("duration") or duration)
    except (TypeError, ValueError):
        image_duration = duration
    if image_duration < duration * 0.9:
        raise RuntimeError(f"Trilha de vídeo ({image_duration:.1f}s) mais curta que a narração ({duration:.1f}s).")
    if duration < 8 or duration > 180:
        raise RuntimeError(f"Duração fora do intervalo permitido: {duration:.1f}s.")
    assert_media_quality(video, duration)
    if not metadata.get("title") or not metadata.get("description") or not metadata.get("tags"):
        raise RuntimeError("Metadados SEO incompletos.")
    if metadata.get("channel") == "shopee":
        if not str(metadata.get("affiliate_url", "")).startswith("https://"):
            raise RuntimeError("Link oficial de afiliado ausente.")
        if metadata.get("source") != "Shopee Affiliate API productOfferV2":
            raise RuntimeError("Origem do produto não validada.")
    if metadata.get("channel") == "instagram":
        if "https://www.agenciamkt.top/" not in metadata["description"]:
            raise RuntimeError("Link de destino da Agência MKT ausente na descrição.")
    return duration


def probe_media(video: Path) -> tuple[dict | None, dict | None, float]:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,codec_name,width,height,duration",
         "-of", "json", str(video)],
        capture_output=True, text=True, check=True,
    )
    data = json.loads(probe.stdout)
    streams = data.get("streams", [])
    image = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return image, audio, float(data.get("format", {}).get("duration", 0))


def validate_short(metadata: dict) -> tuple[dict, float]:
    """Short vertical 1080x1920, até 10 s, narração audível, link de afiliado na 1ª linha."""
    short = metadata.get("short") or {}
    video = Path(str(short.get("video") or ""))
    subtitles = Path(str(short.get("subtitles") or ""))
    if not video.is_file() or video.stat().st_size < 100_000:
        raise RuntimeError("MP4 do Short ausente ou abaixo do tamanho mínimo.")
    if not subtitles.is_file() or subtitles.stat().st_size < 20:
        raise RuntimeError("Legendas do Short ausentes.")
    validate_spoken_keyword(subtitles, {"primary_keyword": metadata.get("primary_keyword"),
                                        "spoken_keyword": short.get("spoken_keyword")})
    image, audio, duration = probe_media(video)
    if not image or image.get("codec_name") != "h264" or (image.get("width"), image.get("height")) != (1080, 1920):
        raise RuntimeError("Short precisa estar em H.264 vertical 1080x1920.")
    if not audio or audio.get("codec_name") != "aac":
        raise RuntimeError("Trilha de narração AAC ausente no Short.")
    if float(image.get("duration") or duration) < duration * 0.9:
        raise RuntimeError("Trilha de vídeo do Short mais curta que a narração.")
    from shorts import SHORT_MAX_SECONDS
    if duration < 4 or duration > SHORT_MAX_SECONDS + 0.5:
        raise RuntimeError(f"Duração do Short fora do intervalo (4-{SHORT_MAX_SECONDS:.0f} s): {duration:.1f}s.")
    assert_media_quality(video, duration)
    title = str(short.get("title") or "")
    description = str(short.get("description_template") or "")
    affiliate_url = str(metadata.get("affiliate_url") or "")
    if not title or len(title) > 100 or "#shorts" not in title.lower():
        raise RuntimeError("Título do Short inválido (precisa de #shorts e até 100 caracteres).")
    if not affiliate_url.startswith("https://") or affiliate_url not in description.splitlines()[0]:
        raise RuntimeError("Link de afiliado ausente da 1ª linha da descrição do Short.")
    if short.get("has_full_video", True) and "{MAIN_VIDEO_URL}" not in description:
        raise RuntimeError("Descrição do Short sem o link do vídeo completo.")
    return short, duration


def upload_short(args, sidecar: Path, metadata: dict) -> int:
    """Publica o Short do mesmo produto, apontando para o vídeo principal do horário."""
    from shorts import fill_main_video_url, slot_has_horizontal

    short, duration = validate_short(metadata)
    # Horário só de Short: o Short É o vídeo do horário (ocupa o marcador do horário).
    standalone = not slot_has_horizontal(args.slot, args.date)
    print(f"SHORT_READY: {Path(short['video']).name} | {short['title']} | duration={duration:.1f}s", flush=True)
    privacy_status = args.privacy_status or os.getenv("YOUTUBE_UPLOAD_PRIVACY_STATUS", "private").strip().lower()
    if privacy_status not in {"private", "public"}:
        raise RuntimeError("Visibilidade de upload inválida.")
    if privacy_status == "public" and os.getenv("YOUTUBE_UPLOAD_PRIVACY_STATUS", "").lower() != "public":
        raise RuntimeError("Publicação pública não foi autorizada pela configuração deste workflow.")
    if args.dry_run:
        if not standalone:
            fill_main_video_url(short["description_template"], "DRYRUNvideo")
        print(f"SHORT_MODE: {'só Short (ocupa o horário)' if standalone else 'Short + vídeo horizontal'}")
        print("SHORT_DRY_RUN_OK: Short vertical, título e descrição validados; nenhum upload executado.")
        return 0

    content_id = str(metadata.get("content_id", "")).strip()
    main_marker = production_marker_name(args.date, args.slot, "product", content_id)
    prefix = "test-" if privacy_status != "public" else ""
    marker_name = prefix + (main_marker if standalone else "short-" + main_marker)
    if release_marker_exists(args.channel, args.date, marker_name):
        print(f"YOUTUBE_SHORT_SKIP_DUPLICATE: {marker_name}", flush=True)
        return 0
    if privacy_status == "public":
        # Regra 1: um vídeo por data+horário. No horário só de Short, o Short é esse vídeo.
        occupied = slot_production_markers(args.channel, args.date, args.slot, kind="" if standalone else "short")
        if occupied:
            print(f"YOUTUBE_SHORT_SKIP_SLOT_ALREADY_PUBLISHED: {occupied[0]}", flush=True)
            return 0
    main_video_id = ""
    if standalone:
        description = short["description_template"]
    else:
        main_video_id = str(metadata.get("youtube_video_id") or "").strip() or slot_marker_video_id(
            args.channel, args.date, args.slot, test=privacy_status != "public"
        )
        if not main_video_id:
            raise RuntimeError("Vídeo principal do horário não encontrado; o Short precisa apontar para ele.")
        description = fill_main_video_url(short["description_template"], main_video_id)

    youtube = youtube_client(args.channel)
    channel_id = expected_channel_id(youtube, args.channel)
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": short["title"][:100],
                "description": description[:5000],
                "categoryId": "26",
                "tags": metadata["tags"][:20],
                "defaultLanguage": "pt-BR",
                "defaultAudioLanguage": "pt-BR",
            },
            "status": {"privacyStatus": privacy_status, "selfDeclaredMadeForKids": False},
        },
        media_body=MediaFileUpload(str(short["video"]), mimetype="video/mp4", resumable=True),
        notifySubscribers=False,  # o vídeo principal já notificou os inscritos
    )
    video_id = request.execute().get("id")
    if not video_id:
        raise RuntimeError("O YouTube não retornou o ID do Short enviado.")
    marker = {
        "channel": args.channel, "channel_id": channel_id, "video_id": video_id,
        "format": "short", "main_video_id": main_video_id or None, "standalone": standalone, "date": args.date, "slot": args.slot,
        "content_id": content_id, "title": short["title"], "privacy_status": privacy_status,
        "site": site_entry(metadata),
        "marker_name": marker_name, "url": f"https://www.youtube.com/shorts/{video_id}",
        "uploaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "github_run": os.getenv("GITHUB_RUN_ID", ""),
    }
    for attempt in range(3):
        try:
            upload_release_marker(args.channel, args.date, marker_name, marker)
            break
        except Exception as error:
            if attempt == 2:
                print(f"YOUTUBE_SHORT_LEDGER_WRITE_FAILED: Short {video_id} publicado. {error}", flush=True)
                raise
            time.sleep(5 * (attempt + 1))
    verify_uploaded_video(youtube, video_id, channel_id, privacy_status)
    if privacy_status == "public":
        from playlists import add_to_category_playlist
        add_to_category_playlist(youtube, video_id, str(metadata.get("primary_keyword") or ""))
    linked = f"vídeo completo: https://youtu.be/{main_video_id}" if main_video_id else "horário só de Short"
    print(f"YOUTUBE_SHORT_{privacy_status.upper()}_UPLOAD_OK: https://www.youtube.com/shorts/{video_id} | {linked}",
          flush=True)
    return 0


def site_entry(metadata: dict) -> dict:
    """Dados para a vitrine do GitHub Pages (página do produto com o vídeo e o link)."""
    return {
        "name": metadata.get("display_product_name") or metadata.get("title"),
        "category": metadata.get("primary_keyword"),
        "affiliate_url": metadata.get("affiliate_url"),
        "summary": str(metadata.get("description") or "")[:1500],
        "tags": list(metadata.get("tags") or [])[:12],
    }


def remember_main_video_id(sidecar: Path, metadata: dict, video_id: str) -> None:
    """Guarda o ID do vídeo principal no pacote para o Short apontar para ele."""
    metadata["youtube_video_id"] = video_id
    sidecar.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")


def youtube_client(channel: str):
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_name = "YOUTUBE_REFRESH_TOKEN_SHOPEE" if channel == "shopee" else "YOUTUBE_REFRESH_TOKEN_INSTAGRAM"
    # This public repository accepts only the Shopee channel's dedicated OAuth token.
    refresh_token = os.getenv(refresh_name, "").strip()
    if not all((client_id, client_secret, refresh_token)):
        raise RuntimeError(f"Configure YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET e {refresh_name}.")
    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        # Sem "scopes": o token de acesso recebe todos os escopos concedidos ao refresh token
        # (upload, leitura e, se autorizado, youtube.force-ssl para playlists).
    )
    credentials.refresh(Request())
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def expected_channel_id(youtube, channel: str) -> str:
    mine = youtube.channels().list(part="id,snippet", mine=True, maxResults=50).execute()
    mine_ids = {item.get("id") for item in mine.get("items", [])}
    if channel == "shopee":
        expected = os.getenv("YOUTUBE_CHANNEL_ID_SHOPEE", "UC3LvNIrhBVC-BLrbQFjNjfA").strip()
    else:
        expected = os.getenv("YOUTUBE_CHANNEL_ID_INSTAGRAM", "UCohMWgbxtcAyp8HBFVIdNrQ").strip()
    if not expected or expected not in mine_ids:
        raise RuntimeError(
            f"O OAuth conectado não tem acesso ao canal configurado ({expected}). "
            "Nenhum vídeo foi enviado; confira a autorização do canal e o refresh token."
        )
    print(f"YOUTUBE_TARGET_CHANNEL_OK: {expected} ({channel})", flush=True)
    return expected


def production_marker_name(date: str, slot: int, prefix: str, content_id: str) -> str:
    return f"{date}-slot-{slot:02d}-{prefix}-{content_id}.json"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", choices=("shopee", "instagram"), required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--slot", type=int, choices=range(1, 12), required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--privacy-status", choices=("private", "public"), default=None, help="YouTube visibility for this upload")
    parser.add_argument("--check-channel", action="store_true", help="Validate OAuth and expected YouTube channel without uploading")
    parser.add_argument("--register-existing-video-id", help="Register a video already uploaded to YouTube, without uploading it again")
    parser.add_argument("--short", action="store_true", help="Validate/upload the vertical Short of this slot's product")
    args = parser.parse_args()
    if args.check_channel:
        youtube = youtube_client(args.channel)
        expected_channel_id(youtube, args.channel)
        print("OAUTH_CHANNEL_VALIDATION_OK: nenhum vídeo foi publicado.", flush=True)
        return 0

    root = Path(f"video-automation/output/affiliate/{args.channel}/{args.date}")
    candidates = []
    for sidecar in root.glob("*.json"):
        try:
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if metadata.get("channel") == args.channel and str(metadata.get("date")) == args.date and int(metadata.get("slot", 0)) == args.slot:
            candidates.append((sidecar, metadata))
    if len(candidates) != 1:
        raise RuntimeError(f"Esperado exatamente um vídeo para {args.channel} {args.date} slot {args.slot}; encontrados {len(candidates)}.")
    sidecar, metadata = candidates[0]
    if args.short:
        if args.channel != "shopee":
            raise RuntimeError("Shorts automáticos existem só no canal Shopee.")
        return upload_short(args, sidecar, metadata)
    video = Path(metadata["video"])
    duration = validate_video(video, metadata)
    content_id = str(metadata.get("content_id", "")).strip()
    if not content_id:
        raise RuntimeError("Identificador editorial ausente.")
    prefix = "product" if args.channel == "shopee" else "topic"
    print(f"READY: {video.name} | {metadata['title']} | duration={duration:.1f}s", flush=True)

    privacy_status = args.privacy_status or os.getenv("YOUTUBE_UPLOAD_PRIVACY_STATUS", "private").strip().lower()
    if privacy_status not in {"private", "public"}:
        raise RuntimeError("Visibilidade de upload inválida.")
    if privacy_status == "public" and os.getenv("YOUTUBE_UPLOAD_PRIVACY_STATUS", "").lower() != "public":
        raise RuntimeError("Publicação pública não foi autorizada pela configuração deste workflow.")
    marker_name = production_marker_name(args.date, args.slot, prefix, content_id)
    if privacy_status != "public":
        # Testes privados ficam registrados à parte e nunca ocupam um horário de produção.
        marker_name = "test-" + marker_name

    if args.register_existing_video_id:
        marker_name = production_marker_name(args.date, args.slot, prefix, content_id)
        youtube = youtube_client(args.channel)
        channel_id = expected_channel_id(youtube, args.channel)
        existing = youtube.videos().list(
            part="snippet,status", id=args.register_existing_video_id
        ).execute().get("items", [])
        if not existing:
            raise RuntimeError("O ID informado não foi encontrado no YouTube.")
        item = existing[0]
        if item.get("snippet", {}).get("channelId") != channel_id:
            raise RuntimeError("O vídeo informado não pertence ao canal configurado; ledger não alterado.")
        if item.get("status", {}).get("privacyStatus") != "public":
            raise RuntimeError("O vídeo existente não está público; ledger não alterado.")
        if item.get("snippet", {}).get("title", "") != metadata["title"][:100]:
            raise RuntimeError(
                "O vídeo existente não corresponde ao produto gerado neste slot; "
                "ledger não alterado para evitar marcar conteúdo incorreto."
            )
        marker = {
            "channel": args.channel,
            "channel_id": channel_id,
            "video_id": args.register_existing_video_id,
            "date": args.date,
            "slot": args.slot,
            "content_id": content_id,
            "title": item.get("snippet", {}).get("title", metadata["title"]),
            "privacy_status": "public",
            "marker_name": marker_name,
        }
        upload_release_marker(args.channel, args.date, marker_name, marker)
        remember_main_video_id(sidecar, metadata, args.register_existing_video_id)
        print(f"YOUTUBE_EXISTING_UPLOAD_REGISTERED: https://www.youtube.com/watch?v={args.register_existing_video_id}", flush=True)
        return 0

    if args.dry_run:
        print("DRY_RUN_OK: vídeo, SEO, thumbnail e legendas validados; nenhum upload executado.")
        return 0
    from shorts import slot_has_horizontal

    if not slot_has_horizontal(args.slot, args.date):
        # Agenda: 5 vídeos horizontais + 10 Shorts por dia. Este horário publica só o Short.
        print(f"YOUTUBE_HORIZONTAL_SKIPPED: horário {args.slot} é só de Short.", flush=True)
        return 0
    if release_marker_exists(args.channel, args.date, marker_name):
        print(f"YOUTUBE_SKIP_DUPLICATE: {marker_name}", flush=True)
        return 0
    if privacy_status == "public":
        # Proteção por horário: um novo produto não pode ser publicado num horário já ocupado.
        occupied = slot_production_markers(args.channel, args.date, args.slot)
        if occupied:
            print(f"YOUTUBE_SKIP_SLOT_ALREADY_PUBLISHED: {occupied[0]}", flush=True)
            return 0

    youtube = youtube_client(args.channel)
    channel_id = expected_channel_id(youtube, args.channel)
    category_id = "26" if args.channel == "shopee" else "22"
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": metadata["title"][:100],
                "description": metadata["description"][:5000],
                "categoryId": category_id,
                "tags": metadata["tags"][:20],
                "defaultLanguage": "pt-BR",
                "defaultAudioLanguage": "pt-BR",
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        },
        media_body=MediaFileUpload(str(video), mimetype="video/mp4", resumable=True),
        notifySubscribers=privacy_status == "public",
    )
    response = request.execute()
    video_id = response.get("id")
    if not video_id:
        raise RuntimeError("O YouTube não retornou o ID do vídeo enviado.")
    thumbnail_ok = True
    try:
        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(metadata["thumbnail"]), mimetype="image/jpeg"),
        ).execute()
    except HttpError as error:
        thumbnail_ok = False
        print(
            "YOUTUBE_THUMBNAIL_WARNING: vídeo publicado, mas o YouTube recusou a thumbnail personalizada. "
            "Verifique a elegibilidade de recursos do canal no YouTube Studio. "
            f"Detalhe: {error}",
            flush=True,
        )
    marker = {
        "channel": args.channel,
        "channel_id": channel_id,
        "video_id": video_id,
        "date": args.date,
        "slot": args.slot,
        "content_id": content_id,
        "title": metadata["title"],
        "privacy_status": privacy_status,
        "site": site_entry(metadata),
        "marker_name": marker_name,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "uploaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "github_run": os.getenv("GITHUB_RUN_ID", ""),
    }
    for attempt in range(3):
        try:
            upload_release_marker(args.channel, args.date, marker_name, marker)
            break
        except Exception as error:  # o vídeo já está no ar: insistir no ledger evita reenvio duplicado
            if attempt == 2:
                print(f"YOUTUBE_LEDGER_WRITE_FAILED: video {video_id} publicado; registre com existing_video_id. {error}", flush=True)
                raise
            time.sleep(5 * (attempt + 1))
    remember_main_video_id(sidecar, metadata, video_id)
    # Registrado antes da verificação: se ela falhar, um novo disparo não reenvia o vídeo.
    verify_uploaded_video(youtube, video_id, channel_id, privacy_status)
    print(f"YOUTUBE_{privacy_status.upper()}_UPLOAD_OK: https://www.youtube.com/watch?v={video_id}", flush=True)
    if privacy_status == "public":
        from playlists import add_to_category_playlist
        add_to_category_playlist(youtube, video_id, str(metadata.get("primary_keyword") or ""))
    if not thumbnail_ok:
        print("YOUTUBE_PUBLISHED_WITHOUT_CUSTOM_THUMBNAIL: publicação concluída e protegida contra duplicidade.", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"YOUTUBE_PUBLISH_ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
