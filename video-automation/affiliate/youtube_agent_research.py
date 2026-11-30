"""Lightweight YouTube Agent research: public search signals only, never competitor media."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests

CACHE_DIR = Path(os.getenv("YOUTUBE_AGENT_CACHE_DIR", "video-automation/cache/youtube-agent"))
CACHE_TTL = 24 * 60 * 60
SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
VIDEO_URL = "https://www.googleapis.com/youtube/v3/videos"


def _key(value: str) -> str:
    return hashlib.sha256(value.casefold().encode("utf-8")).hexdigest()[:20]


def research_keyword(keyword: str, channel: str, max_competitors: int = 8) -> dict:
    """Return autocomplete demand signals and optional public competitor metadata.

    No video, audio, thumbnail, transcript, or other competitor asset is downloaded.
    Data API usage is opt-in through an existing key and bounded to one search request.
    """
    keyword = re.sub(r"\\s+", " ", str(keyword or "")).strip()[:160]
    if not keyword:
        return {"keyword": "", "suggestions": [], "competitors": [], "source": "none"}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"{channel}-{_key(keyword)}.json"
    now = int(time.time())
    if cache.exists():
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if now - int(saved.get("cached_at", 0)) < CACHE_TTL:
                return saved
        except (ValueError, OSError, TypeError):
            pass

    result = {
        "keyword": keyword, "suggestions": [], "competitors": [],
        "source": "youtube_autocomplete", "cached_at": now,
        "policy": "metadata_only_no_competitor_media_or_transcripts",
    }
    try:
        response = requests.get(
            SUGGEST_URL, params={"client": "youtube", "ds": "yt", "q": keyword},
            headers={"User-Agent": "Mozilla/5.0"}, timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        result["suggestions"] = [
            str(row[0]) for row in (payload[1] if len(payload) > 1 else [])
            if isinstance(row, list) and row and row[0]
        ][:12]
    except (requests.RequestException, ValueError, TypeError, IndexError):
        result["autocomplete_error"] = "unavailable"

    api_key = os.getenv("YOUTUBE_DATA_API_KEY") or os.getenv("YOUTUBE_API_KEY")
    if api_key:
        try:
            response = requests.get(
                SEARCH_URL,
                params={
                    "part": "snippet", "type": "video", "q": keyword,
                    "maxResults": min(max(int(max_competitors), 1), 10),
                    "order": "relevance", "key": api_key,
                },
                timeout=12,
            )
            response.raise_for_status()
            items = response.json().get("items", [])
            ids = [item.get("id", {}).get("videoId") for item in items]
            ids = [value for value in ids if value]
            stats = {}
            if ids:
                detail = requests.get(
                    VIDEO_URL, params={"part": "statistics,contentDetails", "id": ",".join(ids), "key": api_key},
                    timeout=12,
                )
                detail.raise_for_status()
                stats = {v["id"]: v for v in detail.json().get("items", [])}
            for item in items:
                video_id = item.get("id", {}).get("videoId")
                snippet = item.get("snippet", {})
                stat = stats.get(video_id, {}).get("statistics", {})
                result["competitors"].append({
                    "video_id": video_id,
                    "title": snippet.get("title", ""),
                    "channel_title": snippet.get("channelTitle", ""),
                    "published_at": snippet.get("publishedAt", ""),
                    "view_count": int(stat.get("viewCount", 0) or 0),
                })
            result["source"] = "youtube_autocomplete+data_api"
        except (requests.RequestException, ValueError, TypeError):
            result["data_api_error"] = "unavailable_or_quota_limited"

    cache.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
