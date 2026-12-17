#!/usr/bin/env python3
"""Vitrine estática (GitHub Pages) dos vídeos do canal — SEO para o Google.

Uma página por produto, com o vídeo do YouTube incorporado, texto, link de afiliado
(rel="sponsored") e dados estruturados VideoObject (schema.org), que o Google usa para
mostrar o vídeo nos resultados. Também gera páginas por categoria, sitemap.xml (com
extensão de vídeo), robots.txt e a chave do IndexNow (Bing/Yandex).

Fonte: marcadores do ledger (arquivo do mês no GitHub Releases) dos vídeos públicos.
Estilo do canal: laranja Shopee, sem preço nem promessa.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "affiliate"))

PAGES_URL = "https://marketingdigitalmkt24-code.github.io/youtube-shopee-automacao/"
SITE_URL = os.getenv("SHOPEE_PAGES_URL") or PAGES_URL


def resolve_site_url(pages_url: str = PAGES_URL) -> str:
    """Domínio próprio (ex.: achadinhosnainternet.online) configurado em Settings → Pages faz o
    github.io redirecionar (301) para ele; nesse caso canonical, sitemap e JSON-LD usam o domínio."""
    try:
        response = requests.head(pages_url, timeout=10, allow_redirects=False)
    except requests.RequestException:
        return pages_url
    location = response.headers.get("Location", "") if response.status_code in (301, 302, 308) else ""
    match = re.match(r"^https?://([^/]+)", location)
    if not match or match.group(1).endswith("github.io"):
        return pages_url
    return f"https://{match.group(1)}/"
CHANNEL_URL = "https://www.youtube.com/channel/UC3LvNIrhBVC-BLrbQFjNjfA"
INDEXNOW_KEY = "a6c1f3e98b2d4c7fa1e05d9b8c3f72e4"
MARKER_RE = re.compile(r"^(?:short-)?(\d{4}-\d{2}-\d{2})-slot-(\d{2})-product-(\d+)\.json$")


def slugify(text: str) -> str:
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", plain.lower())).strip("-")[:70] or "produto"


def e(text) -> str:
    return html.escape(str(text or ""), quote=True)


# ------------------------------------------------------------------ dados (ledger)

def ledger_markers(months: int = 6) -> list[dict]:
    from video_common import API, github_session

    repository, session = github_session()
    releases, page = [], 1
    while True:
        response = session.get(f"{API}/repos/{repository}/releases", params={"per_page": 100, "page": page}, timeout=30)
        response.raise_for_status()
        batch = response.json()
        releases += [r for r in batch if str(r.get("tag_name", "")).startswith("youtube-affiliate-shopee-")]
        if len(batch) < 100:
            break
        page += 1
    releases = sorted(releases, key=lambda r: r["tag_name"], reverse=True)[:months]
    markers = []
    for release in releases:
        page = 1
        while True:
            response = session.get(f"{API}/repos/{repository}/releases/{release['id']}/assets",
                                   params={"per_page": 100, "page": page}, timeout=30)
            response.raise_for_status()
            assets = response.json()
            for asset in assets:
                if not MARKER_RE.match(asset.get("name", "")):
                    continue
                body = session.get(asset["url"], headers={"Accept": "application/octet-stream"}, timeout=30)
                if body.ok:
                    try:
                        markers.append(json.loads(body.content.decode("utf-8")))
                    except ValueError:
                        pass
            if len(assets) < 100:
                break
            page += 1
    return markers


def build_entries(markers: list[dict]) -> list[dict]:
    """Um item por produto (vídeo horizontal preferido; senão o Short)."""
    by_product: dict[str, dict] = {}
    for marker in markers:
        if marker.get("privacy_status") != "public" or not marker.get("video_id"):
            continue
        product = str(marker.get("content_id") or "")
        is_short = marker.get("format") == "short"
        current = by_product.get(product)
        if current and (current["is_short"] is False or is_short):
            continue
        site = marker.get("site") or {}
        title = str(marker.get("title") or "").replace("#shorts", "").strip()
        name = site.get("name") or re.split(r"\s+da Shopee", title)[0] or title
        by_product[product] = {
            "product_id": product, "video_id": marker["video_id"], "is_short": is_short,
            "title": title, "name": name, "category": site.get("category") or "achadinhos shopee",
            "affiliate_url": site.get("affiliate_url") or "", "summary": site.get("summary") or "",
            "tags": site.get("tags") or [], "date": str(marker.get("date") or ""),
            "uploaded_at": marker.get("uploaded_at") or f"{marker.get('date')}T12:00:00Z",
        }
    entries = sorted(by_product.values(), key=lambda item: item["uploaded_at"], reverse=True)
    for entry in entries:
        entry["slug"] = f"{slugify(entry['name'])}-{entry['product_id']}"
        entry["category_slug"] = slugify(entry["category"])
    return entries


AFFILIATE_RE = re.compile(r"https://(?:s\.shopee\.com\.br|shope\.ee|shopee\.com\.br)/[^\s)\]]+")


def enrich_from_youtube(entries: list[dict]) -> int:
    """Páginas antigas (marcador sem "site"): link de afiliado e texto vêm da descrição do vídeo
    no YouTube (1ª linha = link de afiliado). Custo: 1 unidade de cota a cada 50 vídeos."""
    missing = [entry for entry in entries if not entry["affiliate_url"] or not entry["summary"]]
    if not missing or not os.getenv("YOUTUBE_REFRESH_TOKEN_SHOPEE"):
        return 0
    sys.path.insert(0, str(ROOT / "seo"))
    from seo_performance_review import access_token

    headers = {"Authorization": f"Bearer {access_token('YOUTUBE_REFRESH_TOKEN_SHOPEE')}"}
    filled = 0
    for start in range(0, len(missing), 50):
        batch = missing[start:start + 50]
        response = requests.get("https://www.googleapis.com/youtube/v3/videos", headers=headers, timeout=30,
                                params={"part": "snippet", "id": ",".join(e["video_id"] for e in batch)})
        response.raise_for_status()
        details = {item["id"]: item["snippet"] for item in response.json().get("items", [])}
        for entry in batch:
            snippet = details.get(entry["video_id"])
            if not snippet:
                continue
            description = str(snippet.get("description") or "")
            link = AFFILIATE_RE.search(description.split("\n", 1)[0]) or AFFILIATE_RE.search(description)
            if link and not entry["affiliate_url"]:
                entry["affiliate_url"] = link.group(0).rstrip(".,;")
                filled += 1
            if not entry["summary"]:
                entry["summary"] = description[:1500]
            if not entry["tags"]:
                entry["tags"] = list(snippet.get("tags") or [])[:12]
            parts = str(snippet.get("title") or "").replace("#shorts", "").rsplit("|", 1)
            if entry["category"] == "achadinhos shopee" and len(parts) == 2 and parts[1].strip():
                entry["category"] = parts[1].strip().lower()
                entry["category_slug"] = slugify(entry["category"])
    print(f"SITE_ENRICHED_FROM_YOUTUBE: {filled} links de afiliado recuperados")
    return filled


def clean_summary(text: str) -> list[str]:
    """Parágrafos úteis da descrição do YouTube (sem links, hashtags e avisos repetidos)."""
    keep = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or "http" in line or line.startswith("#") or line.isupper():
            continue
        keep.append(line)
    return keep[:10]


# ------------------------------------------------------------------ HTML

STYLE = """
:root{--orange:#ee4d2d;--orange2:#ff7337;--ink:#1f1f1f;--muted:#5f5f5f;--card:#fff;--bg:#fff6f2;--yellow:#ffd23f}
@media (prefers-color-scheme:dark){:root{--ink:#f3f3f3;--muted:#c9c9c9;--card:#1d1d1d;--bg:#121212}}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink);line-height:1.55}
header{background:linear-gradient(135deg,var(--orange),var(--orange2));color:#fff;padding:18px 16px}
header a{color:#fff;text-decoration:none;font-weight:800;font-size:1.25rem}
.badge{display:inline-block;background:var(--yellow);color:#1f1f1f;font-weight:800;border-radius:999px;padding:2px 10px;font-size:.8rem;margin-left:8px}
main{max-width:980px;margin:0 auto;padding:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:14px}
.card{background:var(--card);border-radius:14px;overflow:hidden;box-shadow:0 2px 10px rgba(0,0,0,.08);text-decoration:none;color:inherit;display:block}
.card img{width:100%;aspect-ratio:16/9;object-fit:cover;display:block}.card div{padding:10px 12px;font-weight:600}
.card small{display:block;color:var(--muted);font-weight:400}
.video{position:relative;padding-top:56.25%;border-radius:14px;overflow:hidden;background:#000}
.video.short{padding-top:177%;max-width:360px;margin:0 auto}
.video iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
.cta{display:inline-block;background:var(--orange);color:#fff;font-weight:800;padding:14px 22px;border-radius:999px;text-decoration:none;margin:14px 0}
.link{word-break:break-all}.link a{color:var(--orange);font-weight:700}
.cats a{display:inline-block;margin:4px 6px 4px 0;padding:6px 12px;border-radius:999px;background:var(--card);color:var(--orange);text-decoration:none;font-weight:600}
footer{color:var(--muted);font-size:.85rem;padding:24px 16px;text-align:center}
"""


def page(title: str, description: str, body: str, canonical: str, extra_head: str = "") -> str:
    verification = os.getenv("GOOGLE_SITE_VERIFICATION", "").strip()
    meta = f'<meta name="google-site-verification" content="{e(verification)}">' if verification else ""
    return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><meta name="description" content="{e(description[:155])}">
<meta name="robots" content="max-image-preview:large,max-video-preview:-1,max-snippet:-1">
<link rel="canonical" href="{e(canonical)}">{meta}
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(description[:155])}">
<meta property="og:url" content="{e(canonical)}"><meta property="og:type" content="website">
<style>{STYLE}</style>{extra_head}</head>
<body><header><a href="{e(SITE_URL)}">Achadinhos Shopee</a><span class="badge">ACHADINHO SHOPEE!</span></header>
<main>{body}</main>
<footer>Links de afiliado: podemos receber comissão por compras feitas pelos links, sem custo extra para você.
Preços e disponibilidade mudam: confira sempre no anúncio oficial. · <a href="{CHANNEL_URL}">Canal no YouTube</a></footer>
</body></html>
"""


def card(entry: dict, prefix: str = "") -> str:
    thumb = f"https://i.ytimg.com/vi/{entry['video_id']}/hqdefault.jpg"
    return (f'<a class="card" href="{prefix}p/{e(entry["slug"])}.html"><img loading="lazy" src="{thumb}" '
            f'alt="{e(entry["name"])} da Shopee"><div>{e(entry["name"])}<small>{e(entry["category"])}</small></div></a>')


def product_page(entry: dict, related: list[dict]) -> str:
    url = f"{SITE_URL}p/{entry['slug']}.html"
    title = f"{entry['name']} da Shopee — vídeo, fotos e onde comprar"
    paragraphs = clean_summary(entry["summary"]) or [
        f"Veja no vídeo {entry['name']}, um achadinho da Shopee na categoria {entry['category']}."]
    description = f"{entry['name']} da Shopee em vídeo. Veja detalhes, opções e onde consultar o preço e o frete para seu CEP."
    upload = entry["uploaded_at"] if "T" in entry["uploaded_at"] else f"{entry['uploaded_at']}T12:00:00Z"
    schema = {
        "@context": "https://schema.org", "@type": "VideoObject",
        "name": entry["title"] or entry["name"], "description": " ".join(paragraphs)[:900],
        "thumbnailUrl": [f"https://i.ytimg.com/vi/{entry['video_id']}/hqdefault.jpg"],
        "uploadDate": upload, "embedUrl": f"https://www.youtube.com/embed/{entry['video_id']}",
        "url": url, "inLanguage": "pt-BR",
        "keywords": ", ".join(entry["tags"][:10]),
    }
    breadcrumb = {
        "@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Achadinhos Shopee", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": entry["category"],
             "item": f"{SITE_URL}c/{entry['category_slug']}.html"},
            {"@type": "ListItem", "position": 3, "name": entry["name"], "item": url},
        ]}
    head = "".join(f'<script type="application/ld+json">{json.dumps(item, ensure_ascii=False)}</script>'
                   for item in (schema, breadcrumb))
    head += f'<meta property="og:image" content="https://i.ytimg.com/vi/{e(entry["video_id"])}/hqdefault.jpg">'
    has_link = entry["affiliate_url"].startswith("https://")
    cta = (f'<a class="cta" rel="sponsored nofollow noopener" target="_blank" href="{e(entry["affiliate_url"])}">'
           f'🛒 Ver {e(entry["name"])} na Shopee</a>' if has_link else "")
    link_line = (f'<p class="link">Link para comprar (Shopee): <a rel="sponsored nofollow noopener" target="_blank" '
                 f'href="{e(entry["affiliate_url"])}">{e(entry["affiliate_url"])}</a></p>' if has_link else "")
    body = (f'<p><a href="../index.html">Início</a> › <a href="../c/{e(entry["category_slug"])}.html">'
            f'{e(entry["category"])}</a></p><h1>{e(entry["name"])} da Shopee</h1>'
            f'<div class="video{" short" if entry["is_short"] else ""}"><iframe loading="eager" '
            f'src="https://www.youtube.com/embed/{e(entry["video_id"])}" title="{e(entry["title"])}" '
            f'allow="accelerometer; encrypted-media; picture-in-picture" allowfullscreen></iframe></div>{cta}{link_line}'
            + "".join(f"<p>{e(p)}</p>" for p in paragraphs) + cta
            + f'<h2>Mais achadinhos de {e(entry["category"])}</h2><div class="grid">'
            + "".join(card(item, "../") for item in related) + "</div>")
    return page(title, description, body, url, head)


def build(entries: list[dict], out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    (out / "p").mkdir(exist_ok=True)
    (out / "c").mkdir(exist_ok=True)
    urls = [SITE_URL]
    categories: dict[str, list[dict]] = {}
    for entry in entries:
        categories.setdefault(entry["category_slug"], []).append(entry)
    for entry in entries:
        related = [item for item in categories[entry["category_slug"]] if item is not entry][:6]
        (out / "p" / f"{entry['slug']}.html").write_text(product_page(entry, related), encoding="utf-8")
        urls.append(f"{SITE_URL}p/{entry['slug']}.html")
    cat_links = "".join(f'<a href="{{prefix}}c/{slug}.html">{e(items[0]["category"])} ({len(items)})</a>'
                        for slug, items in sorted(categories.items(), key=lambda kv: -len(kv[1])))
    for slug, items in categories.items():
        name = items[0]["category"]
        body = (f'<p><a href="../index.html">Início</a></p><h1>Achadinhos da Shopee: {e(name)}</h1>'
                f'<p>Vídeos com fotos oficiais e o link de cada produto de {e(name)} na Shopee.</p>'
                f'<div class="grid">{"".join(card(item, "../") for item in items)}</div>'
                f'<h2>Outras categorias</h2><p class="cats">{cat_links.replace("{prefix}", "../")}</p>')
        (out / "c" / f"{slug}.html").write_text(
            page(f"Achadinhos da Shopee: {name} — vídeos e links", f"Achadinhos da Shopee de {name}: vídeos e links.",
                 body, f"{SITE_URL}c/{slug}.html"), encoding="utf-8")
        urls.append(f"{SITE_URL}c/{slug}.html")
    home = (f'<h1>Achadinhos da Shopee em vídeo</h1><p>Produtos da Shopee com vídeo, fotos oficiais e link direto '
            f'para o anúncio. Novos achadinhos todos os dias.</p><p class="cats">{cat_links.replace("{prefix}", "")}</p>'
            f'<div class="grid">{"".join(card(item) for item in entries[:60])}</div>')
    (out / "index.html").write_text(page("Achadinhos da Shopee em vídeo — links e dicas",
                                         "Achadinhos da Shopee em vídeo, com fotos oficiais e link para o anúncio.",
                                         home, SITE_URL), encoding="utf-8")
    sitemap = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
               'xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">']
    by_url = {f"{SITE_URL}p/{entry['slug']}.html": entry for entry in entries}
    for url in urls:
        entry = by_url.get(url)
        sitemap.append(f"<url><loc>{e(url)}</loc>")
        if entry:
            sitemap.append(
                f"<video:video><video:thumbnail_loc>https://i.ytimg.com/vi/{entry['video_id']}/hqdefault.jpg"
                f"</video:thumbnail_loc><video:title>{e(entry['title'] or entry['name'])}</video:title>"
                f"<video:description>{e((clean_summary(entry['summary']) or [entry['name']])[0][:2000])}"
                f"</video:description><video:player_loc>https://www.youtube.com/embed/{entry['video_id']}"
                f"</video:player_loc></video:video>")
        sitemap.append("</url>")
    sitemap.append("</urlset>")
    (out / "sitemap.xml").write_text("\n".join(sitemap) + "\n", encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}sitemap.xml\n", encoding="utf-8")
    (out / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return urls


def ping_indexnow(urls: list[str]) -> None:
    host = re.sub(r"^https://([^/]+)/.*$", r"\1", SITE_URL)
    try:
        response = requests.post("https://api.indexnow.org/indexnow", json={
            "host": host, "key": INDEXNOW_KEY, "keyLocation": f"{SITE_URL}{INDEXNOW_KEY}.txt",
            "urlList": urls[:10000]}, timeout=20)
        print(f"INDEXNOW: HTTP {response.status_code} ({len(urls)} URLs)")
    except requests.RequestException as error:
        print(f"INDEXNOW_FAILED: {type(error).__name__}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("site-build"))
    parser.add_argument("--ping", action="store_true", help="avisar o IndexNow (Bing) das URLs")
    parser.add_argument("--ping-only", action="store_true", help="só avisar o IndexNow (lê o sitemap gerado)")
    args = parser.parse_args(argv)
    global SITE_URL
    if not os.getenv("SHOPEE_PAGES_URL"):
        SITE_URL = resolve_site_url()
    print(f"SITE_URL: {SITE_URL}")
    if args.ping_only:
        sitemap = (args.out / "sitemap.xml").read_text(encoding="utf-8")
        ping_indexnow(re.findall(r"<loc>([^<]+)</loc>", sitemap))
        return 0
    entries = build_entries(ledger_markers())
    try:
        enrich_from_youtube(entries)
    except Exception as error:  # sem YouTube a vitrine sai igual, só sem os links antigos
        print(f"SITE_ENRICH_SKIPPED: {str(error)[:160]}")
    urls = build(entries, args.out)
    print(f"SITE_BUILD_OK: {len(entries)} produtos | {len(urls)} URLs | {datetime.now(timezone.utc):%Y-%m-%d %H:%M}Z")
    if args.ping:
        ping_indexnow(urls)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
