"""Download only the fixed catalogue photo URLs, validate and resize for local serving."""
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests
from PIL import Image, ImageOps

root = Path(__file__).resolve().parents[1]
items = json.loads((root / "services/noel_catalogue.json").read_text(encoding="utf-8"))
folder = root / "static/noel2026"
folder.mkdir(parents=True, exist_ok=True)
Image.MAX_IMAGE_PIXELS = 30_000_000

def download(g):
    if not re.fullmatch(r"[a-z0-9-]+", g["id"]):
        raise ValueError("Invalid catalogue ID")
    filename=folder/(g["id"]+".jpg")
    try:
        # Fixed, reviewed merchant/CDN URLs, never data supplied by visitors.
        with requests.get(g["image"], headers={"User-Agent":"Mozilla/5.0", "Referer":g["url"]}, timeout=(5,12), stream=True) as response:
            response.raise_for_status()
            chunks=[]; total=0
            for chunk in response.iter_content(65536):
                total+=len(chunk)
                if total>15_000_000:
                    raise ValueError("Image too large")
                chunks.append(chunk)
        with Image.open(io.BytesIO(b"".join(chunks))) as image:
            image=ImageOps.exif_transpose(image).convert("RGBA")
            if min(image.size)<100: raise ValueError("Image too small")
            image.thumbnail((1000,1000),Image.Resampling.LANCZOS)
            bg=Image.new("RGB",image.size,"white")
            bg.paste(image,mask=image.getchannel("A"))
            bg.save(filename,"JPEG",quality=88,optimize=True)
        return (g["id"],True,"OK")
    except Exception as exc:
        return (g["id"],False,type(exc).__name__)

with ThreadPoolExecutor(max_workers=6) as pool:
    results=list(pool.map(download,items))
for gift,ok,reason in results:
    print(gift, "OK" if ok else "FAILED", reason)
print(f"Downloaded {sum(ok for _,ok,_ in results)}/{len(results)} photos")
