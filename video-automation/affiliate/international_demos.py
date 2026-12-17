"""Approved international affiliate clips, keyed by the Brazilian listing."""
from pathlib import Path
from functools import lru_cache
from urllib.parse import urlsplit
from datetime import date
import hashlib
import json
import re
import subprocess
import tempfile
import requests

ROOT=Path(__file__).resolve().parent/"approved_demos"
READY={}


@lru_cache(maxsize=1)
def catalog():
    path=ROOT/"international.json"
    return json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}


def approved(product):
    item=str(product.get("item_id",""))
    row=catalog().get(item)
    if not item.isdigit() or not isinstance(row,dict):
        return False
    if not row.get("shop_id") or str(row["shop_id"])!=str(product.get("shop_id")):
        return False
    if not row.get("rights_reference") or row.get("cleared_for_edits_and_ads_br") is not True:
        return False
    if not {"instagram","facebook","youtube"}.issubset(row.get("networks",[])):
        return False
    model=str(row.get("model","")).strip().casefold()
    if not model or not re.search(r"(?<!\w)"+re.escape(model)+r"(?!\w)",str(product.get("name","")).casefold()):
        return False
    try:
        if row.get("expires") and date.fromisoformat(row["expires"])<date.today():
            return False
        u=urlsplit(row["url"])
        return bool(u.scheme=="https" and u.hostname and not u.username and not u.password
                    and not u.query and u.port in (None,443)
                    and re.fullmatch("[a-f0-9]{64}",row["sha256"]))
    except (ValueError,KeyError,TypeError):
        return False


def prepare(product):
    if not approved(product):
        return
    item=str(product["item_id"])
    row=catalog()[item]
    try:
        import ipaddress,socket
        host=urlsplit(row["url"]).hostname
        if not all(ipaddress.ip_address(r[4][0]).is_global for r in socket.getaddrinfo(host,443)):
            raise ValueError("host")
        folder=Path(tempfile.mkdtemp(prefix="achadinhos-"))
        raw=folder/"supplier.mp4"
        out=folder/"demo.mp4"
        digest=hashlib.sha256()
        with requests.get(row["url"],timeout=(8,25),stream=True,allow_redirects=False) as response:
            if response.status_code!=200:
                raise ValueError("download")
            with raw.open("wb") as fp:
                for chunk in response.iter_content(262144):
                    if fp.tell()+len(chunk)>100_000_000:
                        raise ValueError("size")
                    digest.update(chunk)
                    fp.write(chunk)
        if digest.hexdigest()!=row["sha256"]:
            raise ValueError("changed file")
        subprocess.run(["ffmpeg","-nostdin","-v","error","-protocol_whitelist","file",
                        "-ss",str(max(0,float(row.get("start_seconds",0)))),"-i",str(raw),
                        "-map","0:v:0","-an","-sn","-dn","-map_metadata","-1","-t","25",
                        "-vf","fps=30,scale=1080:1080:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        "-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p",str(out)],
                       check=True,timeout=120,capture_output=True)
        seconds=float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration",
                                               "-of","csv=p=0",str(out)],timeout=10))
        if seconds<2:
            raise ValueError("short")
        READY[item]=out
        print(f"DEMO_APPROVED: {item} {seconds:.1f}s")
    except Exception as exc:
        print(f"DEMO_FALLBACK: {item} {type(exc).__name__}")
