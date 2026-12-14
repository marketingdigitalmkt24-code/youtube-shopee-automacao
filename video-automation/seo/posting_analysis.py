#!/usr/bin/env python3
"""Análise diária (GitHub Actions): quantos vídeos por dia trazem mais visualizações.

1. Lê os vídeos públicos do canal (Data API, OAuth do próprio canal; ~10 unidades de cota).
2. Agrupa por dia de publicação (Brasília): Shorts, horizontais e visualizações.
3. Quando o dia completa MATURE_DAYS dias, congela as visualizações daquele dia
   ("views_d3") — todos os dias são comparados com a mesma idade.
4. Resume por quantidade de Shorts no dia (média de visualizações/dia) e grava os planos
   dos próximos dias em posting-experiment.json (daily_plan.py escolhe a quantidade).
5. Escreve RELATORIO-QUANTIDADE-shopee.md (e o resumo do run do GitHub).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "affiliate"))
sys.path.insert(0, str(ROOT / "seo"))

import daily_plan  # noqa: E402

TZ = ZoneInfo("America/Sao_Paulo")
MATURE_DAYS = 3        # mede o dia quando ele tem 3 dias
LATEST_FIRST_MEASURE = 6  # depois disso o dia ficou velho demais para comparar (não mede)


def iso_seconds(value: str) -> int:
    match = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if not match:
        return 0
    d, h, m, s = (int(part or 0) for part in match.groups())
    return d * 86400 + h * 3600 + m * 60 + s


def is_short(video: dict) -> bool:
    # Todo Short do canal leva "#shorts" no título; o horizontal também pode ter < 60 s.
    title = str(video.get("snippet", {}).get("title", "")).lower()
    return "#shorts" in title


def group_by_day(videos: list[dict]) -> dict[str, dict]:
    days: dict[str, dict] = {}
    for video in videos:
        if video.get("status", {}).get("privacyStatus") != "public":
            continue
        try:
            published = datetime.fromisoformat(video["snippet"]["publishedAt"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        day = published.astimezone(TZ).date().isoformat()
        row = days.setdefault(day, {"shorts": 0, "horizontals": 0, "views": 0, "short_views": 0})
        views = int(video.get("statistics", {}).get("viewCount", 0) or 0)
        row["views"] += views
        if is_short(video):
            row["shorts"] += 1
            row["short_views"] += views
        else:
            row["horizontals"] += 1
    return days


def update_experiment(experiment: dict, videos: list[dict], today: str) -> dict:
    """Função pura (testável): congela os dias maduros e grava os próximos planos."""
    grouped = group_by_day(videos)
    today_date = Date.fromisoformat(today)
    for day, row in grouped.items():
        age = (today_date - Date.fromisoformat(day)).days
        saved = experiment["days"].setdefault(day, {})
        saved.update({"shorts": row["shorts"], "horizontals": row["horizontals"], "views_now": row["views"],
                      "planned": daily_plan.plan_for(day, experiment)["count"]})
        if "views_d3" not in saved and MATURE_DAYS <= age <= LATEST_FIRST_MEASURE:
            saved["views_d3"] = row["views"]
            saved["short_views_d3"] = row["short_views"]
            saved["measured_on"] = today
            saved["age_when_measured"] = age
            saved["views_per_video_d3"] = round(row["views"] / max(1, row["shorts"] + row["horizontals"]), 1)
    written = daily_plan.ensure_plans(experiment, today, days_ahead=2)
    stats = daily_plan.arm_stats(experiment)
    measured = {arm: row for arm, row in stats.items() if row["days"]}
    best = max(measured, key=lambda arm: measured[arm]["mean"]) if measured else None
    experiment["summary"] = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "arms": {str(arm): row for arm, row in stats.items()},
        "best_count": best,
        "plans_written": written,
        "method": (f"visualizações de todos os vídeos do dia medidas com {MATURE_DAYS} dias; "
                   f"exploração ≥ {daily_plan.MIN_DAYS} dias por quantidade, depois "
                   f"{int((1 - daily_plan.EXPLORE_RATE) * 100)}% melhor quantidade / "
                   f"{int(daily_plan.EXPLORE_RATE * 100)}% teste; nunca repete a do dia anterior"),
    }
    return experiment


TRAFFIC_NAMES = {
    "YT_SEARCH": "Busca do YouTube", "SHORTS": "Feed do Shorts", "SUBSCRIBER": "Inscritos",
    "RELATED_VIDEO": "Vídeos sugeridos", "EXT_URL": "Sites externos (Google, Facebook, vitrine)",
    "BROWSE": "Página inicial / navegação", "PLAYLIST": "Playlists", "YT_CHANNEL": "Página do canal",
    "NO_LINK_OTHER": "Direto / desconhecido", "NOTIFICATION": "Notificações", "HASHTAGS": "Hashtags",
    "YT_OTHER_PAGE": "Outras páginas do YouTube", "END_SCREEN": "Tela final",
}


def analytics_overview(token: str, today: str, days: int = 28) -> dict:
    """YouTube Analytics (escopo yt-analytics.readonly): views do canal por dia e origem do tráfego."""
    import requests

    end = (Date.fromisoformat(today) - timedelta(days=1)).isoformat()
    start = (Date.fromisoformat(today) - timedelta(days=days)).isoformat()
    base = {"ids": "channel==MINE", "startDate": start, "endDate": end}

    def report(**params) -> list[list]:
        response = requests.get("https://youtubeanalytics.googleapis.com/v2/reports", timeout=30,
                                headers={"Authorization": f"Bearer {token}"}, params={**base, **params})
        if response.status_code >= 400:
            reason = response.text[:300].replace("\n", " ")
            hint = (" -> ative a 'YouTube Analytics API' no Google Cloud do OAuth"
                    if "accessNotConfigured" in reason or "SERVICE_DISABLED" in reason else "")
            raise RuntimeError(f"HTTP {response.status_code}: {reason}{hint}")
        return response.json().get("rows") or []

    daily = report(metrics="views,estimatedMinutesWatched,subscribersGained", dimensions="day", sort="day")
    traffic = report(metrics="views", dimensions="insightTrafficSourceType", sort="-views")
    total = sum(int(row[1]) for row in traffic) or 1
    try:  # prioridade 1 do canal: quanto vem de quem ainda não é inscrito
        audience = report(metrics="views,estimatedMinutesWatched", dimensions="subscribedStatus")
    except RuntimeError as error:
        print(f"YOUTUBE_ANALYTICS_AUDIENCE_SKIPPED: {str(error)[:160]}")
        audience = []
    return {
        "audience": audience_split(audience),
        "period": f"{start} a {end}",
        "daily": {row[0]: {"views": int(row[1]), "minutes": int(row[2]), "subscribers": int(row[3])} for row in daily},
        "traffic": [{"source": row[0], "name": TRAFFIC_NAMES.get(row[0], row[0]), "views": int(row[1]),
                     "share": round(100 * int(row[1]) / total, 1)} for row in traffic],
    }


NEW_AUDIENCE_GOALS = (70, 80, 90)   # metas internas progressivas (% de views de não inscritos)


def audience_split(rows: list[list]) -> dict:
    """Linhas [subscribedStatus, views, minutos] -> views de inscritos x não inscritos."""
    data = {str(row[0]): {"views": int(row[1]), "minutes": int(row[2])} for row in rows if len(row) >= 3}
    new = data.get("UNSUBSCRIBED", {"views": 0, "minutes": 0})
    old = data.get("SUBSCRIBED", {"views": 0, "minutes": 0})
    total = new["views"] + old["views"]
    if not total:
        return {}
    share = round(100 * new["views"] / total, 1)
    goal = next((g for g in NEW_AUDIENCE_GOALS if share < g), None)
    return {"non_subscriber_views": new["views"], "subscriber_views": old["views"],
            "non_subscriber_minutes": new["minutes"], "subscriber_minutes": old["minutes"],
            "non_subscriber_share": share, "next_goal": goal}


def report_markdown(experiment: dict, today: str) -> str:
    summary = experiment.get("summary", {})
    lines = ["# Experimento de quantidade de posts por dia — Achadinhos Shopee", "",
             f"Atualizado em {summary.get('updated_at', '')}. Método: {summary.get('method', '')}.", ""]
    best = summary.get("best_count")
    lines += [f"**Melhor quantidade até agora: {best} Shorts por dia.**" if best else
              "**Ainda sem dias medidos (cada dia é medido quando completa 3 dias).**", ""]
    lines += ["## Visualizações por quantidade", "", "| Shorts/dia | Dias medidos | Média de views do dia (com 3 dias) |",
              "|---|---|---|"]
    for arm, row in sorted(summary.get("arms", {}).items(), key=lambda kv: int(kv[0])):
        lines.append(f"| {arm} | {row['days']} | {row['mean'] if row['mean'] is not None else '—'} |")
    lines += ["", "## Próximos dias", "", "| Data | Horários | Motivo |", "|---|---|---|"]
    for offset in range(3):
        day = (Date.fromisoformat(today) + timedelta(days=offset)).isoformat()
        plan = daily_plan.plan_for(day, experiment)
        times = ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00", "18:30", "20:00", "21:30"]
        lines.append(f"| {day} | {plan['count']}: {', '.join(times[s - 1] for s in plan['slots'])} | "
                     f"{plan.get('reason', '')} |")
    lines += ["", "## Últimos dias", "", "| Data | Planejado | Shorts | Horizontais | Views agora | Views com 3 dias |",
              "|---|---|---|---|---|---|"]
    for day in sorted(experiment.get("days", {}), reverse=True)[:21]:
        row = experiment["days"][day]
        lines.append(f"| {day} | {row.get('planned', '')} | {row.get('shorts', '')} | {row.get('horizontals', '')} | "
                     f"{row.get('views_now', '')} | {row.get('views_d3', '—')} |")
    analytics = experiment.get("analytics") or {}
    audience = analytics.get("audience") or {}
    if audience:
        goal = (f"próxima meta interna: {audience['next_goal']}%" if audience.get("next_goal")
                else "acima de todas as metas internas (70/80/90%)")
        lines += ["", f"## Público novo (YouTube Analytics, {analytics['period']})", "",
                  "| Quem assistiu | Views | Minutos assistidos |", "|---|---|---|",
                  f"| Não inscritos | {audience['non_subscriber_views']} | {audience['non_subscriber_minutes']} |",
                  f"| Inscritos | {audience['subscriber_views']} | {audience['subscriber_minutes']} |", "",
                  f"**{audience['non_subscriber_share']}% das views vêm de quem não é inscrito** ({goal}; "
                  "metas são referência interna, não garantia)."]
    if analytics.get("traffic"):
        lines += ["", f"## De onde vêm as visualizações (YouTube Analytics, {analytics['period']})", "",
                  "| Origem | Views | % |", "|---|---|---|"]
        lines += [f"| {row['name']} | {row['views']} | {row['share']}% |" for row in analytics["traffic"][:10]]
    if analytics.get("daily"):
        lines += ["", "## Canal por dia (todas as visualizações do canal)", "",
                  "| Data | Views | Minutos assistidos | Inscritos ganhos |", "|---|---|---|---|"]
        for day in sorted(analytics["daily"], reverse=True)[:14]:
            row = analytics["daily"][day]
            lines.append(f"| {day} | {row['views']} | {row['minutes']} | {row['subscribers']} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    from seo_performance_review import access_token, fetch_videos

    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=ROOT / "monitor" / "channel.json")
    parser.add_argument("--today", default=datetime.now(TZ).date().isoformat())
    args = parser.parse_args(argv)
    config = json.loads(args.config.read_text(encoding="utf-8"))
    token = access_token(config["refresh_token_env"])
    try:
        videos = fetch_videos(token, config["channel_id"], limit=400)
    except Exception as error:  # cota do YouTube esgotada: mantém medições e garante os planos
        print(f"POSTING_ANALYSIS_NO_VIDEOS: {str(error)[:200]}")
        videos = []
    experiment = update_experiment(daily_plan.load_experiment(), videos, args.today)
    try:
        experiment["analytics"] = analytics_overview(token, args.today)
        print(f"YOUTUBE_ANALYTICS_OK: {len(experiment['analytics']['daily'])} dias, "
              f"{len(experiment['analytics']['traffic'])} origens de tráfego | "
              f"não inscritos={experiment['analytics'].get('audience', {}).get('non_subscriber_share')}%")
    except Exception as error:  # escopo yt-analytics.readonly ausente ou API desligada
        print(f"YOUTUBE_ANALYTICS_SKIPPED: {str(error)[:200]}")
    daily_plan.EXPERIMENT_PATH.write_text(json.dumps(experiment, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                          encoding="utf-8")
    report = report_markdown(experiment, args.today)
    (ROOT / "seo" / "RELATORIO-QUANTIDADE-shopee.md").write_text(report, encoding="utf-8")
    print(f"POSTING_ANALYSIS_OK: {len(videos)} vídeos | melhor={experiment['summary']['best_count']} | "
          f"planos novos={experiment['summary']['plans_written']}")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
