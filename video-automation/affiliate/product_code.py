"""Código numérico do produto no site principal (achadinhosnainternet.online).

O site (app "AFILIADO SHOPEE") tem a busca "Viu no vídeo? Digite o código" e a página
/codigo/<n>, que leva ao link de afiliado oficial. Os códigos são dados pelo endpoint
POST /api/youtube-products {"automation_token": SEO_AGENT_TOKEN, "slot": 1..10}.

Pedimos o código do produto do horário: enviamos também o próprio produto ("product");
se o site devolver "code" para ele (registro direto) ou o produto vier na lista do horário,
usamos esse código. Sem token, sem resposta ou sem código: o vídeo sai sem código (nunca falha).
"""
from __future__ import annotations

import json
import math
import os

import requests

CODE_SITE = os.getenv("PRODUCT_CODE_SITE", "https://achadinhosnainternet.online").rstrip("/")
CODE_SITE_LABEL = CODE_SITE.split("://", 1)[-1]
MAX_BODY = 2000  # o endpoint aceita até 2048 bytes


def automation_token() -> str:
    for name in ("SEO_AGENT_TOKEN", "SHOPEE_FEED_CRON_SECRET"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def request_body(token: str, slot: int, product: dict) -> dict:
    body = {"automation_token": token, "slot": slot if 1 <= int(slot) <= 10 else 1}
    def number(value):
        try:
            result = float(value)
        except (TypeError, ValueError):
            return None
        return result if math.isfinite(result) else None

    def https(value):
        value = str(value or "").strip()
        return value if value.startswith("https://") else None

    sales = number(product.get("sales"))
    item = {
        "shop_id": str(product.get("shop_id") or "").strip(), "item_id": str(product.get("item_id") or "").strip(),
        "name": str(product.get("name") or "").strip()[:150], "image_url": https(product.get("image_url")),
        "product_url": https(product.get("product_url")),
        "affiliate_url": str(product.get("affiliate_url") or "").strip(),
        "price_min": number(product.get("price_min")), "price_max": number(product.get("price_max")),
        "rating": number(product.get("rating")), "sales": int(sales) if sales is not None else None,
        "shop_name": str(product.get("shop_name") or "").strip()[:80] or None,
    }
    if not (item["shop_id"].isdigit() and item["item_id"].isdigit()):
        return body  # sem loja/item numéricos o site recusaria: pede só o feed do horário
    if len(json.dumps({**body, "product": item}, ensure_ascii=False).encode("utf-8")) <= MAX_BODY:
        body["product"] = item
    return body


def code_from_payload(payload: dict, item_id: str) -> tuple[int, str] | None:
    """Código do nosso produto na resposta: registro direto ou item da lista do horário."""
    candidates = []
    if payload.get("code") and str(payload.get("item_id") or item_id) == item_id:
        candidates.append(payload)
    if isinstance(payload.get("product"), dict):
        candidates.append(payload["product"])
    candidates += [row for row in payload.get("products") or [] if isinstance(row, dict)]
    for row in candidates:
        row_item = str(row.get("item_id") or (item_id if row is payload else ""))
        if row_item != item_id:
            continue
        try:
            code = int(str(row.get("code") or "").strip())
        except ValueError:
            continue
        if 1000 <= code <= 9_999_999:
            url = str(row.get("code_url") or "")
            return code, url if url.startswith("https://") else f"{CODE_SITE}/codigo/{code}"
    return None


def fetch_product_code(product: dict, slot: int) -> dict | None:
    token = automation_token()
    item_id = str(product.get("item_id") or "").strip()
    if not token or not item_id:
        print("PRODUCT_CODE_SKIPPED: configure o secret SEO_AGENT_TOKEN neste repositório.", flush=True)
        return None
    from buying_intent import site_offer
    product=site_offer(product,os.getenv("SHOPEE_APP_ID"),os.getenv("SHOPEE_APP_SECRET"))
    try:
        response = requests.post(f"{CODE_SITE}/api/youtube-products", json=request_body(token, slot, product),
                                 headers={"Accept": "application/json"}, timeout=90)
    except requests.RequestException as error:
        print(f"PRODUCT_CODE_SKIPPED: site sem resposta ({str(error)[:120]}).", flush=True)
        return None
    try:
        payload = response.json() if response.content else {}
    except ValueError:
        payload = {}
    if response.status_code >= 400:
        # 401 do site vem em texto puro ("Unauthorized"); o motivo fica no cabeçalho X-Automation-Auth
        # (token diferente entre GitHub e Lovable: compara só os 6 primeiros hex do SHA-256, nunca o valor).
        error_text = payload.get("error") if isinstance(payload, dict) else ""
        reason = response.headers.get("X-Automation-Auth", "") or str(error_text or response.text or "")[:120]
        reason = reason.split(";headers=")[0]
        print(f"PRODUCT_CODE_SKIPPED: HTTP {response.status_code} {reason}", flush=True)
        return None
    if not isinstance(payload, dict) or not payload:
        print(f"PRODUCT_CODE_SKIPPED: resposta do site não é JSON (HTTP {response.status_code}).", flush=True)
        return None
    found = code_from_payload(payload if isinstance(payload, dict) else {}, item_id)
    if not found:
        print(f"PRODUCT_CODE_SKIPPED: o site não devolveu código para o produto {item_id}.", flush=True)
        return None
    code, url = found
    print(f"PRODUCT_CODE_OK: {code} -> {url}", flush=True)
    return {"code": code, "url": url, "site": CODE_SITE, "site_label": CODE_SITE_LABEL}


DIGIT_WORDS = {"0": "zero", "1": "um", "2": "dois", "3": "três", "4": "quatro", "5": "cinco",
               "6": "seis", "7": "sete", "8": "oito", "9": "nove"}


def spoken_code(code: int | str) -> str:
    """Código falado dígito a dígito, por extenso e com pausas ("um, zero, zero, um").

    Algarismos soltos ("1 0 0 1") a voz lia errado (no teste de 13/12 saiu só "zero zero").
    """
    return ", ".join(DIGIT_WORDS[digit] for digit in str(code) if digit in DIGIT_WORDS)


def code_line(code_info: dict | None) -> str:
    if not code_info:
        return ""
    return f"🔎 Código do produto: {code_info['code']} — digite no site {code_info['site_label']} ({code_info['url']})"
