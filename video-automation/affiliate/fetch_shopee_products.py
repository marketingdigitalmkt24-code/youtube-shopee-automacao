#!/usr/bin/env python3
"""Fetch real product offers directly from the official Shopee Affiliate API."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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


VIRAL_CACHE_TEMPLATE = "radar-viral-v2-{date}.json"


def load_viral_references(date: str) -> list[dict]:
    """Shorts virais do nicho (YouTube Agent Skill), calculados 1x por dia.

    O 1º horário de Trends do dia busca no YouTube (~600 unidades de cota) e guarda o
    resultado no arquivo do mês; os outros horários reaproveitam. Sem credencial ou sem
    cota, devolve lista vazia e o horário segue para o Google Trends.
    """
    from youtube_agent_research import oauth_access_token, viral_shorts, youtube_getter

    name = VIRAL_CACHE_TEMPLATE.format(date=date)
    try:
        from video_common import read_release_json
        cached = read_release_json("shopee", date, name)
        if cached and isinstance(cached.get("shorts"), list):
            print(f"VIRAL_RADAR_CACHE_HIT: {name} ({len(cached['shorts'])} Shorts)")
            return cached["shorts"]
    except Exception as error:  # ledger indisponível: calcula de novo
        print(f"VIRAL_RADAR_CACHE_UNAVAILABLE: {str(error)[:120]}")
    try:
        if os.getenv("YOUTUBE_REFRESH_TOKEN_SHOPEE", "").strip():
            get = youtube_getter(token=oauth_access_token("YOUTUBE_REFRESH_TOKEN_SHOPEE"))
        else:
            get = youtube_getter(api_key=os.getenv("YOUTUBE_DATA_API_KEY") or os.getenv("YOUTUBE_API_KEY") or "")
        shorts = viral_shorts("shopee", get, exclude_channel_id=os.getenv("YOUTUBE_CHANNEL_ID_SHOPEE", ""))
    except Exception as error:
        print(f"VIRAL_RADAR_UNAVAILABLE: {str(error)[:160]}")
        return []
    if shorts:
        try:
            from video_common import upload_release_marker
            upload_release_marker("shopee", date, name, {
                "date": date, "policy": "metadata_only_no_competitor_media_or_transcripts",
                "shorts": shorts[:40],
            })
        except Exception as error:
            print(f"VIRAL_RADAR_CACHE_SAVE_FAILED: {str(error)[:120]}")
    return shorts


def resolve_shopee_item_id(link: str) -> str:
    """Segue o link curto da Shopee e devolve o itemId do anúncio ("" se não der)."""
    from urllib.parse import unquote

    pattern = re.compile(r"(?:-i\.|/product/|/opaanlp/|[?&]shopid=|/i\.)(\d+)[./&](?:itemid=)?(\d+)", re.I)
    try:
        response = requests.get(link, allow_redirects=True, timeout=15,
                                headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) Mobile"})
        urls = [item.headers.get("Location", "") for item in response.history] + [response.url]
        body = response.text[:200000] if "html" in response.headers.get("Content-Type", "") else ""
    except requests.RequestException as error:
        print(f"VIRAL_LINK_UNRESOLVED: {link} ({type(error).__name__})")
        return ""
    for candidate in [*urls, body]:
        text = unquote(unquote(str(candidate or "")))
        match = pattern.search(text)
        if match:
            return match.group(2)
    print(f"VIRAL_LINK_NO_ITEM: {link} -> {str(response.url)[:120]}")
    return ""


def fetch_product_by_item_id(item_id: str, app_id: str, app_secret: str) -> list[dict]:
    """Oferta de afiliado (nosso link) do mesmo anúncio do Short viral."""
    if not str(item_id).isdigit():
        return []
    query = ("{ productOfferV2(itemId: " + str(int(item_id)) + ", page: 1, limit: 1) { nodes { "
             "itemId shopId productName imageUrl productLink offerLink "
             "priceMin priceMax sales ratingStar commissionRate shopName periodStartTime } } }")
    payload = json.dumps({"query": query}, separators=(",", ":"))
    timestamp = int(time.time())
    try:
        response = requests.post(ENDPOINT, data=payload.encode("utf-8"), timeout=20, headers={
            "Content-Type": "application/json",
            "Authorization": (f"SHA256 Credential={app_id}, Timestamp={timestamp}, "
                              f"Signature={signature(app_id, timestamp, payload, app_secret)}"),
        })
        response.raise_for_status()
        products = normalize_products(response.json(), "")
    except (RuntimeError, requests.RequestException, ValueError) as error:
        print(f"VIRAL_ITEM_LOOKUP_FAILED: {item_id} ({str(error)[:100]})")
        return []
    return [p for p in products if p["item_id"] == str(int(item_id))]


def viral_topics(shorts: list[dict], limit: int = 8) -> list[tuple[str, dict]]:
    """Nome de produto de cada Short viral (o que mais cresce primeiro), sem repetir."""
    from youtube_agent_research import viral_description_phrase, viral_product_phrase

    topics, seen = [], set()
    for row in shorts:
        phrase = viral_product_phrase(row.get("title", ""), "shopee") or viral_description_phrase(row, "shopee")
        key = frozenset(trend_tokens(phrase))
        if not phrase or len(key) < 2 or key in seen:
            continue
        seen.add(key)
        topics.append((phrase, row))
        if len(topics) >= limit:
            break
    return topics


VIRAL_MIN_SALES = 10


def match_viral_products(topic: str, reference: dict, offers: list[dict]) -> list[dict]:
    """Só aceita anúncio cujo título tem as palavras do produto viral (mín. 2, no máx. 1 faltando),
    com vendas reais (≥ VIRAL_MIN_SALES) e avaliação boa (is_eligible_product)."""
    topic_words = trend_tokens(topic)
    matches = []
    for product in offers:
        if _number(product.get("sales")) < VIRAL_MIN_SALES or not is_eligible_product(product):
            continue
        overlap = topic_words & trend_tokens(product.get("name", ""))
        if len(overlap) < 2 or len(overlap) < len(topic_words) - 1:
            continue
        product["trending_topic"] = topic
        product["discovery_source"] = "Radar viral YouTube (Shorts BR) + Shopee Affiliate API"
        product["trend_match_terms"] = sorted(overlap)
        product["viral_reference"] = viral_reference_info(reference)
        product["viral_match"] = "title"
        matches.append(product)
    return matches


def viral_reference_info(reference: dict) -> dict:
    return {"video_id": reference.get("video_id"), "title": reference.get("title"),
            "channel_title": reference.get("channel_title"), "views": reference.get("views"),
            "views_per_hour": reference.get("views_per_hour")}


def fetch_linked_viral_products(shorts: list[dict], app_id: str, app_secret: str,
                                limit: int = 10) -> list[dict]:
    """Produto EXATO do Short viral, quando ele traz o link da Shopee na descrição."""
    from youtube_agent_research import viral_shop_links

    found, seen = [], set()
    for row in shorts[:limit]:
        for link in viral_shop_links(row):
            item_id = resolve_shopee_item_id(link)
            if not item_id or item_id in seen:
                continue
            seen.add(item_id)
            for product in fetch_product_by_item_id(item_id, app_id, app_secret):
                if _number(product.get("sales")) < VIRAL_MIN_SALES or not is_eligible_product(product):
                    print(f"VIRAL_LINKED_PRODUCT_WEAK: {item_id} sales={product.get('sales')} rating={product.get('rating')}")
                    continue
                product["trending_topic"] = build_topic_from_name(product.get("name", ""))
                product["discovery_source"] = "Radar viral YouTube (link do Short) + Shopee Affiliate API"
                product["viral_reference"] = viral_reference_info(row)
                product["viral_match"] = "link"
                print(f"VIRAL_LINKED_PRODUCT: {item_id} views/h={row.get('views_per_hour')} | {product['name'][:70]}")
                found.append(product)
            break
    return found


def build_topic_from_name(name: str) -> str:
    return " ".join(str(name or "").split()[:4])


def fetch_viral_products(app_id: str, app_secret: str, date: str, limit: int = 10) -> tuple[list[dict], list[str]]:
    shorts = load_viral_references(date)
    candidates = fetch_linked_viral_products(shorts, app_id, app_secret)
    topics = viral_topics(shorts, limit=limit)
    checked = []
    for topic, reference in topics:
        checked.append(topic)
        try:
            offers = fetch_products(topic, app_id, app_secret, sort_type=2)
        except (RuntimeError, requests.RequestException, ValueError):
            continue
        found = match_viral_products(topic, reference, offers)
        print(f"VIRAL_TOPIC: {topic!r} views/h={reference.get('views_per_hour')} matches={len(found)}")
        candidates.extend(found)
    print(f"VIRAL_RADAR_CHECK: topics_checked={len(checked)} matching_affiliate_products={len(candidates)}")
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


def tracking_sub_ids(platform: str, date: str, slot: int) -> list[str]:
    """Sub IDs do relatório de conversões da Shopee: plataforma, data e horário."""
    clean = lambda value: re.sub(r"[^A-Za-z0-9]", "", str(value))[:50]
    return [clean(platform), clean(f"d{date}"), clean(f"s{int(slot):02d}")]


def generate_tracking_link(origin_url: str, sub_ids: list[str], app_id: str, app_secret: str) -> str:
    """Link curto de afiliado com sub_ids (generateShortLink). "" se a API recusar."""
    if not str(origin_url).startswith("https://"):
        return ""
    query = ("mutation{generateShortLink(input:{originUrl:" + json.dumps(origin_url)
             + ",subIds:" + json.dumps([s for s in sub_ids if s]) + "}){shortLink}}")
    payload = json.dumps({"query": query}, separators=(",", ":"))
    timestamp = int(time.time())
    try:
        response = requests.post(ENDPOINT, data=payload.encode("utf-8"), timeout=20, headers={
            "Content-Type": "application/json",
            "Authorization": (f"SHA256 Credential={app_id}, Timestamp={timestamp}, "
                              f"Signature={signature(app_id, timestamp, payload, app_secret)}"),
        })
        response.raise_for_status()
        root = response.json()
        link = str((((root.get("data") or {}).get("generateShortLink")) or {}).get("shortLink") or "")
        if root.get("errors") or not link.startswith("https://"):
            print(f"TRACKING_LINK_FAILED: {str(root.get('errors'))[:160]}")
            return ""
        return link
    except (requests.RequestException, ValueError) as error:
        print(f"TRACKING_LINK_FAILED: {type(error).__name__}")
        return ""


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
    viral = product.get("viral_reference") or {}
    if viral:
        # Produto em alta nos Shorts: mais views/hora do vídeo de referência, mais peso (máx. +8).
        score += min(8.0, math.log10(1 + _number(viral.get("views_per_hour"))) * 2.5)
    if product.get("viral_match") == "link":
        score += 6  # é o produto exato do Short viral (link da Shopee na descrição)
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


LEARNING_BOOST_MAX = 4.0


def learning_boost(product: dict, learnings: dict | None) -> float:
    """Aprendizado do próprio canal (learnings-shopee.json, views/dia reais): termos que já
    trouxeram audiência ganham até +4 pontos; termos fracos perdem até -4. Peso pequeno
    perto de vendas/avaliação (~30-40 pontos) para não matar a exploração de temas novos."""
    if not learnings:
        return 0.0
    from youtube_agent_research import term_boost
    raw = term_boost(str(product.get("name") or ""), learnings) * 3
    return round(max(-LEARNING_BOOST_MAX, min(LEARNING_BOOST_MAX, raw)), 3)


def rank_products(products: list[dict], mode: str = "best", learnings: dict | None = None) -> list[dict]:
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
            product["learning_boost"] = learning_boost(product, learnings)
            product["quality_score"] = round(product_score(product) + product["learning_boost"], 3)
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
    parser.add_argument("--date", default="", help="AAAA-MM-DD (cache diário do radar viral)")
    args = parser.parse_args()
    app_id = os.getenv("SHOPEE_APP_ID", "").strip()
    app_secret = os.getenv("SHOPEE_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        raise RuntimeError("Configure os secrets SHOPEE_APP_ID e SHOPEE_APP_SECRET.")
    keyword = KEYWORDS[(args.slot - 1) % len(KEYWORDS)]
    selected_mode = os.getenv("SHOPEE_DISCOVERY_MODE", "").strip() or discovery_mode_for_slot(args.slot)
    if selected_mode not in ("google_trends", "best_selling", "recent"):
        raise ValueError(f"SHOPEE_DISCOVERY_MODE inválido: {selected_mode}")
    checked_trends, checked_viral = [], []
    learnings: dict = {}
    if os.getenv("SHOPEE_LEARNING_BOOST", "1").strip() != "0":
        try:
            from youtube_agent_research import load_learnings
            learnings = load_learnings("shopee")
        except Exception as error:  # aprendizado é opcional: nunca bloqueia a escolha do produto
            print(f"LEARNING_BOOST_SKIPPED: {type(error).__name__}")
    if selected_mode == "google_trends":
        # 1º radar viral (Shorts em alta no nicho), 2º Google Trends, 3º mais vendidos.
        products = []
        if os.getenv("SHOPEE_VIRAL_RADAR", "1").strip() != "0":
            from datetime import datetime
            from zoneinfo import ZoneInfo
            date = args.date or datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m-%d")
            viral, checked_viral = fetch_viral_products(app_id, app_secret, date)
            if viral:
                # Reserva: se todos os virais já saíram neste mês, o horário usa os mais vendidos.
                backup = fetch_products(keyword, app_id, app_secret, sort_type=2)
                # Ordem: produto exato do Short viral (link) > nome do produto no título > reserva.
                linked = [p for p in viral if p.get("viral_match") == "link"]
                titled = [p for p in viral if p.get("viral_match") != "link"]
                products = (rank_products(linked, learnings=learnings) + rank_products(titled, learnings=learnings)
                            + rank_products(backup, learnings=learnings))
        discovery_mode = "viral_radar_crosschecked"
        if not products:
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
    if discovery_mode == "viral_radar_crosschecked":
        seen_ids: set[str] = set()
        products = [p for p in products if not (str(p.get("item_id")) in seen_ids or seen_ids.add(str(p.get("item_id"))))]
    else:
        products = rank_products(products, mode="newest" if discovery_mode == "shopee_recent" else "best",
                                 learnings=learnings)
    print(f"DISCOVERY_ROTATION: slot={args.slot}; mode={discovery_mode}; keyword={keyword}")
    for product in products[:5]:
        print(
            "TOP_PRODUCT: "
            f"score={product.get('quality_score')} sales={product.get('sales')} "
            f"rating={product.get('rating')} commission={product.get('commission_rate')} "
            f"offer_start={product.get('offer_start_time')} "
            f"viral={(product.get('viral_reference') or {}).get('views_per_hour')} "
            f"learning={product.get('learning_boost')} "
            f"| {str(product.get('name'))[:80]}"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ok": True,
        "source": "Shopee Affiliate API productOfferV2",
        "keyword": keyword,
        "discovery_mode": discovery_mode,
        "google_trends_topics_checked": checked_trends,
        "viral_topics_checked": checked_viral,
        "products": products,
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SHOPEE_OFFICIAL_API_OK: {len(products)} ofertas válidas; keyword={keyword}")


if __name__ == "__main__":
    main()
