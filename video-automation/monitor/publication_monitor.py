#!/usr/bin/env python3
"""Monitor de publicação e recuperação automática (somente biblioteca padrão).

Uso no GitHub Actions:

  python video-automation/monitor/publication_monitor.py slot-status --date 2026-12-01 --slot 3
  python video-automation/monitor/publication_monitor.py watchdog

A configuração do canal fica em video-automation/monitor/channel.json. O monitor:

* calcula os horários de São Paulo que já deveriam ter sido publicados;
* confere o ledger privado (GitHub Releases) para saber se o horário já tem vídeo;
* confirma no YouTube (videos.list, 1 unidade de cota) canal, visibilidade e processamento;
* redispara o workflow publicador quando é seguro (nada em execução, limite de tentativas);
* abre/atualiza uma issue quando é preciso intervenção humana (OAuth, tentativas esgotadas).

Nenhum valor de secret é impresso.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API = "https://api.github.com"
HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "channel.json"


# --------------------------------------------------------------------------- config

@dataclass
class ChannelConfig:
    name: str
    channel_id: str
    timezone: str
    publish_times: list[str]
    publisher_workflow: str
    ledger_repository: str  # "" = o próprio repositório
    ledger_tag: str  # ex.: "youtube-affiliate-shopee-{month}"
    ledger_slot_regex: str  # ex.: "^{date}-slot-{slot02}-"
    ledger_token_env: str = "GITHUB_TOKEN"
    refresh_token_env: str = "YOUTUBE_REFRESH_TOKEN"
    dispatch_inputs: dict = field(default_factory=dict)
    test_dispatch_inputs: dict = field(default_factory=dict)
    grace_minutes: int = 25
    max_late_minutes: int = 240
    max_attempts: int = 3

    @classmethod
    def load(cls, path: Path) -> "ChannelConfig":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(**data)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def slot_times(self) -> list[tuple[int, int, int]]:
        result = []
        for index, value in enumerate(self.publish_times, start=1):
            hour, minute = (int(part) for part in value.split(":"))
            result.append((index, hour, minute))
        return result


# --------------------------------------------------------------------------- schedule

def planned_slots(day: str) -> set[int] | None:
    """Horários do plano diário (agenda variável); None = todos (plano indisponível)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "affiliate"))
        from daily_plan import plan_for
        return set(plan_for(day)["slots"])
    except Exception as error:  # nunca deixar o monitor parar por causa do plano
        print(f"DAILY_PLAN_UNAVAILABLE: {error}")
        return None


def due_slots(config: ChannelConfig, now: datetime) -> list[dict]:
    """Horários (hoje e ontem) que já passaram da carência e ainda estão na janela segura.

    Só entram os horários do plano do dia (agenda variável de quantidade)."""
    now_local = now.astimezone(config.tz)
    result = []
    for day in (now_local.date() - timedelta(days=1), now_local.date()):
        planned = planned_slots(day.isoformat())
        for slot, hour, minute in config.slot_times():
            if planned is not None and slot not in planned:
                continue
            scheduled = datetime(day.year, day.month, day.day, hour, minute, tzinfo=config.tz)
            late = (now_local - scheduled).total_seconds() / 60
            if late < 0:
                continue
            result.append({
                "date": day.isoformat(),
                "slot": slot,
                "time": f"{hour:02d}:{minute:02d}",
                "scheduled": scheduled,
                "late_minutes": int(late),
                "recoverable": config.grace_minutes <= late <= config.max_late_minutes,
                "today": day == now_local.date(),
            })
    return result


def next_slots(config: ChannelConfig, now: datetime, count: int = 3) -> list[str]:
    now_local = now.astimezone(config.tz)
    upcoming = []
    for offset in (0, 1):
        day = now_local.date() + timedelta(days=offset)
        planned = planned_slots(day.isoformat())
        for _slot, hour, minute in config.slot_times():
            if planned is not None and _slot not in planned:
                continue
            scheduled = datetime(day.year, day.month, day.day, hour, minute, tzinfo=config.tz)
            if scheduled > now_local:
                upcoming.append(scheduled.strftime("%d/%m %H:%M"))
    return upcoming[:count]


# --------------------------------------------------------------------------- GitHub

