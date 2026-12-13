"""Playlists automáticas por categoria (SEO do YouTube: playlists aparecem na busca e
aumentam o tempo assistido). Precisa do escopo youtube.force-ssl no refresh token;
sem ele, só registra um aviso e nunca atrapalha a publicação.

Custo de cota: lista das playlists 1 unidade, criar playlist 50 (uma vez por categoria),
adicionar vídeo 50.
"""
from __future__ import annotations

import re

PLAYLIST_PREFIX = "Achadinhos Shopee:"
QUOTA_HIT = False  # vira True quando a API responde "cota excedida": quem chama deve parar


def playlist_title(category: str) -> str:
    category = re.sub(r"\s+", " ", str(category or "")).strip()
    if not category or "shopee" in category.casefold():
        category = "variedades"
    return f"{PLAYLIST_PREFIX} {category[:1].upper()}{category[1:]}"[:150]


def playlist_description(category: str) -> str:
    name = playlist_title(category).removeprefix(PLAYLIST_PREFIX).strip()
    return (f"Achadinhos da Shopee de {name.lower()}: vídeos com fotos oficiais e o link de cada produto "
            "na descrição. Novos achadinhos todos os dias. Links de afiliado.")


def category_from_title(title: str) -> str:
    """Categoria do título do canal ("Produto da Shopee: gancho | categoria")."""
    parts = str(title or "").replace("#shorts", "").rsplit("|", 1)
    return parts[1].strip() if len(parts) == 2 else ""


def find_playlists(youtube) -> dict[str, str]:
    found, token = {}, None
    for _ in range(20):  # até 1000 playlists; nunca entra em laço sem fim
        response = youtube.playlists().list(part="snippet", mine=True, maxResults=50, pageToken=token).execute()
        if not isinstance(response, dict):
            break
        for item in response.get("items", []):
            found[item["snippet"]["title"]] = item["id"]
        token = response.get("nextPageToken")
        if not isinstance(token, str) or not token:
            break
    return found


def ensure_playlist(youtube, category: str, cache: dict[str, str] | None = None) -> str:
    title = playlist_title(category)
    cache = cache if cache is not None else find_playlists(youtube)
    if title in cache:
        return cache[title]
    created = youtube.playlists().insert(part="snippet,status", body={
        "snippet": {"title": title, "description": playlist_description(category), "defaultLanguage": "pt-BR"},
        "status": {"privacyStatus": "public"},
    }).execute()
    if not isinstance(created, dict) or not isinstance(created.get("id"), str):
        raise RuntimeError("playlist não criada")
    cache[title] = created["id"]
    print(f"YOUTUBE_PLAYLIST_CREATED: {title} ({created['id']})", flush=True)
    return created["id"]


def add_to_category_playlist(youtube, video_id: str, category: str, cache: dict[str, str] | None = None) -> str:
    """Adiciona o vídeo à playlist da categoria. Nunca levanta erro (publicação já feita)."""
    try:
        playlist_id = ensure_playlist(youtube, category, cache)
        youtube.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
        print(f"YOUTUBE_PLAYLIST_OK: {video_id} -> {playlist_title(category)}", flush=True)
        return playlist_id
    except Exception as error:  # escopo ausente, cota, rede: só avisa
        text = str(error)
        if "quota" in text.lower():
            global QUOTA_HIT
            QUOTA_HIT = True
        if "409" in text and "already exists" in text:  # já estava na playlist
            print(f"YOUTUBE_PLAYLIST_OK: {video_id} já estava em {playlist_title(category)}", flush=True)
            return (cache or {}).get(playlist_title(category), "ok")
        hint = " (gere o refresh token com o escopo youtube.force-ssl)" if "insufficient" in text.lower() else ""
        print(f"YOUTUBE_PLAYLIST_SKIPPED: {video_id}: {text[:160]}{hint}", flush=True)
        return ""
