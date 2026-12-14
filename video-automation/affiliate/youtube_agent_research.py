"""YouTube Agent Skill — pesquisa de busca + SEO por canal (título, descrição, tags).

Usa apenas sinais públicos de busca (autocomplete do YouTube e, se houver chave,
metadados públicos da Data API). Nunca baixa vídeo, áudio, thumbnail ou
transcrição de concorrentes.

O mesmo arquivo é usado nos 3 repositórios; cada canal tem um perfil em
CHANNEL_PROFILES. O aprendizado contínuo vem de video-automation/seo/
learnings-<canal>.json, gerado semanalmente por seo_performance_review.py a
partir do desempenho real dos vídeos publicados no próprio canal.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

CACHE_DIR = Path(os.getenv("YOUTUBE_AGENT_CACHE_DIR", "video-automation/cache/youtube-agent"))
LEARNINGS_DIR = Path(os.getenv(
    "YOUTUBE_SEO_LEARNINGS_DIR", str(Path(__file__).resolve().parents[1] / "seo")))
CACHE_TTL = 24 * 60 * 60
SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
VIDEO_URL = "https://www.googleapis.com/youtube/v3/videos"

TITLE_MAX = 100          # limite do YouTube
TITLE_VISIBLE = 70       # o que aparece inteiro na busca (desktop/celular)
TAGS_MAX_CHARS = 480     # limite do YouTube é 500 contando separadores
ABOVE_FOLD_CHARS = 150   # trecho da descrição exibido antes de "mais"

STOPWORDS = {
    "a", "o", "as", "os", "de", "do", "da", "dos", "das", "e", "em", "no", "na", "nos", "nas",
    "um", "uma", "para", "pra", "por", "com", "sem", "que", "como", "mais", "seu", "sua",
    "seus", "suas", "ao", "aos", "se", "ou", "the", "and", "for", "to", "of",
}

CHANNEL_PROFILES: dict[str, dict] = {
    "instagram": {
        "brand": "Agência MKT",
        "seeds": ["como ganhar seguidores no instagram", "seguidores instagram", "dicas instagram"],
        "anchors": {"instagram", "insta", "reels", "seguidores", "perfil", "bio", "stories",
                    "engajamento", "alcance", "curtidas", "visualizacoes", "story", "post", "feed"},
        # Buscas que o vídeo não atende (ou atenderia de forma enganosa).
        "banned": {"gratis", "gratuito", "hackear", "hack", "apk", "senha", "bot", "desbanir",
                   "excluir", "apagar", "denunciar", "espiar", "stalkear"},
        "hooks": ["(o que fazer)", "(erro comum)", "(passo a passo)", "(o que importa)", "(teste rápido)"],
    },
    "shopee": {
        "brand": "Achadinhos",
        "seeds": ["achadinhos shopee", "achadinhos da shopee"],
        "anchors": {"shopee", "achadinhos", "achadinho", "comprar", "vale", "pena", "review",
                    "barato", "original", "unboxing", "melhor"},
        "banned": {"golpe", "falsificado", "replica", "fake", "reclamacao", "reclame", "processo",
                   "roubo", "hackear", "gratis", "cupom"},
        "hooks": ["vale a pena?", "veja antes de comprar", "achadinho da Shopee"],
        # Ganchos dos 2 primeiros segundos dos Shorts/Reels (shorts.SHORT_HOOKS), medidos pelo título do Short.
        "short_hooks": ["olha esse achadinho", "você conhecia", "achei na shopee", "para tudo"],
        # Radar viral: buscas de Shorts do nicho (cada busca custa 100 unidades de cota).
        "viral_queries": ["achadinhos shopee", "achadinhos da shopee", "comprinhas shopee",
                          "achados shopee casa", "achadinhos shopee cozinha", "produtos virais shopee"],
        # Palavras do nicho que não identificam um produto (sobra o nome do produto).
        "viral_generic": {
            "achadinho", "achadinhos", "achado", "achados", "achei", "shopee", "shorts", "short",
            "comprinha", "comprinhas", "compra", "compras", "comprei", "comprar", "produto",
            "produtos", "viral", "virais", "viralizou", "melhores", "melhor", "top", "vendidos",
            "link", "bio", "descricao", "comentarios", "testei", "teste", "testando", "recebidos",
            "recebi", "unboxing", "review", "barato", "baratos", "barata", "baratinho", "utilidades",
            "utilidade", "coisas", "coisa", "essa", "esse", "isso", "esses", "essas", "voce",
            "vai", "vou", "amar", "amei", "precisa", "precisam", "ter", "casa", "cozinha",
            "lar", "parte", "part", "ate", "aqui", "olha", "olhem", "gente", "meu", "minha",
            "nao", "sim", "muito", "muita", "tudo", "todo", "toda", "nunca", "sempre", "hoje",
            "agora", "novo", "nova", "novos", "novas", "dica", "dicas", "favoritos", "favorito",
            "ideias", "ideia", "inteligente", "inteligentes", "incrivel", "incriveis", "perfeito",
            "perfeita", "util", "uteis", "facil", "pratico", "pratica", "vale", "pena", "real",
            "custa", "reais", "tiktok", "mercado", "livre", "amazon", "temu", "shein", "aliexpress",
            "brasil", "2024", "2025", "2026", "funciona", "presente", "presentes", "organizacao",
            "decoracao", "moda", "beleza", "achar", "acho", "esta", "estao", "fiz", "chegou",
            "veja", "ver", "antes", "depois", "melhorou", "mudou", "vida", "dia", "dias",
            # ganchos comuns de título (não são nome de produto)
            "aproveita", "aproveite", "pela", "pelas", "meus", "minhas", "qualquer", "lugar", "alem",
            "super", "lindo", "linda", "lindos", "virou", "rotina", "charme", "nem", "parecer",
            "parece", "outra", "outro", "sua", "seu", "suas", "seus", "deixa", "deixe", "cara",
            "protege", "proteja", "sem", "leva", "famosa", "famoso", "renovei", "salva", "salvam",
            "facilita", "facilitam", "familia", "espaco", "fortuna", "compre", "inutilidades",
            "aleatorias", "realmente", "deveria", "deveriam", "belezinha", "filha", "filho",
            "quarto", "banheiro", "sala", "faxina", "reforma", "reforme", "pensa", "pensam",
            "sofra", "mais", "fyp", "public", "onlinee", "online", "comprinhasonline", "acheinashopee",
            "dava", "nada", "usar", "quebra", "grupo", "vip", "promocao", "promocoes", "oferta",
            "ofertas", "desconto", "descontos", "cupons", "whatsapp", "telegram", "canal", "inscreva", "isso", "disso", "dessa", "desse", "nossa", "nossas",
        },
    },
    "vivaleve": {
        "brand": "VivaLeve",
        "seeds": ["receita fácil", "receitas práticas"],
        "anchors": {"receita", "receitas", "como", "fazer", "facil", "simples", "caseira",
                    "pratica", "rapida", "cardapio", "lanche", "almoco", "jantar", "cafe"},
        # Sem promessas de saúde não comprovadas no título/tags/descrição.
        "banned": {"emagrecer", "emagrece", "emagrecedor", "emagrecedora", "emagrecimento",
                   "detox", "secar", "seca", "barriga", "queima", "queimar", "gordura", "cura",
                   "curar", "milagre", "milagrosa", "milagroso", "remedio", "diabetes",
                   "diabetico", "diabeticos", "colesterol", "pressao", "inflamacao",
                   "anti-inflamatorio", "antiinflamatorio", "perder", "dieta"},
        "hooks": ["fácil", "simples", "caseira", "prática"],
    },
}


# --------------------------------------------------------------------------- texto

def normalize(text: str) -> str:
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", plain.lower())).strip()


def terms(text: str) -> list[str]:
    return [w for w in normalize(text).split() if len(w) > 2 and w not in STOPWORDS]


def profile(channel: str) -> dict:
    return CHANNEL_PROFILES.get(channel, {"brand": "", "seeds": [], "anchors": set(),
                                          "banned": set(), "hooks": []})


def has_banned(text: str, channel: str) -> bool:
    banned = profile(channel)["banned"]
    return any(word in banned for word in normalize(text).split())


def remove_banned_words(text: str, channel: str) -> str:
    """Remove termos proibidos do perfil (ex.: 'Emagrecedor') mantendo o resto do nome."""
    banned = profile(channel)["banned"]
    kept = [w for w in str(text).split() if normalize(w) not in banned]
    cleaned = " ".join(kept).strip(" -–—|,.;:")
    cleaned = re.sub(r"\s+(de|da|do|para|com|e|que)$", "", cleaned, flags=re.IGNORECASE)
    return cleaned or str(text).strip()


def trim_words(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0].rstrip(" ,.;:-–—|")
    for weak in (" de", " da", " do", " no", " na", " para", " e", " com", " em", " o", " a"):
        if cut.lower().endswith(weak):
            cut = cut[: -len(weak)]
    return cut


def hashtag(text: str) -> str:
    plain = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    tag = "".join(part.capitalize() for part in re.findall(r"[A-Za-z0-9]+", plain))[:40]
    return f"#{tag}" if tag else ""


def merge_search_phrase(subject: str, phrase: str) -> str:
    """Inclui no título as palavras buscadas que faltam, sem repetir o assunto.

    "Como aumentar as visualizações" + "visualizações nos Reels"
      -> "Como aumentar as visualizações nos Reels"
    """
    subject = " ".join(str(subject).split()).rstrip(" .:;")
    phrase_words = str(phrase).split()
    if not phrase_words:
        return subject
    subject_norm = set(normalize(subject).split())
    missing = [w for w in terms(phrase) if w not in subject_norm]
    if not missing:
        return subject
    last_match = -1
    for index, word in enumerate(phrase_words):
        if normalize(word) in subject_norm:
            last_match = index
    if last_match >= 0:
        tail = " ".join(phrase_words[last_match + 1:])
        return f"{subject} {tail}".strip()
    return f"{subject}: {phrase}"


# --------------------------------------------------------------------------- aprendizado

_LEARNINGS_MEMO: dict[str, dict] = {}
LEARNINGS_MAX_AGE = 4 * 24 * 60 * 60


def _refresh_learnings_live(channel: str, path: Path) -> dict:
    """Se o arquivo semanal estiver ausente/antigo e houver credenciais no job de publicação,
    recalcula os aprendizados na hora (o cron do GitHub nem sempre dispara)."""
    if os.getenv("YOUTUBE_SEO_AUTO_REVIEW", "true").strip().lower() == "false":
        return {}
    config_path = Path(__file__).resolve().parents[1] / "monitor" / "channel.json"
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        refresh_env = config["refresh_token_env"]
        if not (os.getenv(refresh_env) and os.getenv("YOUTUBE_CLIENT_ID") and os.getenv("YOUTUBE_CLIENT_SECRET")):
            return {}
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "seo"))
        import seo_performance_review as review
        data = review.summarize(review.fetch_videos(review.access_token(refresh_env), config["channel_id"]), channel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"YOUTUBE_SEO_LEARNINGS_REFRESHED: {data.get('videos_analyzed', 0)} vídeos analisados", flush=True)
        return data
    except Exception as exc:  # aprendizado é opcional: nunca bloqueia a publicação
        print(f"YOUTUBE_SEO_LEARNINGS_SKIPPED: {type(exc).__name__}", flush=True)
        return {}


def load_learnings(channel: str) -> dict:
    if channel in _LEARNINGS_MEMO:
        return _LEARNINGS_MEMO[channel]
    path = LEARNINGS_DIR / f"learnings-{channel}.json"
    data = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    try:
        generated = datetime.fromisoformat(str(data.get("generated_at"))).timestamp()
    except (TypeError, ValueError):
        generated = 0
    if time.time() - generated > LEARNINGS_MAX_AGE:
        data = _refresh_learnings_live(channel, path) or data
    _LEARNINGS_MEMO[channel] = data
    return data


def term_boost(text: str, learnings: dict) -> float:
    boosts = learnings.get("boost_terms") or {}
    weak = learnings.get("weak_terms") or {}
    return sum(float(boosts.get(t, 0)) + float(weak.get(t, 0)) for t in set(terms(text)))


def choose_variant(channel: str, options: list[str], seed: int, learnings: dict | None = None) -> str:
    """A/B contínuo: rotaciona variações até haver dados; depois usa a melhor em 3 de 4
    publicações e continua testando as outras na 4ª (exploração)."""
    if not options:
        return ""
    learnings = learnings if learnings is not None else load_learnings(channel)
    scores = learnings.get("hook_scores") or {}
    measured = {o: scores[o] for o in options if isinstance(scores.get(o), dict)
                and int(scores[o].get("videos", 0)) >= 3}
    if len(measured) == len(options) and seed % 4 != 0:
        return max(options, key=lambda o: float(measured[o].get("views_per_day", 0)))
    return options[seed % len(options)]


# --------------------------------------------------------------------------- pesquisa

def _key(value: str) -> str:
    return hashlib.sha256(value.casefold().encode("utf-8")).hexdigest()[:20]


def _autocomplete(seed: str) -> list[str]:
    # client=firefox devolve JSON simples: ["consulta", ["sugestão 1", ...]].
    # (client=youtube devolve JSONP, e o .json() falhava sempre.)
    response = requests.get(
        SUGGEST_URL,
        params={"client": "firefox", "ds": "yt", "hl": "pt-BR", "gl": "BR", "q": seed},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=10,
    )
    response.raise_for_status()
    text = response.content.decode("utf-8", errors="replace").strip()
    if not text.startswith("["):
        text = text[text.find("["):text.rfind("]") + 1]
    payload = json.loads(text)
    rows = payload[1] if len(payload) > 1 else []
    return [str(row[0] if isinstance(row, list) and row else row).strip() for row in rows]


def research_keyword(keyword: str, channel: str, max_competitors: int = 8,
                     extra_seeds: list[str] | None = None) -> dict:
    """Sinais de demanda do autocomplete do YouTube + metadados públicos opcionais."""
    keyword = re.sub(r"\s+", " ", str(keyword or "")).strip()[:160]
    if not keyword:
        return {"keyword": "", "suggestions": [], "competitors": [], "source": "none"}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"{channel}-{_key(keyword + '|' + '|'.join(extra_seeds or []))}.json"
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
    words = keyword.split()
    # Frase exata, cauda "como ...", variações curtas e as sementes do canal.
    seeds = list(dict.fromkeys(
        [keyword, f"como {keyword}" if not normalize(keyword).startswith("como ") else keyword,
         " ".join(words[:3]), " ".join(words[:2]), *(extra_seeds or []), *profile(channel)["seeds"]]
    ))
    errors = 0
    for seed in seeds:
        if len(result["suggestions"]) >= 24:
            break
        try:
            for value in _autocomplete(seed):
                if value and value not in result["suggestions"]:
                    result["suggestions"].append(value)
        except (requests.RequestException, ValueError, TypeError, IndexError):
            errors += 1
    result["suggestions"] = result["suggestions"][:30]
    if errors == len(seeds):
        result["autocomplete_error"] = "unavailable"

    api_key = os.getenv("YOUTUBE_DATA_API_KEY") or os.getenv("YOUTUBE_API_KEY")
    if api_key:
        try:
            response = requests.get(
                SEARCH_URL,
                params={"part": "snippet", "type": "video", "q": keyword, "regionCode": "BR",
                        "relevanceLanguage": "pt", "maxResults": min(max(int(max_competitors), 1), 10),
                        "order": "relevance", "key": api_key},
                timeout=12,
            )
            response.raise_for_status()
            items = response.json().get("items", [])
            ids = [v for v in (item.get("id", {}).get("videoId") for item in items) if v]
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
                    "video_id": video_id, "title": snippet.get("title", ""),
                    "channel_title": snippet.get("channelTitle", ""),
                    "published_at": snippet.get("publishedAt", ""),
                    "view_count": int(stat.get("viewCount", 0) or 0),
                })
            result["source"] = "youtube_autocomplete+data_api"
        except (requests.RequestException, ValueError, TypeError):
            result["data_api_error"] = "unavailable_or_quota_limited"

    cache.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


# --------------------------------------------------------------- radar viral

VIRAL_POLICY = "metadata_only_no_competitor_media_or_transcripts"


def oauth_access_token(refresh_env: str) -> str:
    """Token de acesso do próprio canal (escopo youtube.readonly basta para a busca)."""
    response = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YOUTUBE_CLIENT_ID"],
        "client_secret": os.environ["YOUTUBE_CLIENT_SECRET"],
        "refresh_token": os.environ[refresh_env],
        "grant_type": "refresh_token",
    }, timeout=20)
    response.raise_for_status()
    return response.json()["access_token"]


def youtube_getter(token: str = "", api_key: str = ""):
    """get(resource, params) -> JSON da Data API v3 (OAuth do canal ou chave de API)."""
    if not token and not api_key:
        raise RuntimeError("Radar viral sem credencial do YouTube.")

    def get(resource: str, params: dict) -> dict:
        query = dict(params)
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        else:
            query["key"] = api_key
        response = requests.get(f"https://www.googleapis.com/youtube/v3/{resource}",
                                params=query, headers=headers, timeout=15)
        response.raise_for_status()
        return response.json()
    return get


def _iso_seconds(value: str) -> int:
    match = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if not match:
        return 0
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def viral_shorts(channel: str, get, days: int = 7, per_query: int = 25, max_queries: int = 6,
                 min_views: int = 1000, exclude_channel_id: str = "", now: datetime | None = None) -> list[dict]:
    """Shorts do nicho que mais cresceram nos últimos `days` dias (views por hora).

    Lê apenas metadados públicos (título, canal, data, visualizações); nunca baixa vídeo,
    áudio, thumbnail ou transcrição. Custo: 100 unidades por busca + 1 por lote de detalhes.
    """
    from datetime import timedelta, timezone

    now = now or datetime.now(timezone.utc)
    after = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found: dict[str, dict] = {}
    queries = list(profile(channel).get("viral_queries", []))[:max(0, max_queries)]
    for query in queries:
        try:
            payload = get("search", {
                "part": "snippet", "type": "video", "q": query, "order": "viewCount",
                "publishedAfter": after, "regionCode": "BR", "relevanceLanguage": "pt",
                "videoDuration": "short", "maxResults": min(max(per_query, 1), 50),
            })
        except Exception as error:  # cota/rede: o radar é opcional
            print(f"VIRAL_RADAR_SEARCH_ERROR: {query!r}: {str(error)[:120]}", flush=True)
            continue
        for item in payload.get("items", []):
            video_id = (item.get("id") or {}).get("videoId")
            snippet = item.get("snippet") or {}
            if not video_id or snippet.get("channelId") == exclude_channel_id:
                continue
            found.setdefault(video_id, {
                "video_id": video_id, "title": snippet.get("title", ""),
                "channel_title": snippet.get("channelTitle", ""),
                "published_at": snippet.get("publishedAt", ""), "query": query,
            })
    ids = list(found)
    for start in range(0, len(ids), 50):
        try:
            detail = get("videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(ids[start:start + 50])})
        except Exception as error:
            print(f"VIRAL_RADAR_DETAIL_ERROR: {str(error)[:120]}", flush=True)
            continue
        for item in detail.get("items", []):
            row = found.get(item.get("id"))
            if row is not None:
                row["views"] = int((item.get("statistics") or {}).get("viewCount", 0) or 0)
                row["seconds"] = _iso_seconds((item.get("contentDetails") or {}).get("duration", ""))
                # Só o texto (nome do produto / link da loja); nada de mídia do vídeo.
                row["description"] = str((item.get("snippet") or {}).get("description", ""))[:800]
    result = []
    for row in found.values():
        try:
            published = datetime.fromisoformat(row["published_at"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        hours = max(1.0, (now - published).total_seconds() / 3600)
        views = int(row.get("views", 0))
        if views < min_views or not 0 < int(row.get("seconds", 0)) <= 180:
            continue
        row["views_per_hour"] = round(views / hours, 1)
        result.append(row)
    result.sort(key=lambda row: row["views_per_hour"], reverse=True)
    print(f"VIRAL_RADAR: queries={len(queries)} candidates={len(found)} shorts={len(result)}", flush=True)
    return result


SHOPEE_LINK_RE = re.compile(r"https?://(?:s\.shopee\.com\.br|shopee\.com\.br|shope\.ee)/[^\s)\]>\"']+", re.I)


def viral_shop_links(row: dict) -> list[str]:
    """Links da Shopee no título/descrição do Short viral (apontam para o produto exato)."""
    text = f"{row.get('title', '')}\n{row.get('description', '')}"
    return list(dict.fromkeys(link.rstrip(".,!;:") for link in SHOPEE_LINK_RE.findall(text)))[:3]


def viral_description_phrase(row: dict, channel: str) -> str:
    """Nome do produto na descrição (linhas sem link/hashtag), quando o título é só gancho."""
    for line in str(row.get("description", "")).splitlines()[:6]:
        line = SHOPEE_LINK_RE.sub(" ", line)
        phrase = viral_product_phrase(line, channel)
        if phrase:
            return phrase
    return ""


def viral_product_phrase(title: str, channel: str, max_words: int = 3) -> str:
    """Extrai o nome do produto do título de um Short viral ("" se não houver produto claro).

    Remove hashtags, emojis e as palavras genéricas do nicho; fica o trecho com mais
    palavras de produto (2 a `max_words` palavras seguidas, sem conectivos nas pontas).
    """
    generic = profile(channel).get("viral_generic", set()) | STOPWORDS | profile(channel)["banned"]
    text = re.sub(r"#\S+", " ", str(title or ""))
    best: list[str] = []
    for segment in re.split(r"[|!?.,:;()\[\]{}\"“”/\-–—+]+", text):
        run: list[str] = []
        runs: list[list[str]] = []
        for word in re.findall(r"[A-Za-zÀ-ÿ0-9]+", segment):
            plain = normalize(word)
            connector = plain in {"de", "da", "do", "para", "pra", "com", "em"}
            if connector and run:
                run.append(word.lower())
                continue
            if len(plain) < 3 or plain.isdigit() or plain in generic:
                if run:
                    runs.append(run)
                run = []
                continue
            run.append(word.lower())
        if run:
            runs.append(run)
        for candidate in runs:
            while candidate and normalize(candidate[-1]) in {"de", "da", "do", "para", "pra", "com", "em"}:
                candidate = candidate[:-1]
            content = [w for w in candidate if normalize(w) not in {"de", "da", "do", "para", "pra", "com", "em"}]
            if len(content) > len([w for w in best if normalize(w) not in {"de", "da", "do", "para", "pra", "com", "em"}]):
                best = candidate
    picked, content = [], 0
    for word in best:
        is_connector = normalize(word) in {"de", "da", "do", "para", "pra", "com", "em"}
        if not is_connector and content >= max_words:
            break
        picked.append(word)
        content += 0 if is_connector else 1
    while picked and normalize(picked[-1]) in {"de", "da", "do", "para", "pra", "com", "em"}:
        picked.pop()
    return " ".join(picked) if content >= 2 else ""


def relevant_suggestions(research: dict | None, primary: str, channel: str,
                         learnings: dict | None = None, limit: int = 15) -> list[str]:
    """Filtra e ordena as buscas reais do autocomplete pelo que o vídeo realmente atende."""
    learnings = learnings if learnings is not None else load_learnings(channel)
    year = str(datetime.now(ZoneInfo("America/Sao_Paulo")).year)
    primary_terms = set(terms(primary))
    anchors = profile(channel)["anchors"]
    scored = []
    for raw in (research or {}).get("suggestions", []):
        item = re.sub(r"\s+", " ", str(raw)).strip().lower()
        if not item or len(item) > 100 or has_banned(item, channel):
            continue
        years = re.findall(r"\b20\d\d\b", item)
        if years and any(y != year for y in years):
            continue  # ano antigo faz o vídeo parecer desatualizado
        item_terms = set(terms(item))
        overlap = len(primary_terms & item_terms)
        needed = min(2, len(primary_terms)) or 1
        anchored = bool(item_terms & anchors)
        if overlap < needed and not (overlap >= 1 and anchored):
            continue
        score = overlap * 3 + (5 if primary_terms <= item_terms else 0) + (1 if anchored else 0)
        score += term_boost(item, learnings) - len(item) / 60
        scored.append((score, item))
    ordered = [item for _, item in sorted(scored, key=lambda pair: -pair[0])]
    return list(dict.fromkeys(ordered))[:limit]


def long_tail_phrase(primary: str, suggestions: list[str], max_len: int = 60) -> str:
    """A busca real mais específica que contém todas as palavras principais (ou "")."""
    primary_terms = set(terms(primary))
    if not primary_terms:
        return ""
    candidates = [s for s in suggestions if primary_terms <= set(terms(s)) and len(s) <= max_len]
    return min(candidates, key=len) if candidates else ""


# --------------------------------------------------------------------------- montagem

def compose_title(core: str, suffix: str = "", hook: str = "", separator: str = " ") -> str:
    """Palavra-chave primeiro; o gancho só entra se o título couber na área visível."""
    core = " ".join(str(core).split())
    with_hook = f"{core}{separator}{hook}{suffix}" if hook else f"{core}{suffix}"
    if hook and len(with_hook) <= TITLE_VISIBLE + 5:
        return with_hook
    plain = f"{core}{suffix}"
    if len(plain) <= TITLE_MAX:
        return plain
    return f"{trim_words(core, TITLE_MAX - len(suffix))}{suffix}"


def build_tags(candidates: list[str], max_chars: int = TAGS_MAX_CHARS, max_tags: int = 30,
               channel: str | None = None) -> list[str]:
    tags, seen, total = [], set(), 0
    for raw in candidates:
        tag = re.sub(r"[<>,]", " ", str(raw or ""))
        tag = re.sub(r"\s+", " ", tag).strip()[:100]
        key = normalize(tag)
        if not tag or key in seen or (channel and has_banned(tag, channel)):
            continue
        cost = len(tag) + (2 if " " in tag else 0) + 1
        if total + cost > max_chars:
            continue
        seen.add(key)
        tags.append(tag)
        total += cost
        if len(tags) >= max_tags:
            break
    return tags


def hashtags_line(values: list[str], limit: int = 4) -> str:
    """YouTube mostra as 3 primeiras acima do título; mais de 15 invalida todas."""
    out = []
    for value in values:
        tag = value if str(value).startswith("#") else hashtag(value)
        if tag and tag.lower() not in {t.lower() for t in out}:
            out.append(tag)
    return " ".join(out[:limit])


def seo_audit(title: str, description: str, tags: list[str], primary: str,
              link: str = "", channel: str = "", suffix: str = "") -> dict:
    """Checklist de SEO do YouTube; registrado no metadata e no log de cada vídeo."""
    issues = []
    t_norm, d_norm = normalize(title), normalize(description)
    p_terms = terms(primary)
    first_line = str(description).strip().splitlines()[0] if str(description).strip() else ""
    above_fold = str(description)[:ABOVE_FOLD_CHARS]
    if not title or len(title) > TITLE_MAX:
        issues.append("título vazio ou acima de 100 caracteres")
    # O sufixo de marca pode ficar fora da área visível; o que importa é a parte inicial.
    visible = title[: -len(suffix)] if suffix and title.endswith(suffix) else title
    if len(visible) > TITLE_VISIBLE + 5:
        issues.append(f"título com {len(visible)} caracteres antes da marca (ideal ≤ {TITLE_VISIBLE})")
    if p_terms and not all(t in t_norm for t in p_terms):
        issues.append("palavra-chave principal incompleta no título")
    if p_terms and p_terms[0] not in normalize(title[:45]):
        issues.append("palavra-chave não está no início do título")
    if p_terms and not all(t in normalize(above_fold) for t in p_terms[:2]):
        issues.append("palavra-chave ausente nos primeiros 150 caracteres da descrição")
    if link and link not in above_fold and link not in first_line:
        issues.append("link de conversão fora da área visível da descrição")
    hashtags = re.findall(r"#\w+", str(description))
    if len(hashtags) > 15:
        issues.append("mais de 15 hashtags (YouTube ignora todas)")
    if len(str(description).split()) < 60:
        issues.append("descrição curta (menos de 60 palavras)")
    if not tags:
        issues.append("sem tags")
    if sum(len(t) + 1 for t in tags) > 500:
        issues.append("tags acima de 500 caracteres")
    if channel and (has_banned(title, channel) or has_banned(" ".join(tags), channel)):
        issues.append("termo proibido pelo perfil do canal no título/tags")
    if p_terms and not any(all(t in normalize(tag) for t in p_terms) for tag in tags):
        issues.append("palavra-chave principal ausente das tags")
    score = max(0, 100 - 12 * len(issues))
    return {"score": score, "issues": issues, "title_length": len(title),
            "tags_chars": sum(len(t) + 1 for t in tags), "hashtags": len(hashtags),
            "description_words": len(str(description).split()), "primary_keyword": primary}


def log_seo(audit: dict, research: dict | None = None) -> None:
    research = research or {}
    print(f"YOUTUBE_AGENT_RESEARCH: source={research.get('source')} "
          f"suggestions={len(research.get('suggestions', []))} "
          f"error={research.get('autocomplete_error') or research.get('data_api_error') or 'none'}",
          flush=True)
    print(f"YOUTUBE_SEO_SCORE: {audit['score']}/100"
          + (f" | pendências: {'; '.join(audit['issues'])}" if audit["issues"] else " | ok"), flush=True)


def views_per_day_lift(values: list[float], baseline: float) -> float:
    if not values or baseline <= 0:
        return 0.0
    return math.log2(max(sum(values) / len(values), 0.01) / baseline)
