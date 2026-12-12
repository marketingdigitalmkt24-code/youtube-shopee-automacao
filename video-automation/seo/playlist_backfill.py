#!/usr/bin/env python3
"""Coloca os vídeos públicos antigos nas playlists por categoria, aos poucos.

Os vídeos novos já entram na playlist no upload. Este script (diário, no
posting-analysis.yml) adiciona até LIMIT vídeos antigos por dia (50 unidades de cota
cada), do mais novo para o mais velho, pulando os que já estão em alguma playlist do canal.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "affiliate"))
sys.path.insert(0, str(ROOT / "seo"))

LIMIT = 15


def playlist_members(youtube, playlist_ids: list[str]) -> set[str]:
    members = set()
    for playlist_id in playlist_ids:
        token = None
        for _ in range(40):
            response = youtube.playlistItems().list(part="contentDetails", playlistId=playlist_id,
                                                    maxResults=50, pageToken=token).execute()
            members |= {item["contentDetails"]["videoId"] for item in response.get("items", [])}
            token = response.get("nextPageToken")
            if not isinstance(token, str) or not token:
                break
    return members


def pending_videos(videos: list[dict], members: set[str], limit: int = LIMIT) -> list[tuple[str, str]]:
    """(video_id, categoria) dos vídeos públicos fora das playlists, mais novos primeiro."""
    from playlists import category_from_title

    rows = []
    for video in videos:
        if video.get("status", {}).get("privacyStatus") != "public" or video.get("id") in members:
            continue
        snippet = video.get("snippet", {})
        rows.append((snippet.get("publishedAt", ""), video["id"], category_from_title(snippet.get("title", ""))))
    rows.sort(reverse=True)
    return [(video_id, category) for _, video_id, category in rows[:limit]]


def main(argv=None) -> int:
    from playlists import PLAYLIST_PREFIX, add_to_category_playlist, find_playlists
    from seo_performance_review import access_token, fetch_videos
    from upload_youtube import youtube_client

    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=LIMIT)
    args = parser.parse_args(argv)
    youtube = youtube_client("shopee")
    try:
        cache = find_playlists(youtube)
    except Exception as error:
        print(f"PLAYLIST_BACKFILL_SKIPPED: {str(error)[:200]}")
        return 0
    ours = [pid for title, pid in cache.items() if title.startswith(PLAYLIST_PREFIX)]
    members = playlist_members(youtube, ours)
    videos = fetch_videos(access_token("YOUTUBE_REFRESH_TOKEN_SHOPEE"), "UC3LvNIrhBVC-BLrbQFjNjfA", limit=400)
    todo = pending_videos(videos, members, args.limit)
    added = sum(1 for video_id, category in todo if add_to_category_playlist(youtube, video_id, category, cache))
    print(f"PLAYLIST_BACKFILL_OK: {added}/{len(todo)} vídeos adicionados | já em playlists: {len(members)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