class GitHub:
    def __init__(self, token: str, repository: str):
        if not token or not repository:
            raise RuntimeError("Token e repositório do GitHub são obrigatórios para o monitor.")
        self.token = token
        self.repository = repository

    def request(self, method: str, path: str, payload=None, accept="application/vnd.github+json", raw=False):
        url = path if path.startswith("http") else f"{API}{path}"
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=40) as response:
                    body = response.read()
                    if raw:
                        return body
                    return json.loads(body) if body else {}
            except urllib.error.HTTPError as error:
                if error.code in (502, 503, 504) and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                detail = error.read().decode("utf-8", "replace")[:300]
                raise RuntimeError(f"GitHub {method} {url.split('?')[0]} -> HTTP {error.code}: {detail}") from None
            except urllib.error.URLError:
                if attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise

    def paged(self, path: str, key: str | None = None, limit_pages: int = 10):
        items = []
        separator = "&" if "?" in path else "?"
        for page in range(1, limit_pages + 1):
            batch = self.request("GET", f"{path}{separator}per_page=100&page={page}")
            batch = batch.get(key, []) if key else batch
            items.extend(batch)
            if len(batch) < 100:
                break
        return items


# --------------------------------------------------------------------------- ledger

def ledger_assets(config: ChannelConfig, gh_ledger: GitHub, day: str) -> list[dict]:
    tag = config.ledger_tag.format(month=day[:7])
    releases = [item for item in gh_ledger.paged(f"/repos/{gh_ledger.repository}/releases") if item.get("tag_name") == tag]
    assets = []
    for release in releases:
        assets.extend(gh_ledger.paged(f"/repos/{gh_ledger.repository}/releases/{release['id']}/assets"))
    return assets


def slot_pattern(config: ChannelConfig, day: str, slot: int) -> re.Pattern:
    return re.compile(config.ledger_slot_regex.format(date=re.escape(day), slot=slot, slot02=f"{slot:02d}"))


def slot_markers(config: ChannelConfig, assets: list[dict], day: str, slot: int) -> list[dict]:
    pattern = slot_pattern(config, day, slot)
    return [asset for asset in assets if pattern.search(asset.get("name", ""))]


def read_marker(gh_ledger: GitHub, asset: dict) -> dict:
    try:
        body = gh_ledger.request("GET", asset["url"], accept="application/octet-stream", raw=True)
        return json.loads(body.decode("utf-8"))
    except Exception as error:  # marcador ilegível não deve derrubar o monitor
        return {"error": str(error)[:200]}


# --------------------------------------------------------------------------- YouTube

def youtube_access_token(config: ChannelConfig) -> tuple[str | None, str]:
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh = os.getenv(config.refresh_token_env, "").strip()
    missing = [name for name, value in (("YOUTUBE_CLIENT_ID", client_id), ("YOUTUBE_CLIENT_SECRET", client_secret), (config.refresh_token_env, refresh)) if not value]
    if missing:
        return None, "secrets ausentes: " + ", ".join(missing)
    data = urllib.parse.urlencode({
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": refresh, "grant_type": "refresh_token",
    }).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=data), timeout=30) as response:
            token = json.loads(response.read()).get("access_token")
            return (token, "ok") if token else (None, "resposta OAuth sem access_token")
    except urllib.error.HTTPError as error:
        try:
            reason = json.loads(error.read()).get("error", f"HTTP {error.code}")
        except Exception:
            reason = f"HTTP {error.code}"
        return None, f"falha ao renovar token OAuth ({reason})"
    except urllib.error.URLError as error:
        return None, f"rede indisponível para OAuth ({error.reason})"


def youtube_video_status(access_token: str, video_ids: list[str]) -> dict[str, dict]:
    if not video_ids:
        return {}
    query = urllib.parse.urlencode({"part": "snippet,status", "id": ",".join(video_ids[:50])})
    req = urllib.request.Request(f"https://www.googleapis.com/youtube/v3/videos?{query}")
    req.add_header("Authorization", f"Bearer {access_token}")
    with urllib.request.urlopen(req, timeout=30) as response:
        items = json.loads(response.read()).get("items", [])
    return {
        item["id"]: {
            "channel_id": item.get("snippet", {}).get("channelId", ""),
            "title": item.get("snippet", {}).get("title", ""),
            "privacy": item.get("status", {}).get("privacyStatus", ""),
            "upload_status": item.get("status", {}).get("uploadStatus", ""),
            "failure": item.get("status", {}).get("failureReason") or item.get("status", {}).get("rejectionReason") or "",
        }
        for item in items
    }


