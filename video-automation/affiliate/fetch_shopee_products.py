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
    "celulares e acessórios",
    "informática",
    "áudio e vídeo",
    "esportes e lazer",
    "brinquedos",
    "bebês e crianças",
    "papelaria",
    "automotivo",
    "jardinagem",
    "saúde e cuidados pessoais",
]


def build_payload(keyword: str, sort_type: int = 2) -> str:
    """Build an official productOfferV2 query; 1=relevance/latest, 2=sales."""
    if sort_type not in (1, 2):
        raise ValueError("sort_type deve ser 1 (recentes) ou 2 (mais vendidos).")
    safe = keyword[:60].strip()
    filters = f"keyword: {json.dumps(safe, ensure_ascii=False)}, " if safe else ""
    query = (
        "{ productOfferV2(" + filters
        + f"listType: 0, sortType: {sort_type}, page: 1, limit: 50) {{ nodes {{ "
        "itemId shopId productName imageUrl productLink offerLink "
        "priceMin priceMax sales ratingStar commissionRate shopName periodStartTime "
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
            "offer_start_time": item.get("periodStartTime"),
            "keyword": keyword,
        })
    return products



def trend_tokens(value: str) -> set[str]:
    import re
    import unicodedata
    normalized = unicodedata.normalize("NFKD", str(value or "").lower())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    # Remove dates, months, generic news connectors and numeric-only tokens.
    stop = {
        "com", "para", "por", "uma", "mais", "como", "que", "the", "and", "vs", "x",
        "janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
        "agosto", "setembro", "outubro", "novembro", "dezembro", "hoje", "ontem",
        "amanha", "dia", "dias", "ano", "anos", "jogo", "jogos", "diario", "nordeste",
    }
    return {
        word for word in re.findall(r"[a-z0-9]{3,}", normalized)
        if word not in stop and not word.isdigit()
    }


# Single-token trends are accepted only when they unambiguously identify a
# purchasable product or brand; generic news/date fragments are rejected.
SINGLE_PRODUCT_TRENDS = {
    "iphone", "ipad", "airfryer", "kindle", "playstation", "xbox",
    "xiaomi", "motorola", "samsung", "galaxy", "notebook",
}


