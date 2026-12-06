"""Import product photos from fixed, product-specific merchant sources."""
import io
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
import requests
from PIL import Image, ImageOps

root = Path(__file__).resolve().parents[1]
catalogue = root / "services/noel_catalogue.json"
items = json.loads(catalogue.read_text(encoding="utf-8"))
folder = root / "static/noel2026"
folder.mkdir(parents=True, exist_ok=True)
Image.MAX_IMAGE_PIXELS = 30_000_000
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; ChristmasWishlist/1.0)"

def get(url):
    response = session.get(url, timeout=(10,20))
    response.raise_for_status()
    return response

class Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images=[]
        self.imgs=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="meta" and (a.get("property") or a.get("name")) in ("og:image","og:image:secure_url","twitter:image"):
            if a.get("content"): self.images.append(a["content"])
        if tag=="img":
            for k in ("data-src","src"):
                if a.get(k): self.imgs.append((a.get("alt",""),a[k]))

def page_photo(url, match=None):
    p=Meta()
    p.feed(get(url).text)
    if match:
        for alt,src in p.imgs:
            if all(word.lower() in alt.lower() for word in match):
                return urljoin(url,src)
    if p.images:
        return urljoin(url,p.images[0])
    raise ValueError("No matching photo found")

def shopify(g, variant=None):
    url=g["url"]
    origin=urlsplit(url)
    slug=origin.path.split("/products/")[-1]
    endpoint=f"{origin.scheme}://{origin.netloc}/products/{slug}.js"
    data=get(endpoint).json()
    if variant:
        v=next(x for x in data["variants"] if x["id"]==variant)
        if "orange" not in v["title"].lower():
            raise ValueError("Unexpected variant colour")
        img=v.get("featured_image")
        if isinstance(img,dict): img=img.get("src")
        if not img:
            media=v.get("featured_media") or {}
            img=(media.get("preview_image") or {}).get("src")
        if not img:
            raise ValueError("No orange variant photo")
        if isinstance(v.get("price"),int):
            g["price"]=v["price"]
            g["price_label"]=f'{v["price"]/100:.2f}'.replace(".",",")+" € / serviette"
    else:
        img=data.get("featured_image") or data["images"][0]
        if isinstance(data.get("price"),int):g["price"]=data["price"]
    if isinstance(img,dict): img=img.get("src")
    if not img:raise ValueError("No product photo")
    return urljoin(url,img)

def source(g):
    if g["id"]=="fermob-balad-orange":
        return g["image"]
    if g["id"]=="fermob-alto-orange":
        return page_photo("https://www.lecedrerouge.com/plateau-alto-de-fermob-orange-confite",("plateau","orange confite"))
    if g["id"]=="hippo-saint-tropez":
        try:return shopify(g)
        except Exception:return page_photo(g["url"],("saint-tropez",))
    if g["id"]=="classy-orange":
        try:return shopify(g,46380703973705)
        except Exception:
            # Only select an explicit orange image, never the default colour.
            p=Meta();p.feed(get(g["url"]).text)
            for alt,src in p.imgs:
                if "classy" in (alt+" "+src).lower() and "orange" in (alt+" "+src).lower():
                    return urljoin(g["url"],src)
            raise
    raise ValueError("Unknown ID")

for g in items:
    if g["id"] not in {"fermob-balad-orange","fermob-alto-orange","hippo-saint-tropez","classy-orange"}: continue
    try:
        url=source(g)
        if not url.startswith("https://"):raise ValueError("Non HTTPS photo")
        with session.get(url,headers={"Referer":g["url"]},timeout=(10,20),stream=True) as response:
            response.raise_for_status()
            content=bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content)>20_000_000:raise ValueError("Photo too large")
        with Image.open(io.BytesIO(content)) as im:
            im=ImageOps.exif_transpose(im).convert("RGBA")
            if min(im.size)<100:raise ValueError("Photo too small")
            im.thumbnail((1000,1000),Image.Resampling.LANCZOS)
            bg=Image.new("RGB",im.size,"white")
            bg.paste(im,mask=im.getchannel("A"))
            bg.save(folder/(g["id"]+".jpg"),"JPEG",quality=88,optimize=True)
        g["image"]=url
        print(g["id"],"OK",url)
    except Exception as exc:
        print(g["id"],"FAILED",type(exc).__name__,str(exc)[:300])
catalogue.write_text(json.dumps(items,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
