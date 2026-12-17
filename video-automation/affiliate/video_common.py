#!/usr/bin/env python3
"""Shared free video-rendering and private YouTube idempotency helpers."""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 1920, 1080
API = "https://api.github.com"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def get_font(size: int, bold: bool = False):
    path = BOLD if bold else FONT
    if not Path(path).exists():
        path = "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
    return ImageFont.truetype(path, size=size)


def wrap_text(draw, text: str, font, max_width: int) -> list[str]:
    lines, line = [], ""
    for word in str(text).split():
        candidate = (line + " " + word).strip()
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            line = candidate
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def gradient_background(top=(16, 24, 39), bottom=(36, 54, 79)):
    image = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(image)
    for y in range(H):
        t = y / max(1, H - 1)
        color = tuple(round(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        draw.line((0, y, W, y), fill=color)
    return image


def draw_wrapped(draw, text, x, y, font, fill, max_width, line_gap=12, max_lines=5):
    lines = wrap_text(draw, text, font, max_width)[:max_lines]
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill, stroke_width=1, stroke_fill=(0, 0, 0))
        y += font.size + line_gap
    return y


def build_srt(text: str, duration: float, output: Path):
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    if not sentences:
        sentences = [text.strip()]
    weights = [max(1, len(part.split())) for part in sentences]
    total = sum(weights)
    start = 0.0
    rows = []
    for index, (sentence, weight) in enumerate(zip(sentences, weights), start=1):
        end = duration if index == len(sentences) else start + max(1.8, duration * weight / total)
        end = min(duration, end)
        def stamp(value):
            ms = int(round(value * 1000))
            h, ms = divmod(ms, 3_600_000)
            m, ms = divmod(ms, 60_000)
            s, ms = divmod(ms, 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
        rows.append(f"{index}\n{stamp(start)} --> {stamp(end)}\n{sentence}\n")
        start = end
    output.write_text("\n".join(rows), encoding="utf-8")


def render_video(scene: Path, audio: Path, subtitles: Path, output: Path):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        capture_output=True, text=True, check=True,
    )
    duration = float(probe.stdout.strip())
    if duration < 8:
        raise RuntimeError("Narração muito curta para um vídeo útil.")
    subtitle_path = str(subtitles.resolve()).replace(":", "\\:")
    vf = (
        "zoompan=z='min(zoom+0.00035,1.06)':d=1:s=1920x1080:fps=30,"
        f"subtitles=filename='{subtitle_path}':force_style='FontName=DejaVu Sans,FontSize=22,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00101010,BorderStyle=1,Outline=3,"
        "Shadow=1,Alignment=2,MarginV=58'"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(scene),
        "-i", str(audio), "-vf", vf, "-t", f"{duration:.3f}", "-shortest",
        "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output),
    ], check=True)
    if not output.is_file() or output.stat().st_size < 100_000:
        raise RuntimeError("O MP4 gerado está ausente ou abaixo do tamanho mínimo.")
    return duration