# --------------------------------------------------------------------------- runs

def publisher_runs(config: ChannelConfig, gh: GitHub, since: datetime) -> list[dict]:
    created = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = f"/repos/{gh.repository}/actions/workflows/{config.publisher_workflow}/runs?created=%3E%3D{created}"
    return gh.paged(path, key="workflow_runs", limit_pages=3)


def runs_for_slot(runs: list[dict], day: str, slot: int) -> list[dict]:
    """Tentativas reais do horário (execuções de teste não consomem tentativas)."""
    needle = f"slot={slot} date={day}"
    return [run for run in runs
            if needle in (run.get("display_title") or "") and "origem=teste" not in (run.get("display_title") or "")]


def test_dispatch(config: ChannelConfig, gh: GitHub, now: datetime) -> dict:
    """Dispara o publicador em modo de teste (gera e valida, sem enviar ao YouTube)."""
    if not config.test_dispatch_inputs:
        raise RuntimeError("test_dispatch_inputs não configurado para este canal.")
    today = [item for item in due_slots(config, now) if item["today"]]
    target = today[-1] if today else {"date": now.astimezone(config.tz).date().isoformat(), "slot": 1, "time": config.publish_times[0]}
    inputs = {key: str(value).format(date=target["date"], slot=target["slot"]) for key, value in config.test_dispatch_inputs.items()}
    gh.request("POST", f"/repos/{gh.repository}/actions/workflows/{config.publisher_workflow}/dispatches",
               {"ref": os.getenv("GITHUB_REF_NAME", "main") or "main", "inputs": inputs})
    print(f"TEST_DISPATCH_OK: {config.name} slot {target['slot']} ({target['time']}) {target['date']} -> {inputs}")
    return inputs


def failed_step(gh: GitHub, run: dict) -> str:
    try:
        jobs = gh.request("GET", f"/repos/{gh.repository}/actions/runs/{run['id']}/jobs").get("jobs", [])
    except Exception:
        return ""
    for job in jobs:
        for step in job.get("steps", []):
            if step.get("conclusion") == "failure":
                return step.get("name", "")
    return ""


# --------------------------------------------------------------------------- alerts

ALERT_TITLE = "[Alerta de publicação] {name} — {day}"


def raise_alert(gh: GitHub, config: ChannelConfig, day: str, problems: list[tuple[str, str]]):
    """Cria/atualiza uma issue por dia; cada problema é comentado uma única vez."""
    if not problems:
        return
    title = ALERT_TITLE.format(name=config.name, day=day)
    issues = gh.request("GET", f"/repos/{gh.repository}/issues?state=open&per_page=50")
    issue = next((item for item in issues if item.get("title") == title and "pull_request" not in item), None)
    existing_text = ""
    if issue is None:
        body = "\n".join(f"- {text}\n<!-- key:{key} -->" for key, text in problems)
        issue = gh.request("POST", f"/repos/{gh.repository}/issues", {
            "title": title,
            "body": "O monitor automático detectou problemas que exigem atenção:\n\n" + body,
        })
        print(f"ALERT_ISSUE_CREATED: {issue.get('html_url')}")
        return
    existing_text = issue.get("body") or ""
    for comment in gh.paged(f"/repos/{gh.repository}/issues/{issue['number']}/comments"):
        existing_text += comment.get("body") or ""
    new = [(key, text) for key, text in problems if f"<!-- key:{key} -->" not in existing_text]
    if new:
        body = "\n".join(f"- {text}\n<!-- key:{key} -->" for key, text in new)
        gh.request("POST", f"/repos/{gh.repository}/issues/{issue['number']}/comments", {"body": body})
        print(f"ALERT_ISSUE_UPDATED: {issue.get('html_url')}")


# --------------------------------------------------------------------------- commands

