#!/usr/bin/env python3
"""Comenta "QUERO" -> recebe o link no direct (Instagram) ou no Messenger (Facebook).

Roda no heartbeat a cada ~15 min (`comment_dm.py run`). Sem estado guardado:
- posts recentes (48 h) com comentários: 1 chamada por rede (`/media` e `/videos` com contagem);
- o link de cada post sai do próprio texto: no Instagram, o código do site na legenda
  ("digite o código 1027" -> achadinhosnainternet.online/codigo/1027; carrossel = vários códigos);
  no Facebook, o link de rastreio da Shopee da descrição;
- comentário com QUERO/LINK ainda sem resposta da conta -> resposta privada (Private Replies API,
  1 por comentário, até 7 dias) + resposta pública curta ("Te mandei no direct! 📩"), que também
  marca o comentário como atendido.

Permissões (token do secret FACEBOOK_PAGE_TOKEN/INSTAGRAM_ACCESS_TOKEN):
  Instagram: instagram_manage_comments + instagram_manage_messages
  Facebook:  pages_read_user_content + pages_manage_engagement + pages_messaging
Para responder a qualquer pessoa (não só quem tem função no app), a Meta exige acesso avançado
(App Review) de instagram_manage_messages e pages_messaging. `check` mostra o que falta.
A chamada no vídeo/legenda ("Comenta QUERO...") só entra com comment_dm_config.json enabled=true.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

GRAPH = "https://graph.facebook.com/v21.0"
CONFIG = Path(__file__).with_name("comment_dm_config.json")
SITE = "https://achadinhosnainternet.online"
REQUIRED = {
    "instagram": ("instagram_manage_comments", "instagram_manage_messages"),
    "facebook": ("pages_read_user_content", "pages_manage_engagement", "pages_messaging"),
}
MAX_DMS_PER_RUN = 40


def config() -> dict:
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"enabled": bool(data.get("enabled")), "keyword": str(data.get("keyword") or "QUERO").upper(),
            "lookback_hours": int(data.get("lookback_hours") or 48)}


def enabled() -> bool:
    """A chamada "Comenta QUERO" nos vídeos/legendas só aparece quando o envio no direct está ativo."""
    return config()["enabled"]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", text)


def wants_link(comment: str, keyword: str = "QUERO") -> bool:
    words = set(re.findall(r"[a-z]+", _plain(comment)))
    return bool(words & {_plain(keyword), "quero", "link", "eu quero"})


def instagram_links(caption: str) -> list[tuple[str, str]]:
    """[(produto, link)] a partir da legenda: código(s) do site -> página /codigo/N."""
    lines = str(caption or "").splitlines()
    first = lines[0] if lines else ""
    items = []
    for line in lines:
        numbered = re.match(r"\s*\d+\.\s+(.+?)\s+—\s+código\s+(\d{3,7})", line)
        if numbered:
            items.append((numbered.group(1).strip(), f"{SITE}/codigo/{numbered.group(2)}"))
    if items:
        return items
    code = re.search(r"código\s+(\d{3,7})", str(caption or ""))
    if not code:
        return []
    name = re.split(r"\s+da Shopee", first)[0].strip(" 🛒") or "produto"
    return [(name, f"{SITE}/codigo/{code.group(1)}")]


def facebook_link(description: str) -> tuple[str, str] | None:
    text = str(description or "")
    link = re.search(r"https://s\.shopee\.com\.br/\S+|https://shopee\.com\.br/\S+", text)
    if not link:
        return None
    first = text.splitlines()[0] if text else ""
    name = first.split(":", 1)[-1].strip() if ":" in first else "produto"
    return name, link.group(0).rstrip(").,")


def dm_text(items: list[tuple[str, str]], platform: str) -> str:
    if len(items) == 1:
        body = f"Oi! 🛒 Aqui está o link do {items[0][0]}:\n{items[0][1]}"
    else:
        body = "Oi! 🛒 Aqui estão os links:\n" + "\n".join(f"{n}. {name}: {link}"
                                                         for n, (name, link) in enumerate(items, start=1))
    return (body + "\n\nConfira preço, frete e avaliações no anúncio antes de comprar."
            "\n(Link de afiliado: podemos receber comissão, sem custo extra para você.)")[:990]


# ------------------------------------------------------------------ Graph API
def _get(path: str, token: str, **params) -> dict:
    response = requests.get(f"{GRAPH}/{path}", params={**params, "access_token": token}, timeout=30)
    data = response.json() if response.content else {}
    if response.status_code >= 400:
        raise PermissionError((data.get("error") or {}).get("message") or response.text[:200])
    return data


def _post(path: str, token: str, payload: dict) -> dict:
    response = requests.post(f"{GRAPH}/{path}", json={**payload, "access_token": token}, timeout=30)
    data = response.json() if response.content else {}
    if response.status_code >= 400:
        raise PermissionError((data.get("error") or {}).get("message") or response.text[:200])
    return data


def scopes(token: str) -> set[str]:
    try:
        info = _get("debug_token", token, input_token=token).get("data") or {}
        return set(info.get("scopes") or [])
    except (PermissionError, requests.RequestException, ValueError):
        return set()


def missing_permissions(token: str) -> dict[str, list[str]]:
    granted = scopes(token)
    return {net: [s for s in needed if s not in granted] for net, needed in REQUIRED.items()}


def page_access_token(page_id: str, token: str) -> str:
    """Token da página (o secret pode ter token de usuário)."""
    try:
        if str(_get("me", token, fields="id").get("id")) == page_id:
            return token
        return str(_get(page_id, token, fields="access_token").get("access_token") or token)
    except (PermissionError, requests.RequestException, ValueError):
        return token


def instagram_account(token: str, page_id: str) -> tuple[str, str]:
    account_id = os.getenv("INSTAGRAM_ACCOUNT_ID", "").strip()
    if account_id:
        data = _get(account_id, token, fields="id,username")
        return str(data["id"]), str(data.get("username") or "")
    data = _get(page_id, token, fields="instagram_business_account{id,username}").get("instagram_business_account") or {}
    if not data.get("id"):
        raise PermissionError("página sem conta do Instagram vinculada")
    return str(data["id"]), str(data.get("username") or "")


def recent(items: list[dict], hours: int, key: str) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = []
    for item in items:
        try:
            when = datetime.strptime(str(item.get(key)), "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            continue
        if when >= since:
            out.append(item)
    return out


def run_instagram(token: str, account_id: str, username: str, cfg: dict, budget: int) -> int:
    media = _get(f"{account_id}/media", token, fields="id,caption,comments_count,timestamp", limit=100)
    sent = 0
    for post in recent(media.get("data") or [], cfg["lookback_hours"], "timestamp"):
        if not post.get("comments_count") or sent >= budget:
            continue
        links = instagram_links(post.get("caption", ""))
        if not links:
            continue
        comments = _get(f"{post['id']}/comments", token, fields="id,text,username,replies{username}", limit=50)
        for comment in comments.get("data") or []:
            if sent >= budget or comment.get("username") == username or not wants_link(comment.get("text", ""),
                                                                                         cfg["keyword"]):
                continue
            replies = (comment.get("replies") or {}).get("data") or []
            if any(reply.get("username") == username for reply in replies):
                continue  # já atendido
            _post(f"{account_id}/messages", token, {"recipient": {"comment_id": comment["id"]},
                                                     "message": {"text": dm_text(links, "instagram")}})
            _post(f"{comment['id']}/replies", token, {"message": "Te mandei no direct! 📩"})
            sent += 1
            print(f"COMMENT_DM_OK: instagram {post['id']} comentário {comment['id']}", flush=True)
    return sent


def run_facebook(page_token: str, page_id: str, cfg: dict, budget: int) -> int:
    videos = _get(f"{page_id}/videos", page_token, fields="id,description,created_time,comments.limit(0).summary(true)",
                  limit=50)
    sent = 0
    for video in recent(videos.get("data") or [], cfg["lookback_hours"], "created_time"):
        total = ((video.get("comments") or {}).get("summary") or {}).get("total_count", 0)
        link = facebook_link(video.get("description", ""))
        if not total or not link or sent >= budget:
            continue
        comments = _get(f"{video['id']}/comments", page_token, fields="id,message,from,comments{from}", limit=50)
        for comment in comments.get("data") or []:
            author = (comment.get("from") or {}).get("id")
            if sent >= budget or author == page_id or not wants_link(comment.get("message", ""), cfg["keyword"]):
                continue
            replies = (comment.get("comments") or {}).get("data") or []
            if any((reply.get("from") or {}).get("id") == page_id for reply in replies):
                continue
            _post(f"{page_id}/messages", page_token, {"recipient": {"comment_id": comment["id"]},
                                                      "message": {"text": dm_text([link], "facebook")}})
            _post(f"{comment['id']}/comments", page_token, {"message": "Te mandei no Messenger! 📩"})
            sent += 1
            print(f"COMMENT_DM_OK: facebook {video['id']} comentário {comment['id']}", flush=True)
    return sent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("check", "run"))
    args = parser.parse_args(argv)
    cfg = config()
    page_id = os.getenv("FACEBOOK_PAGE_ID", "").strip()
    user_token = os.getenv("INSTAGRAM_ACCESS_TOKEN", "").strip() or os.getenv("FACEBOOK_PAGE_TOKEN", "").strip()
    if not user_token:
        print("COMMENT_DM_SKIPPED: sem token da Meta.", flush=True)
        return 0
    missing = missing_permissions(user_token)
    for net, names in missing.items():
        status = "ok" if not names else "FALTAM " + ", ".join(names)
        print(f"COMMENT_DM_PERMISSIONS: {net}: {status}", flush=True)
    if args.command == "check":
        print(f"COMMENT_DM_ENABLED: {cfg['enabled']} (palavra: {cfg['keyword']})", flush=True)
        return 0
    if not cfg["enabled"]:
        print("COMMENT_DM_SKIPPED: desligado em comment_dm_config.json.", flush=True)
        return 0
    budget, sent = MAX_DMS_PER_RUN, 0
    if not missing["instagram"]:
        try:
            account_id, username = instagram_account(user_token, page_id)
            sent += run_instagram(user_token, account_id, username, cfg, budget - sent)
        except (PermissionError, RuntimeError, requests.RequestException) as error:
            print(f"::warning::COMMENT_DM instagram: {str(error)[:250]}", flush=True)
    if not missing["facebook"] and page_id:
        try:
            sent += run_facebook(page_access_token(page_id, os.getenv("FACEBOOK_PAGE_TOKEN", "").strip()), page_id,
                                 cfg, budget - sent)
        except (PermissionError, RuntimeError, requests.RequestException) as error:
            print(f"::warning::COMMENT_DM facebook: {str(error)[:250]}", flush=True)
    print(f"COMMENT_DM_SENT: {sent}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