def make_thumbnail(scene: Path, title: str, output: Path, brand: str, accent=(255, 145, 55)):
    with Image.open(scene) as source:
        image = source.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((32, 28, 430, 95), radius=18, fill=(255, 255, 255))
    draw.text((54, 39), brand[:28], font=get_font(34, True), fill=(20, 30, 44))
    draw.rounded_rectangle((34, 490, 1246, 686), radius=28, fill=(5, 10, 20), outline=accent, width=4)
    f = get_font(48, True)
    lines = wrap_text(draw, title.upper(), f, 1120)
    while len(lines) > 3 and f.size > 32:
        f = get_font(f.size - 4, True)
        lines = wrap_text(draw, title.upper(), f, 1120)
    y = 520
    for line in lines[:3]:
        draw.text((70, y), line, font=f, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
        y += f.size + 8
    image.save(output, "JPEG", quality=94, optimize=True)


def github_session():
    repository = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if not repository or not token:
        raise RuntimeError("GITHUB_REPOSITORY e GITHUB_TOKEN são obrigatórios para proteção contra duplicidade.")
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    return repository, session


def find_monthly_release(channel: str, date: str, create: bool = False):
    repository, session = github_session()
    tag = f"youtube-affiliate-{channel}-{date[:7]}"
    page = 1
    release = None
    while True:
        response = session.get(f"{API}/repos/{repository}/releases", params={"per_page": 100, "page": page}, timeout=30)
        response.raise_for_status()
        items = response.json()
        matches = [item for item in items if item.get("tag_name") == tag and item.get("draft")]
        if matches:
            release = max(matches, key=lambda item: item.get("created_at", ""))
            break
        if len(items) < 100:
            break
        page += 1
    if release is None and create:
        response = session.post(
            f"{API}/repos/{repository}/releases",
            json={
                "tag_name": tag,
                "target_commitish": os.getenv("GITHUB_SHA", "main"),
                "name": f"YouTube {channel} — arquivo {date[:7]}",
                "body": f"Arquivo privado de idempotência da automação do canal {channel}.",
                "draft": True,
                "prerelease": True,
            },
            timeout=30,
        )
        response.raise_for_status()
        release = response.json()
    return repository, session, release


def list_release_assets(session, repository: str, release: dict) -> list[dict]:
    assets = []
    page = 1
    while True:
        response = session.get(
            f"{API}/repos/{repository}/releases/{release['id']}/assets",
            params={"per_page": 100, "page": page}, timeout=30,
        )
        response.raise_for_status()
        batch = response.json()
        assets.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return assets


def carousel_ids(session, assets: list[dict]) -> set[str]:
    """Todos os produtos dos carrosséis do mês, inclusive os slides secundários."""
    ids = set()
    for asset in assets:
        if not re.fullmatch(r"instagram-extra-\d{4}-\d{2}-\d{2}-\d+-carousel-item-\d+\.json", asset.get("name", "")):
            continue
        label = asset.get("label") or ""
        if re.fullmatch(r"items:\d+(?:,\d+)*", label):
            ids.update(label[6:].split(","))
        elif asset.get("url"):
            # Carrosséis antigos guardavam a lista apenas dentro do JSON.
            response = session.get(asset["url"], headers={"Accept": "application/octet-stream"}, timeout=30)
            response.raise_for_status()
            ids.update(str(x) for x in response.json().get("items", []) if str(x).isdigit())
    return ids


def used_content_ids(channel: str, date: str, prefix: str) -> set[str]:
    repository, session, release = find_monthly_release(channel, date, create=False)
    if release is None and channel!="shopee":
        return set()
    result = set()
    kinds = "(?:product|item)" if channel == "shopee" and prefix == "product" else re.escape(prefix)
    assets = list_release_assets(session, repository, release) if release else []
    if channel == "shopee" and prefix == "product":
        # Include earlier monthly ledgers and rollover releases.
        page=1
        while True:
            resp=session.get(f"{API}/repos/{repository}/releases",params={"per_page":100,"page":page},timeout=30)
            resp.raise_for_status()
            rows=resp.json()
            for prev in rows:
                if prev["id"]!=(release or {}).get("id") and str(prev.get("tag_name","")).startswith("youtube-affiliate-shopee-"):
                    assets.extend(list_release_assets(session,repository,prev))
            if len(rows)<100:
                break
            page+=1
        result.update(carousel_ids(session, assets))
    for asset in assets:
        match = re.search(rf"-{kinds}-([A-Za-z0-9_-]+)\.json$", asset.get("name", ""))
        if match:
            result.add(match.group(1))
    return result


def upload_release_marker(channel: str, date: str, marker_name: str, payload: dict):
    repository, session, release = find_monthly_release(channel, date, create=True)
    assets = list_release_assets(session, repository, release)
    if marker_name in {item.get("name") for item in assets}:
        print(f"YOUTUBE_SKIP_DUPLICATE: {marker_name}", flush=True)
        return False
    upload_url = release["upload_url"].split("{", 1)[0] + "?name=" + quote(marker_name, safe="")
    if marker_name.startswith("instagram-extra-") and "-carousel-item-" in marker_name:
        items = [str(x) for x in payload.get("items", []) if str(x).isdigit()]
        if items:
            upload_url += "&label=" + quote("items:" + ",".join(items), safe="")
    response = session.post(
        upload_url, headers={"Content-Type": "application/json"},
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), timeout=60,
    )
    response.raise_for_status()
    print(f"PRIVATE_UPLOAD_LEDGER_OK: {marker_name}", flush=True)
    return True