def write_output(**values):
    path = os.getenv("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            for key, value in values.items():
                handle.write(f"{key}={value}\n")


def ledger_client(config: ChannelConfig) -> GitHub:
    token = os.getenv(config.ledger_token_env, "").strip() or os.getenv("GITHUB_TOKEN", "").strip()
    repository = config.ledger_repository or os.getenv("GITHUB_REPOSITORY", "")
    return GitHub(token, repository)


def command_slot_status(config: ChannelConfig, args) -> int:
    markers = slot_markers(config, ledger_assets(config, ledger_client(config), args.date), args.date, args.slot)
    published = bool(markers)
    write_output(already_published="true" if published else "false")
    if published:
        print(f"SLOT_ALREADY_PUBLISHED: {config.name} {args.date} slot {args.slot} -> {markers[0]['name']}")
    else:
        print(f"SLOT_PENDING: {config.name} {args.date} slot {args.slot}")
    return 0


def command_watchdog(config: ChannelConfig, args) -> int:
    now = datetime.now(timezone.utc) if not args.now else datetime.fromisoformat(args.now)
    gh = GitHub(os.getenv("GITHUB_TOKEN", "").strip(), os.getenv("GITHUB_REPOSITORY", ""))
    gh_ledger = ledger_client(config)
    slots = due_slots(config, now)
    days = sorted({item["date"] for item in slots})
    assets_by_day = {}
    for day in days:
        try:
            assets_by_day[day] = ledger_assets(config, gh_ledger, day)
        except Exception as error:
            print(f"LEDGER_READ_ERROR: {error}")
            assets_by_day[day] = None

    access_token, oauth_state = youtube_access_token(config)
    print(f"OAUTH_STATUS: {'ok' if access_token else oauth_state}")
    problems: dict[str, list[tuple[str, str]]] = {}
    today = now.astimezone(config.tz).date().isoformat()
    if not access_token:
        problems.setdefault(today, []).append((
            f"oauth-{oauth_state[:40]}",
            f"OAuth do canal {config.channel_id}: {oauth_state}. Reautorize o canal e atualize o secret "
            f"`{config.refresh_token_env}` (Settings → Secrets and variables → Actions).",
        ))

    since = now - timedelta(hours=30)
    runs = publisher_runs(config, gh, since)
    active = [run for run in runs if run.get("status") in ("queued", "in_progress", "waiting", "pending", "requested")]

    rows, video_ids, dispatched = [], {}, False
    for item in slots:
        if not item["today"] and not item["recoverable"]:
            continue  # ontem fora da janela: apenas hoje aparece no relatório
        assets = assets_by_day.get(item["date"])
        markers = slot_markers(config, assets or [], item["date"], item["slot"]) if assets is not None else []
        row = dict(item, status="", video="", detail="")
        if markers:
            payload = read_marker(gh_ledger, markers[0])
            row["video"] = payload.get("video_id", "")
            row["status"] = "publicado (ledger)"
            if row["video"]:
                video_ids[row["video"]] = row
            if len(markers) > 1:
                row["detail"] = f"{len(markers)} marcadores no mesmo horário"
        elif assets is None:
            row["status"] = "ledger indisponível"
        elif item["late_minutes"] < config.grace_minutes:
            row["status"] = "aguardando (dentro da carência)"
        else:
            slot_runs = runs_for_slot(runs, item["date"], item["slot"])
            attempts = len(slot_runs)
            if active:
                row["status"] = "aguardando execução em andamento"
            elif not item["recoverable"]:
                row["status"] = "não publicado (fora da janela de recuperação)"
                problems.setdefault(item["date"], []).append((
                    f"missed-{item['date']}-{item['slot']}",
                    f"Horário {item['time']} ({item['date']}) não foi publicado e saiu da janela segura de recuperação.",
                ))
            elif attempts >= config.max_attempts:
                last = max(slot_runs, key=lambda run: run.get("created_at", ""))
                step = failed_step(gh, last)
                row["status"] = f"falhou após {attempts} tentativas"
                row["detail"] = f"etapa: {step or last.get('conclusion')} — {last.get('html_url')}"
                problems.setdefault(item["date"], []).append((
                    f"attempts-{item['date']}-{item['slot']}",
                    f"Horário {item['time']} ({item['date']}) falhou {attempts} vezes. Última etapa com erro: "
                    f"`{step or last.get('conclusion')}`. Execução: {last.get('html_url')}",
                ))
            elif not access_token:
                row["status"] = "bloqueado: OAuth inválido"
            elif dispatched:
                row["status"] = "na fila do monitor (próxima verificação)"
            elif args.dry_run:
                row["status"] = f"seria redisparado (tentativa {attempts + 1})"
            else:
                inputs = {key: str(value).format(date=item["date"], slot=item["slot"]) for key, value in config.dispatch_inputs.items()}
                gh.request("POST", f"/repos/{gh.repository}/actions/workflows/{config.publisher_workflow}/dispatches",
                           {"ref": os.getenv("GITHUB_REF_NAME", "main") or "main", "inputs": inputs})
                dispatched = True
                row["status"] = f"redisparado (tentativa {attempts + 1}/{config.max_attempts})"
                print(f"RECOVERY_DISPATCHED: {config.name} {item['date']} slot {item['slot']}")
        rows.append(row)

    if access_token and video_ids:
        try:
            statuses = youtube_video_status(access_token, list(video_ids))
        except Exception as error:
            statuses = None
            print(f"YOUTUBE_STATUS_ERROR: {error}")
        if statuses is not None:
            for video_id, row in video_ids.items():
                info = statuses.get(video_id)
                if not info:
                    row["status"] = "ledger aponta vídeo inexistente no YouTube"
                    problems.setdefault(row["date"], []).append((f"missing-{video_id}", f"Vídeo {video_id} ({row['date']} {row['time']}) está no ledger mas não existe mais no YouTube."))
                elif info["channel_id"] != config.channel_id:
                    row["status"] = f"CANAL ERRADO ({info['channel_id']})"
                    problems.setdefault(row["date"], []).append((f"wrongchannel-{video_id}", f"Vídeo {video_id} foi publicado no canal {info['channel_id']}, esperado {config.channel_id}."))
                elif info["upload_status"] in ("failed", "rejected", "deleted"):
                    row["status"] = f"YouTube: {info['upload_status']} {info['failure']}"
                    problems.setdefault(row["date"], []).append((f"rejected-{video_id}", f"YouTube marcou o vídeo {video_id} como {info['upload_status']} ({info['failure']})."))
                elif info["upload_status"] == "uploaded":
                    row["status"] = f"confirmado, processando ({info['privacy']})"
                else:
                    row["status"] = f"confirmado no canal ({info['privacy']}, {info['upload_status']})"

    lines = [
        f"## Monitor de publicação — {config.name}",
        "",
        f"Verificado em {now.astimezone(config.tz):%d/%m/%Y %H:%M} (Brasília). OAuth: {'ok' if access_token else oauth_state}.",
        "",
        "| Data | Horário | Status | Vídeo | Detalhe |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        link = f"[{row['video']}](https://www.youtube.com/watch?v={row['video']})" if row["video"] else ""
        lines.append(f"| {row['date']} | {row['time']} | {row['status']} | {link} | {row['detail']} |")
    lines += ["", "Próximos horários: " + ", ".join(next_slots(config, now))]
    report = "\n".join(lines)
    print(report)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        Path(summary).write_text(report + "\n", encoding="utf-8")
    status_path = Path(args.status_json)
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(json.dumps([{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items()} for row in rows],
                                      ensure_ascii=False, indent=2), encoding="utf-8")

    if getattr(args, "test_dispatch", False):
        test_dispatch(config, gh, now)
    if not args.dry_run:
        for day, items in problems.items():
            try:
                raise_alert(gh, config, day, items)
            except Exception as error:
                print(f"ALERT_ERROR: {error}")
    for day, items in problems.items():
        for _key, text in items:
            print(f"::warning::{text}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("slot-status")
    status.add_argument("--date", required=True)
    status.add_argument("--slot", type=int, required=True)
    watch = sub.add_parser("watchdog")
    watch.add_argument("--dry-run", action="store_true", help="Não redispara nem abre issue")
    watch.add_argument("--now", default="", help="Horário ISO para testes")
    watch.add_argument("--status-json", default="monitor-status.json")
    watch.add_argument("--test-dispatch", action="store_true",
                       help="Dispara o publicador em modo de teste (sem upload) para o último horário de hoje")
    args = parser.parse_args(argv)
    config = ChannelConfig.load(args.config)
    if args.command == "slot-status":
        return command_slot_status(config, args)
    return command_watchdog(config, args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"MONITOR_ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
