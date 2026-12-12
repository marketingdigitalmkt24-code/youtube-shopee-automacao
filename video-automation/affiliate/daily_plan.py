#!/usr/bin/env python3
"""Agenda variável: quantos horários publicar em cada dia (experimento de quantidade).

Cada dia publica uma quantidade diferente de horários (5 a 10 Shorts; o vídeo horizontal
sai nos horários ímpares que estiverem ativos), espalhados ao longo do dia. A quantidade
é escolhida por um experimento simples ("multi-armed bandit"):

1. exploração: cada quantidade roda pelo menos MIN_DAYS dias;
2. depois, na maioria dos dias usa a quantidade com mais visualizações por dia e, em
   EXPLORE_RATE dos dias, testa outra (o canal muda, o resultado também);
3. nunca repete a quantidade do dia anterior (para não ficar repetitivo).

As visualizações de cada dia são medidas por video-automation/seo/posting_analysis.py
(GitHub Actions, diário) e gravadas em video-automation/seo/posting-experiment.json,
junto com os planos já decididos (um plano gravado nunca muda). Datas antes de
EXPERIMENT_START seguem a agenda cheia (10 horários). Slot 11 (testes) sempre ativo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
from datetime import date as Date, timedelta
from pathlib import Path

ARMS = (5, 6, 7, 8, 9, 10)
MIN_DAYS = 3
EXPLORE_RATE = 0.2
TOTAL_SLOTS = 10
EXPERIMENT_START = "2026-12-13"
EXPERIMENT_PATH = Path(os.getenv(
    "SHOPEE_POSTING_EXPERIMENT",
    str(Path(__file__).resolve().parents[1] / "seo" / "posting-experiment.json")))


def load_experiment(path: Path | None = None) -> dict:
    path = path or EXPERIMENT_PATH
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("plans", {})
    data.setdefault("days", {})
    return data


def _rng(day: str, salt: str = "") -> random.Random:
    return random.Random(int(hashlib.sha256(f"shopee|{day}|{salt}".encode()).hexdigest()[:12], 16))


def arm_stats(experiment: dict) -> dict[int, dict]:
    """Visualizações por dia (medidas com o dia já "maduro") agrupadas pela quantidade publicada."""
    stats = {arm: {"days": 0, "views": 0.0} for arm in ARMS}
    for row in experiment.get("days", {}).values():
        count, views = row.get("shorts"), row.get("views_d3")
        if count in stats and isinstance(views, (int, float)):
            stats[count]["days"] += 1
            stats[count]["views"] += float(views)
    for row in stats.values():
        row["mean"] = round(row["views"] / row["days"], 1) if row["days"] else None
    return stats


def choose_count(experiment: dict, day: str, previous: int | None) -> tuple[int, str]:
    rng = _rng(day, "count")
    candidates = [arm for arm in ARMS if arm != previous]
    stats = arm_stats(experiment)
    # A medição chega 3 dias depois: na exploração conta também os dias já planejados.
    planned = {arm: 0 for arm in ARMS}
    for other_day, plan in experiment.get("plans", {}).items():
        if other_day < day and plan.get("count") in planned:
            planned[plan["count"]] += 1
    tries = {arm: max(stats[arm]["days"], planned[arm]) for arm in ARMS}
    if min(stats[arm]["days"] for arm in candidates) < MIN_DAYS:
        fewest = min(tries[arm] for arm in candidates)
        if fewest < MIN_DAYS:
            pool = [arm for arm in candidates if tries[arm] == fewest]
            return rng.choice(pool), f"exploração ({fewest}/{MIN_DAYS} dias desta quantidade)"
        # todas já planejadas o suficiente, mas medições ainda chegando: usa a melhor medida até agora
        measured = [arm for arm in candidates if stats[arm]["days"]]
        if not measured:
            return rng.choice(candidates), "aguardando medições"
    if rng.random() < EXPLORE_RATE:
        return rng.choice(candidates), "teste periódico de outra quantidade"
    best = max(candidates, key=lambda arm: (stats[arm]["mean"] or 0, -arm))
    return best, f"melhor média de visualizações/dia ({stats[best]['mean']})"


def spread_slots(count: int, day: str) -> list[int]:
    """`count` horários espalhados no dia (08:00–21:30), com deslocamento diferente por data."""
    count = max(1, min(TOTAL_SLOTS, int(count)))
    step = TOTAL_SLOTS / count
    offset = _rng(day, "slots").random() * step
    chosen: list[int] = []
    for index in range(count):
        position = int(offset + index * step) % TOTAL_SLOTS
        while position in chosen:
            position = (position + 1) % TOTAL_SLOTS
        chosen.append(position)
    return sorted(position + 1 for position in chosen)


def plan_for(day: str, experiment: dict | None = None, _depth: int = 0) -> dict:
    """Plano do dia: gravado no experimento ou calculado de forma determinística."""
    experiment = experiment if experiment is not None else load_experiment()
    stored = experiment.get("plans", {}).get(day)
    if stored and stored.get("slots"):
        return stored
    if day < EXPERIMENT_START:
        return {"count": TOTAL_SLOTS, "slots": list(range(1, TOTAL_SLOTS + 1)), "reason": "agenda cheia"}
    previous_day = (Date.fromisoformat(day) - timedelta(days=1)).isoformat()
    previous = plan_for(previous_day, experiment, _depth + 1)["count"] if _depth < 7 else None
    count, reason = choose_count(experiment, day, previous)
    return {"count": count, "slots": spread_slots(count, day), "reason": reason}


def horizontal_slots(day: str, experiment: dict | None = None) -> list[int]:
    """Vídeo horizontal em horários alternados do plano (1º, 3º, 5º... horário ativo).

    Na agenda cheia isso dá 1,3,5,7,9 (08:00, 11:00, 14:00, 17:00, 20:00)."""
    return plan_for(day, experiment)["slots"][::2]


def slot_active(day: str, slot: int, experiment: dict | None = None) -> bool:
    if int(slot) == 11:
        return True
    return int(slot) in plan_for(day, experiment)["slots"]


def ensure_plans(experiment: dict, today: str, days_ahead: int = 2) -> list[str]:
    """Grava os planos de hoje e dos próximos dias (planos gravados não mudam)."""
    written = []
    for offset in range(days_ahead + 1):
        day = (Date.fromisoformat(today) + timedelta(days=offset)).isoformat()
        if day < EXPERIMENT_START or day in experiment["plans"]:
            continue
        experiment["plans"][day] = plan_for(day, experiment)
        written.append(day)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--slot", type=int)
    args = parser.parse_args(argv)
    plan = plan_for(args.date)
    if args.slot is not None:
        active = slot_active(args.date, args.slot)
        print(f"DAILY_PLAN: {args.date} count={plan['count']} slots={plan['slots']} "
              f"slot={args.slot} active={active} ({plan.get('reason', '')})")
        return 0 if active else 3
    print(json.dumps(plan, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