def read_release_json(channel: str, date: str, name: str) -> dict | None:
    """Lê um JSON guardado no arquivo do mês (ex.: cache diário do radar viral)."""
    repository, session, release = find_monthly_release(channel, date, create=False)
    if release is None:
        return None
    for asset in list_release_assets(session, repository, release):
        if asset.get("name") == name:
            response = session.get(asset["url"], headers={"Accept": "application/octet-stream"}, timeout=60)
            response.raise_for_status()
            return json.loads(response.content.decode("utf-8"))
    return None


def release_marker_exists(channel: str, date: str, marker_name: str) -> bool:
    repository, session, release = find_monthly_release(channel, date, create=False)
    if release is None:
        return False
    return marker_name in {
        item.get("name") for item in list_release_assets(session, repository, release)
    }


def slot_production_markers(channel: str, date: str, slot: int, kind: str = "") -> list[str]:
    """Marcadores públicos já registrados para o horário (testes privados começam com "test-").

    kind="short" lista os Shorts do horário ("short-AAAA-MM-DD-slot-NN-..."), que nunca
    contam como o vídeo principal do horário.
    """
    repository, session, release = find_monthly_release(channel, date, create=False)
    if release is None:
        return []
    prefix = (f"{kind}-" if kind else "") + f"{date}-slot-{int(slot):02d}-"
    return sorted(
        item.get("name", "") for item in list_release_assets(session, repository, release)
        if item.get("name", "").startswith(prefix)
    )


def media_quality_report(video: Path, duration: float) -> dict:
    """Mede tela preta e silêncio com FFmpeg (gratuito) para bloquear vídeos vazios ou mudos."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
         "-vf", "blackdetect=d=0.5:pix_th=0.08", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    log = result.stderr
    black = sum(float(value) for value in re.findall(r"black_duration:([0-9.]+)", log))
    mean = re.search(r"mean_volume:\s*(-?[0-9.]+|-inf) dB", log)
    mean_volume = float(mean.group(1)) if mean and mean.group(1) != "-inf" else -200.0
    return {
        "black_ratio": black / duration if duration > 0 else 1.0,
        "mean_volume_db": mean_volume,
    }


def assert_media_quality(video: Path, duration: float) -> dict:
    report = media_quality_report(video, duration)
    if report["black_ratio"] > 0.25:
        raise RuntimeError(f"Vídeo com tela preta/vazia em {report['black_ratio']:.0%} da duração.")
    if report["mean_volume_db"] < -45:
        raise RuntimeError(f"Narração ausente ou inaudível (volume médio {report['mean_volume_db']:.1f} dB).")
    print(f"MEDIA_QUALITY_OK: tela_preta={report['black_ratio']:.0%} volume_medio={report['mean_volume_db']:.1f}dB", flush=True)
    return report


def slot_marker_video_id(channel: str, date: str, slot: int, test: bool = False) -> str:
    """ID do vídeo principal já registrado no ledger para o horário (usado pelo Short)."""
    repository, session, release = find_monthly_release(channel, date, create=False)
    if release is None:
        return ""
    prefix = ("test-" if test else "") + f"{date}-slot-{int(slot):02d}-"
    for asset in sorted(list_release_assets(session, repository, release), key=lambda a: a.get("name", "")):
        if not asset.get("name", "").startswith(prefix):
            continue
        response = session.get(asset["url"], headers={"Accept": "application/octet-stream"}, timeout=30)
        response.raise_for_status()
        video_id = str(response.json().get("video_id") or "").strip()
        if video_id:
            return video_id
    return ""
