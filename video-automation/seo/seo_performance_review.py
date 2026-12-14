#!/usr/bin/env python3
"""Revisão semanal de SEO (YouTube Agent Skill): aprende com o desempenho real do canal.

Lê os vídeos públicos do próprio canal (escopo youtube.readonly já autorizado),
calcula visualizações por dia, descobre quais termos e ganchos de título performam
melhor e grava:
  video-automation/seo/learnings-<canal>.json   (usado pelos geradores)
  video-automation/seo/RELATORIO-SEO-<canal>.md (leitura humana)

Uso: python video-automation/seo/seo_performance_review.py --channel shopee
"""
from __future__ import annotations

import argparse
import re
import json
import math
import os
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "affiliate"))
from youtube_agent_research import (TITLE_VISIBLE, profile, terms, viral_product_phrase,  # noqa: E402
                                    viral_shorts, youtube_getter)

API = "https://www.googleapis.com/youtube/v3"
MIN_AGE_DAYS = 1.0
BREAKOUT_RATIO = 2.0        # ≥ 2x a mediana de views/dia = candidato a desempenho elevado
BREAKOUT_MIN_VPD = 1.0      # piso: com mediana < 0,5, "2x" seria qualquer vídeo com 1 view


def title_category(title: str) -> str:
    """Categoria do título do canal ("Produto da Shopee: gancho | categoria #shorts")."""
    parts = re.sub(r"(?i)#shorts", "", str(title or "")).rsplit("|", 1)
    return parts[1].strip().lower() if len(parts) == 2 else ""


def title_format(title: str) -> str:
    return "short" if "#shorts" in str(title or "").lower() else "horizontal"


def access_token(refresh_env: str) -> str:
    response = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YOUTUBE_CLIENT_ID"],
        "client_secret": os.environ["YOUTUBE_CLIENT_SECRET"],
        "refresh_token": os.environ[refresh_env],
        "grant_type": "refresh_token",
    }, timeout=20)
    response.raise_for_status()
    return response.json()["access_token"]


def fetch_videos(token: str, channel_id: str, limit: int = 200) -> list[dict]:
    headers = {"Authorization": f"Bearer {token}"}
    channel = requests.get(f"{API}/channels", params={"part": "contentDetails", "id": channel_id},
                           headers=headers, timeout=20)
    channel.raise_for_status()
    items = channel.json().get("items", [])
    if not items:
        raise RuntimeError(f"Canal {channel_id} não encontrado com esta credencial.")
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], None
    while len(ids) < limit:
        params = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
        if page:
            params["pageToken"] = page
        response = requests.get(f"{API}/playlistItems", params=params, headers=headers, timeout=20)
        response.raise_for_status()
        data = response.json()
        ids += [i["contentDetails"]["videoId"] for i in data.get("items", [])]
        page = data.get("nextPageToken")
        if not page:
            break
    videos = []
    for start in range(0, len(ids), 50):
        response = requests.get(f"{API}/videos", params={
            "part": "snippet,statistics,status,contentDetails", "id": ",".join(ids[start:start + 50])},
            headers=headers, timeout=20)
        response.raise_for_status()
        videos += response.json().get("items", [])
    return videos


