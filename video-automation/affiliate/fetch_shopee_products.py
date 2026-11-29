#!/usr/bin/env python3
"""Fetch real product offers directly from the official Shopee Affiliate API."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

import requests

ENDPOINT = "https://open-api.affiliate.shopee.com.br/graphql"
KEYWORDS = [
    "casa e decoração",
    "cozinha",
    "organização",
    "eletrônicos",
    "beleza",
    "acessórios",
    "pet",
    "ferramentas",
    "moda",
    "utilidades domésticas",
]


def build_payload(keyword: str) -> str:
    safe = keyword[:60]
    query = (
        "{ productOfferV2(keyword: " + json.dumps(safe, ensure_ascii=False)
        + ", page: 1, limit: 50, sortType: 2) { nodes { "
        "itemId shopId productName imageUrl productLink offerLink "
        "priceMin priceMax sales ratingStar commissionRate shopName "
        "} pageInfo { page limit hasNextPage } } }"
    )
    return json.dumps({"query": query}, separators=(",", ":"), ensure_ascii=False)


def signature(app_id: str, timestamp: int, payload: str, secret: str) -> str:
    raw = f"{app_id}{timestamp}{payload}{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalize_products(root: dict, keyword: str) -> list[dict]:
    if root.get("errors"):
        messages = [str(item.get("message", "erro")) for item in root["errors"]]
        raise RuntimeError("Shopee API recusou a consulta: " + " | ".join(messages))
    data = root.get("data") or {}
    result = data.get("productOfferV2") or {}
    nodes = result.get("nodes") or []
    products = []
    for item in nodes:
        item_id = str(item.get("itemId") or "").strip()
        name = str(item.get("productName") or "").strip()
        image_url = str(item.get("imageUrl") or "").strip()
        affiliate_url = str(item.get("offerLink") or "").strip()
        if not item_id.isdigit() or not name:
            continue
        if not image_url.startswith("https://") or not affiliate_url.startswith("https://"):
            continue
        products.append({
            "item_id": item_id,
            "name": name,
            "image_url": image_url,
            "affiliate_url": affiliate_url,
            "product_url": str(item.get("productLink") or ""),
            "price_min": item.get("priceMin"),
            "price_max": item.get("priceMax"),
            "sales": item.get("sales"),
            "shop_name": item.get("shopName"),
            "shop_id": str(item.get("shopId") or ""),
            "rating": item.get("ratingStar"),
            "commission_rate": item.get("commissionRate"),
            "keyword": keyword,
        })
    return products


def fetch_products(keyword: str, app_id: str, app_secret: str) -> list[dict]:
    payload = build_payload(keyword)
    last_error = None
    for attempt in range(5):
        timestamp = int(time.time())
        headers = {
            "Content-Type": "application/json",
            "Authorization": (
                f"SHA256 Credential={app_id}, Timestamp={timestamp}, "
                f"Signature={signature(app_id, timestamp, payload, app_secret)}"
            ),
        }
        try:
            response = requests.post(ENDPOINT, data=payload.encode("utf-8"), headers=headers, timeout=20)
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 4:
                    time.sleep(0.8 * (2 ** attempt))
                    continue
            response.raise_for_status()
            root = response.json()
            # The Affiliate API occasionally returns a transient GraphQL "System Error".
            # Retry that server-side condition just like HTTP 5xx/429 responses.
            errors = root.get("errors") if isinstance(root, dict) else None
            if errors:
                messages = [str(item.get("message", "erro")) for item in errors]
                message = " | ".join(messages)
                if "system error" in message.lower() and attempt < 4:
                    time.sleep(1.0 * (2 ** attempt))
                    continue
                raise RuntimeError("Shopee API recusou a consulta: " + message)
            products = normalize_products(root, keyword)
            if not products:
                raise RuntimeError(f"A Shopee não retornou ofertas válidas para a busca: {keyword}")
            return products
        except (requests.RequestException, ValueError, RuntimeError) as error:
            last_error = error
            if attempt < 2 and isinstance(error, requests.RequestException):
                time.sleep(0.8 * (2 ** attempt))
                continue
            raise
    raise RuntimeError(f"Falha na API oficial da Shopee: {last_error}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slot", type=int, choices=range(1, 11), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    app_id = os.getenv("SHOPEE_APP_ID", "").strip()
    app_secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        raise RuntimeError("Configure os secrets SHOPEE_APP_ID e SHOPEE_APP_SECRET.")
    keyword = KEYWORDS[args.slot - 1]
    products = fetch_products(keyword, app_id, app_secret)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ok": True,
        "source": "Shopee Affiliate API productOfferV2",
        "keyword": keyword,
        "products": products,
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SHOPEE_OFFICIAL_API_OK: {len(products)} ofertas válidas; keyword={keyword}")


if __name__ == "__main__":
    main()