def fetch_google_trends(country: str = "BR", limit: int = 10) -> list[str]:
    """Read Google's public Trending Now RSS feed without paid API access."""
    import xml.etree.ElementTree as ET
    response = requests.get(
        "https://trends.google.com/trending/rss", params={"geo": country},
        headers={"User-Agent": "Mozilla/5.0 (compatible; ShopeeTrendDiscovery/1.0)"},
        timeout=20,
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    topics, seen = [], set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        tokens = trend_tokens(title)
        if not title or title.casefold() in seen or not tokens:
            continue
        # Keep only product-searchable topics; reject event/date fragments.
        if len(tokens) < 2 and not (tokens & SINGLE_PRODUCT_TRENDS):
            continue
        seen.add(title.casefold())
        topics.append(title)
        if len(topics) >= max(1, limit):
            break
    return topics


def fetch_trending_products(app_id: str, app_secret: str, limit: int = 10) -> tuple[list[dict], list[str]]:
    """Cross-check Brazil trends against Shopee offers using meaningful title matches."""
    topics = fetch_google_trends("BR", limit=limit)
    candidates, checked = [], []
    for topic in topics[:limit]:
        topic_words = trend_tokens(topic)
        if not topic_words:
            continue
        checked.append(topic)
        try:
            offers = fetch_products(topic, app_id, app_secret)
        except (RuntimeError, requests.RequestException, ValueError):
            continue
        for product in offers:
            product_words = trend_tokens(product.get("name", ""))
            overlap = topic_words & product_words
            # Require every meaningful term for multiword trends. For a single
            # product/brand token, require an explicit allowlisted exact token.
            if len(topic_words) >= 2 and len(overlap) < 2:
                continue
            if len(topic_words) == 1 and not (overlap & SINGLE_PRODUCT_TRENDS):
                continue
            if len(overlap) != len(topic_words):
                continue
            product["trending_topic"] = topic
            product["discovery_source"] = "Google Trends BR + Shopee Affiliate API"
            product["trend_match_terms"] = sorted(overlap)
            try:
                sales = float(product.get("sales") or 0)
            except (TypeError, ValueError):
                sales = 0
            try:
                commission = float(product.get("commission_rate") or 0)
            except (TypeError, ValueError):
                commission = 0
            product["_trend_rank"] = (sales, commission, len(overlap))
            candidates.append(product)
    candidates.sort(key=lambda item: item.get("_trend_rank", (0, 0, 0)), reverse=True)
    for product in candidates:
        product.pop("_trend_rank", None)
    print(
        "GOOGLE_TRENDS_CHECK: "
        f"topics_checked={len(checked)} matching_affiliate_products={len(candidates)}"
    )
    return candidates, checked


def fetch_products(keyword: str, app_id: str, app_secret: str, sort_type: int = 2) -> list[dict]:
    # Search by category first. If Shopee's GraphQL backend returns its generic
    # 10000 System Error for a keyword query, retry with the same official
    # productOfferV2 endpoint and filters but without keyword; this keeps the
    # publication flowing with real affiliate offers rather than aborting.
    payloads = [(build_payload(keyword, sort_type=sort_type), keyword)]
    if keyword.strip():
        # Ofertas globais não pertencem à categoria pedida: keyword vazia para que a
        # categoria seja inferida pelo título do produto (evita "Parafusadeira | moda").
        payloads.append((build_payload("", sort_type=sort_type), ""))
    last_error = None
    for payload_index, (payload, result_keyword) in enumerate(payloads):
        attempts = 3 if payload_index == 0 else 5
        for attempt in range(attempts):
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
                    if attempt < attempts - 1:
                        time.sleep(0.8 * (2 ** attempt))
                        continue
                response.raise_for_status()
                root = response.json()
                errors = root.get("errors") if isinstance(root, dict) else None
                if errors:
                    messages = [str(item.get("message", "erro")) for item in errors]
                    message = " | ".join(messages)
                    if "system error" in message.lower():
                        if attempt < attempts - 1:
                            time.sleep(1.0 * (2 ** attempt))
                            continue
                        if payload_index == 0 and len(payloads) > 1:
                            print("SHOPEE_KEYWORD_QUERY_FALLBACK: repetição sem keyword após System Error.")
                            break
                    raise RuntimeError("Shopee API recusou a consulta: " + message)
                products = normalize_products(root, result_keyword)
                if not products:
                    if payload_index == 0 and len(payloads) > 1:
                        print("SHOPEE_KEYWORD_QUERY_FALLBACK: busca por categoria sem ofertas.")
                        break
                    raise RuntimeError(f"A Shopee não retornou ofertas válidas para a busca: {keyword}")
                if payload_index == 1:
                    print(f"SHOPEE_GLOBAL_OFFERS_FALLBACK_OK: {len(products)} ofertas reais; categoria solicitada={keyword}")
                return products
            except (requests.RequestException, ValueError) as error:
                last_error = error
                if attempt < attempts - 1:
                    time.sleep(0.8 * (2 ** attempt))
                    continue
                if payload_index == 0 and len(payloads) > 1:
                    break
                raise
            except RuntimeError as error:
                last_error = error
                raise
    raise RuntimeError(f"Falha na API oficial da Shopee: {last_error}")


def _number(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def product_score(product: dict) -> float:
    """Pontuação dos "melhores produtos": vendas reais, avaliação, comissão e um título buscável.

    - vendas (escala log: 10 mil vendas não valem 1000x 10 vendas);
    - avaliação (abaixo de 4,5 perde muito; sem avaliação fica neutra);
    - taxa de comissão (o canal vive do afiliado);
    - SEO: nome curto e legível rende título/miniatura melhores e casa com a busca.
    """
    import math
    import re

    sales = max(0.0, _number(product.get("sales")))
    rating = _number(product.get("rating"))
    commission = max(0.0, min(0.5, _number(product.get("commission_rate"))))
    score = math.log10(1 + sales) * 10
    if rating > 0:
        score += (rating - 4.0) * 12
    score += commission * 60
    name = str(product.get("name") or "")
    words = re.findall(r"[A-Za-zÀ-ÿ]{3,}", name)
    if len(words) < 2:
        score -= 8
    if len(name) > 150:
        score -= 3
    if re.search(r"(?i)\b(?:frete\s+gr[aá]tis|pronta\s+entrega|envio\s+imediato|promo[cç][aã]o)\b", name):
        score -= 2
    if product.get("trending_topic"):
        score += 5
    if str(product.get("keyword") or "").strip():
        score += 2  # oferta da categoria pedida (não do fallback global)
    return round(score, 3)


def is_eligible_product(product: dict) -> bool:
    """Bloqueia ofertas fracas: avaliação baixa informada ou nome sem identidade."""
    rating = _number(product.get("rating"))
    if 0 < rating < 4.2:
        return False
    import re
    return len(re.findall(r"[A-Za-zÀ-ÿ]{3,}", str(product.get("name") or ""))) >= 2


def rank_products(products: list[dict], mode: str = "best") -> list[dict]:
    """Ordena as ofertas conforme o modo; inelegíveis só no fim (nunca zera a lista).

    mode="best"   -> pontuação (vendas, avaliação, comissão, nome): Trends e mais vendidos;
    mode="newest" -> anúncios mais novos primeiro. A API de afiliados não ordena por
                     "produto novo" e o periodStartTime é o início da campanha de comissão
                     (igual para quase todas as ofertas). O itemId da Shopee é crescente,
                     então ID maior = anúncio mais recente. Exige ao menos 1 venda.
    """
    if mode not in ("best", "newest"):
        raise ValueError("mode deve ser 'best' ou 'newest'.")
    unique, seen = [], set()
    for product in products:
        item_id = str(product.get("item_id") or "")
        if item_id and item_id not in seen:
            seen.add(item_id)
            product["quality_score"] = product_score(product)
            unique.append(product)
    eligible = [item for item in unique if is_eligible_product(item)]
    rest = [item for item in unique if not is_eligible_product(item)]
    if mode == "newest":
        key = lambda item: (_number(item.get("sales")) > 0, int(str(item.get("item_id") or 0)),
                            item["quality_score"])
    else:
        key = lambda item: item["quality_score"]
    eligible.sort(key=key, reverse=True)
    rest.sort(key=key, reverse=True)
    return eligible + rest


def discovery_mode_for_slot(slot: int) -> str:
    """Cycle publications in a predictable Trends -> best sellers -> recent order."""
    if slot < 1:
        raise ValueError("slot deve ser maior que zero.")
    return ("google_trends", "best_selling", "recent")[((slot - 1) % 3)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slot", type=int, choices=range(1, 12), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    app_id = os.getenv("SHOPEE_APP_ID", "").strip()
    app_secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        raise RuntimeError("Configure os secrets SHOPEE_APP_ID e SHOPEE_APP_SECRET.")
    keyword = KEYWORDS[(args.slot - 1) % len(KEYWORDS)]
    selected_mode = discovery_mode_for_slot(args.slot)
    checked_trends = []
    if selected_mode == "google_trends":
        products, checked_trends = fetch_trending_products(app_id, app_secret, limit=10)
        discovery_mode = "google_trends_crosschecked" if products else "google_trends_fallback_best_selling"
        if not products:
            print("GOOGLE_TRENDS_NO_MATCH: usando mais vendidos da categoria como fallback.")
            products = fetch_products(keyword, app_id, app_secret, sort_type=2)
    elif selected_mode == "best_selling":
        products = fetch_products(keyword, app_id, app_secret, sort_type=2)
        discovery_mode = "shopee_best_selling"
    else:
        products = fetch_products(keyword, app_id, app_secret, sort_type=1)
        discovery_mode = "shopee_recent"
    products = rank_products(products, mode="newest" if discovery_mode == "shopee_recent" else "best")
    print(f"DISCOVERY_ROTATION: slot={args.slot}; mode={discovery_mode}; keyword={keyword}")
    for product in products[:5]:
        print(
            "TOP_PRODUCT: "
            f"score={product.get('quality_score')} sales={product.get('sales')} "
            f"rating={product.get('rating')} commission={product.get('commission_rate')} "
            f"offer_start={product.get('offer_start_time')} "
            f"| {str(product.get('name'))[:80]}"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ok": True,
        "source": "Shopee Affiliate API productOfferV2",
        "keyword": keyword,
        "discovery_mode": discovery_mode,
        "google_trends_topics_checked": checked_trends,
        "products": products,
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SHOPEE_OFFICIAL_API_OK: {len(products)} ofertas válidas; keyword={keyword}")


if __name__ == "__main__":
    main()