def summarize(videos: list[dict], channel: str, now: datetime | None = None) -> dict:
    """Função pura (testável): transforma estatísticas em aprendizados."""
    now = now or datetime.now(timezone.utc)
    rows = []
    for video in videos:
        if video.get("status", {}).get("privacyStatus") != "public":
            continue
        snippet, stats = video.get("snippet", {}), video.get("statistics", {})
        try:
            published = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        age = (now - published).total_seconds() / 86400
        if age < MIN_AGE_DAYS:
            continue
        views = int(stats.get("viewCount", 0) or 0)
        likes = int(stats.get("likeCount", 0) or 0)
        comments = int(stats.get("commentCount", 0) or 0)
        rows.append({
            "id": video.get("id"), "title": snippet.get("title", ""),
            "tags": snippet.get("tags", []) or [], "views": views,
            "views_per_day": round(views / max(age, 1.0), 3),
            "engagement": round((likes + comments) / max(views, 1), 4),
            "age_days": round(age, 1),
            "category": title_category(snippet.get("title", "")),
            "format": title_format(snippet.get("title", "")),
        })
    result = {"channel": channel, "generated_at": now.isoformat(timespec="seconds"),
              "videos_analyzed": len(rows), "boost_terms": {}, "weak_terms": {},
              "hook_scores": {}, "top_videos": [], "low_videos": [], "recommendations": []}
    if not rows:
        result["recommendations"].append("Ainda não há vídeos públicos com mais de 1 dia para analisar.")
        return result

    vpd = [r["views_per_day"] for r in rows]
    baseline = max(statistics.mean(vpd), 0.01)
    result["median_views_per_day"] = round(statistics.median(vpd), 3)
    result["mean_views_per_day"] = round(baseline, 3)

    by_term: dict[str, list[float]] = {}
    for r in rows:
        for t in set(terms(r["title"] + " " + " ".join(r["tags"]))):
            by_term.setdefault(t, []).append(r["views_per_day"])
    min_videos = 2 if len(rows) < 20 else 3
    lifts = {}
    for t, values in by_term.items():
        if len(values) < min_videos or len(values) == len(rows):
            continue
        lift = math.log2(max(statistics.mean(values), 0.01) / baseline)
        # Peso conservador: amostras pequenas puxam o peso para zero.
        lifts[t] = round(max(-1.0, min(1.5, lift)) * min(1.0, len(values) / 6), 3)
    result["boost_terms"] = dict(sorted(((t, w) for t, w in lifts.items() if w >= 0.15),
                                        key=lambda kv: -kv[1])[:40])
    result["weak_terms"] = dict(sorted(((t, w) for t, w in lifts.items() if w <= -0.3),
                                       key=lambda kv: kv[1])[:20])

    for hook in profile(channel)["hooks"]:
        hits = [r["views_per_day"] for r in rows if hook.lower() in r["title"].lower()]
        if hits:
            result["hook_scores"][hook] = {"videos": len(hits),
                                           "views_per_day": round(statistics.mean(hits), 3)}

    # Ganchos dos Shorts/Reels (2 primeiros segundos): medidos pelo título do Short.
    result["short_hook_scores"] = {}
    for hook in profile(channel).get("short_hooks", []):
        hits = [r["views_per_day"] for r in rows if hook.lower() in r["title"].lower()]
        if hits:
            result["short_hook_scores"][hook] = {"videos": len(hits),
                                                 "views_per_day": round(statistics.mean(hits), 3)}

    # Categorias (sufixo "| categoria" do título): mesma conta conservadora dos termos.
    by_category: dict[str, list[float]] = {}
    for r in rows:
        if r["category"]:
            by_category.setdefault(r["category"], []).append(r["views_per_day"])
    result["category_scores"] = {
        cat: {"videos": len(values), "views_per_day": round(statistics.mean(values), 3),
              "lift": round(max(-1.0, min(1.5, math.log2(max(statistics.mean(values), 0.01) / baseline)))
                            * min(1.0, len(values) / 6), 3)}
        for cat, values in sorted(by_category.items(), key=lambda kv: -statistics.mean(kv[1]))}

    # Detecção de vídeos fora da curva (≥ 2x a mediana, com piso): o que eles têm em comum?
    threshold = max(BREAKOUT_RATIO * result["median_views_per_day"], BREAKOUT_MIN_VPD)
    median = max(result["median_views_per_day"], 0.01)
    breakouts = sorted((r for r in rows if r["views_per_day"] >= threshold), key=lambda r: -r["views_per_day"])
    hooks = profile(channel)["hooks"] + profile(channel).get("short_hooks", [])
    result["breakout_threshold"] = round(threshold, 3)
    result["breakout_videos"] = [{
        "id": r["id"], "title": r["title"], "views": r["views"], "views_per_day": r["views_per_day"],
        "x_median": round(r["views_per_day"] / median, 1), "category": r["category"], "format": r["format"],
        "hook": next((h for h in hooks if h.lower() in r["title"].lower()), ""),
    } for r in breakouts[:20]]
    if breakouts:
        share = {}
        for r in breakouts:
            share[r["category"] or "sem categoria"] = share.get(r["category"] or "sem categoria", 0) + 1
        result["breakout_categories"] = dict(sorted(share.items(), key=lambda kv: -kv[1]))
        shorts_share = round(100 * sum(1 for r in breakouts if r["format"] == "short") / len(breakouts))
        result["breakout_short_share"] = shorts_share

    ordered = sorted(rows, key=lambda r: -r["views_per_day"])
    keep = ("id", "title", "views", "views_per_day", "engagement")
    result["top_videos"] = [{k: r[k] for k in keep} for r in ordered[:10]]
    result["low_videos"] = [{k: r[k] for k in keep} for r in ordered[-10:][::-1]]

    short = [r["views_per_day"] for r in rows if len(r["title"]) <= TITLE_VISIBLE]
    long_ = [r["views_per_day"] for r in rows if len(r["title"]) > TITLE_VISIBLE]
    recs = result["recommendations"]
    if short and long_ and len(short) >= 3 and len(long_) >= 3:
        better = "curtos (≤70)" if statistics.mean(short) >= statistics.mean(long_) else "longos (>70)"
        recs.append(f"Títulos {better} estão trazendo mais visualizações por dia.")
    if result["boost_terms"]:
        recs.append("Termos que puxam audiência (priorizados nas tags e na escolha de buscas): "
                    + ", ".join(list(result["boost_terms"])[:10]) + ".")
    if result["weak_terms"]:
        recs.append("Termos abaixo da média (perdem prioridade): "
                    + ", ".join(list(result["weak_terms"])[:8]) + ".")
    scored_hooks = {h: s for h, s in result["hook_scores"].items() if s["videos"] >= 3}
    if scored_hooks:
        best = max(scored_hooks, key=lambda h: scored_hooks[h]["views_per_day"])
        recs.append(f"Gancho de título com melhor resultado: “{best}”.")
    if breakouts:
        top = ", ".join(f"{cat} ({n})" for cat, n in list(result["breakout_categories"].items())[:4])
        recs.append(f"{len(breakouts)} vídeos fora da curva (≥ {result['breakout_threshold']} views/dia, "
                    f"{BREAKOUT_RATIO:g}x a mediana); categorias: {top}; {result['breakout_short_share']}% são Shorts.")
    strong = [c for c, v in result["category_scores"].items() if v["videos"] >= 3 and v["lift"] >= 0.3]
    weak_cats = [c for c, v in result["category_scores"].items() if v["videos"] >= 3 and v["lift"] <= -0.5]
    if strong:
        recs.append("Categorias acima da média: " + ", ".join(strong[:5]) + ".")
    if weak_cats:
        recs.append("Categorias abaixo da média: " + ", ".join(weak_cats[:5]) + ".")
    zero = sum(1 for r in rows if r["views"] == 0)
    if zero >= max(3, len(rows) // 3):
        recs.append(f"{zero} vídeos estão sem visualizações: revise se as palavras-chave têm busca "
                    "real e se as thumbnails estão chamativas.")
    return result


def report_markdown(data: dict) -> str:
    lines = [f"# Relatório de SEO — {data['channel']}", "",
             f"Gerado em {data['generated_at']} · {data['videos_analyzed']} vídeos públicos analisados", ""]
    if data.get("mean_views_per_day") is not None:
        lines += [f"- Média: {data['mean_views_per_day']} visualizações/dia por vídeo "
                  f"(mediana {data.get('median_views_per_day')})", ""]
    lines += ["## Recomendações aplicadas automaticamente", ""]
    lines += [f"- {r}" for r in data["recommendations"]] or ["- Nenhuma ainda."]
    viral = data.get("viral_references") or []
    if viral:
        lines += ["", "## Shorts virais do nicho (últimos 7 dias, referência de tema e título)", "",
                  "| Short | Canal | Views/hora | Produto extraído |", "|---|---|---|---|"]
        lines += [f"| [{v['title']}](https://youtu.be/{v['video_id']}) | {v.get('channel_title', '')} | "
                  f"{v.get('views_per_hour')} | {v.get('product') or '—'} |" for v in viral]
    breakouts = data.get("breakout_videos") or []
    if breakouts:
        lines += ["", f"## Vídeos fora da curva (≥ {data.get('breakout_threshold')} views/dia)", "",
                  "| Vídeo | Views/dia | x mediana | Categoria | Formato | Gancho |", "|---|---|---|---|---|---|"]
        lines += [f"| [{v['title']}](https://youtu.be/{v['id']}) | {v['views_per_day']} | {v['x_median']} | "
                  f"{v['category'] or '—'} | {v['format']} | {v['hook'] or '—'} |" for v in breakouts]
    cats = data.get("category_scores") or {}
    if cats:
        lines += ["", "## Desempenho por categoria", "", "| Categoria | Vídeos | Views/dia (média) | Peso |",
                  "|---|---|---|---|"]
        lines += [f"| {c} | {v['videos']} | {v['views_per_day']} | {v['lift']} |" for c, v in cats.items()]
    for key, label in (("top_videos", "Melhores vídeos"), ("low_videos", "Vídeos com menor alcance")):
        lines += ["", f"## {label}", "", "| Vídeo | Views | Views/dia |", "|---|---|---|"]
        lines += [f"| [{v['title']}](https://youtu.be/{v['id']}) | {v['views']} | {v['views_per_day']} |"
                  for v in data[key]]
    return "\n".join(lines) + "\n"


def _seconds(iso_duration: str) -> int:
    match = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(iso_duration or ""))
    if not match:
        return 0
    hours, minutes, seconds = (int(value or 0) for value in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def print_diagnostics(videos: list[dict]) -> None:
    """Uma linha por vídeo: privacidade, idade, formato e visualizações (para o log do Actions)."""
    from collections import Counter

    privacy = Counter(v.get("status", {}).get("privacyStatus", "?") for v in videos)
    print(f"SEO_DIAG_TOTAL: {len(videos)} vídeos | privacidade={dict(privacy)}")
    totals: dict[str, list[int]] = {"short": [], "horizontal": []}
    for video in sorted(videos, key=lambda v: v.get("snippet", {}).get("publishedAt", ""), reverse=True):
        snippet, stats, status = video.get("snippet", {}), video.get("statistics", {}), video.get("status", {})
        seconds = _seconds(video.get("contentDetails", {}).get("duration", ""))
        # Nossos Shorts levam "#shorts" no título; um vídeo 16:9 curto continua horizontal.
        kind = "short" if "#shorts" in snippet.get("title", "").lower() else "horizontal"
        views = int(stats.get("viewCount", 0) or 0)
        if status.get("privacyStatus") == "public":
            totals[kind].append(views)
        print(
            f"SEO_DIAG_VIDEO: {snippet.get('publishedAt', '?')} | {status.get('privacyStatus', '?')} | "
            f"upload={status.get('uploadStatus', '?')} | {kind} {seconds}s | views={views} | "
            f"{video.get('id')} | {snippet.get('title', '')[:70]}"
        )
    for kind, values in totals.items():
        if values:
            print(f"SEO_DIAG_{kind.upper()}: {len(values)} públicos | média={sum(values) / len(values):.1f} | máx={max(values)}")


def viral_references(token: str, channel: str, channel_id: str, limit: int = 15) -> list[dict]:
    """Radar viral da YouTube Agent Skill para o relatório (só metadados; falha não derruba)."""
    if "viral_queries" not in profile(channel):
        return []
    try:
        shorts = viral_shorts(channel, youtube_getter(token=token), exclude_channel_id=channel_id)
    except Exception as error:
        print(f"VIRAL_RADAR_UNAVAILABLE: {str(error)[:160]}")
        return []
    keep = ("video_id", "title", "channel_title", "views", "views_per_hour")
    return [{**{k: row.get(k) for k in keep}, "product": viral_product_phrase(row.get("title", ""), channel)}
            for row in shorts[:limit]]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "monitor" / "channel.json")
    args = parser.parse_args(argv)
    config = json.loads(args.config.read_text(encoding="utf-8"))
    token = access_token(config["refresh_token_env"])
    videos = fetch_videos(token, config["channel_id"])
    print_diagnostics(videos)
    data = summarize(videos, args.channel)
    data["viral_references"] = viral_references(token, args.channel, config["channel_id"])
    out = ROOT / "seo"
    out.mkdir(exist_ok=True)
    (out / f"learnings-{args.channel}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / f"RELATORIO-SEO-{args.channel}.md").write_text(report_markdown(data), encoding="utf-8")
    print(f"SEO_REVIEW_OK: {data['videos_analyzed']} vídeos | "
          f"boost={len(data['boost_terms'])} | weak={len(data['weak_terms'])}")
    for rec in data["recommendations"]:
        print(f"SEO_RECOMMENDATION: {rec}")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report_markdown(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
