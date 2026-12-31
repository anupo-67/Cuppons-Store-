"""Locally rendered Telegram covers, shared by items from the same brand."""
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
import json
import re
from pathlib import Path
import unicodedata

from aiogram.types import BufferedInputFile
from PIL import Image, ImageDraw, ImageFont

import theme

_DIR = Path(__file__).parent / "product_art"
# The separate Eleven sheet distinguishes the reader app from the voice service.
_TILES = {
    slug: (sheet, index)
    for sheet in ("brands", "eleven")
    for index, slug in enumerate(json.loads((_DIR / f"{sheet}.json").read_text()))
}
_LABELS = {
    "elevenreader": "ElevenReader", "elevenlabs": "ElevenLabs", "applemusic": "Apple Music",
    "capcut": "CapCut", "ilovepdf": "iLovePDF", "jetbrains": "JetBrains", "edx": "edX",
    "pdf2go": "PDF2Go", "pocketfm": "Pocket FM", "muse": "Muse AI", "popvpn": "PopVPN",
    "hma": "HMA", "microsoftoutlook": "Outlook", "openai": "OpenAI", "primevideo": "Prime Video",
    "protonvpn": "Proton VPN", "nordvpn": "NordVPN", "expressvpn": "ExpressVPN",
    "linkedin": "LinkedIn", "youtube": "YouTube", "google": "Google Veo",
}
_ids = OrderedDict()


# Explicit alias boundaries keep short brand names out of unrelated products.
BRAND_KEYS = {
    "chatgpt": "openai", "openai": "openai", "codex": "codex", "grok": "grok",
    "apple music": "applemusic", "applemusic": "applemusic", "steam": "steam", "spotify": "spotify",
    "edx": "edx", "eleven reader": "elevenreader", "elevenreader": "elevenreader",
    "elevenlabs": "elevenlabs", "eleven labs": "elevenlabs",
    "gana": "gaana", "gaana": "gaana", "hotmail": "microsoftoutlook", "outlook": "microsoftoutlook",
    "ilovepdf": "ilovepdf", "ilove pdf": "ilovepdf", "i love pdf": "ilovepdf",
    "jetbrains": "jetbrains", "pdf go": "pdf2go", "pdf2go": "pdf2go", "pdfgo": "pdf2go",
    "pocket fm": "pocketfm", "pocketfm": "pocketfm", "scribd": "scribd", "veo": "google",
    "linkedin": "linkedin", "adobe": "adobe", "coursera": "coursera", "duolingo": "duolingo",
    "notion": "notion", "udemy": "udemy", "windows": "windows", "prime video": "primevideo",
    "amazon prime": "primevideo", "primevideo": "primevideo", "express vpn": "expressvpn",
    "expressvpn": "expressvpn", "hma": "hma", "nord vpn": "nordvpn", "nordvpn": "nordvpn",
    "pop vpn": "popvpn", "popvpn": "popvpn", "surfshark": "surfshark", "claude": "claude",
    "gemini": "gemini", "muse ai": "muse", "museai": "muse", "unity": "unity", "canva": "canva",
    "capcut": "capcut", "cap cut": "capcut", "figma": "figma", "microsoft": "microsoft",
    "office": "microsoft", "proton vpn": "protonvpn", "protonvpn": "protonvpn",
    "crunchy roll": "crunchyroll", "crunchyroll": "crunchyroll", "youtube": "youtube",
    "netflix": "netflix", "telegram": "telegram", "instagram": "instagram", "binance": "binance",
}
_BRAND_PATTERN = re.compile(r"(?<![a-z0-9])(" + "|".join(map(re.escape, sorted(BRAND_KEYS, key=len, reverse=True))) + r")(?![a-z])")


def brand_keyword(p):
    name = unicodedata.normalize("NFKC", str(p.get("name") or "")).lower()
    name = re.sub(r"[\s_-]+", " ", name).strip()
    for bad, good in theme.TYPOS.items():
        name = name.replace(bad, good)
    if re.search(r"\bchat ?gpt\b", name):
        return "chatgpt"
    if name == "1 link":
        raw = p.get("raw") or {}
        description = str(p.get("desc") or raw.get("description") or raw.get("short_description") or raw.get("desc") or "")
        if re.search(r"\bcrunchy ?roll\b", description, re.I):
            return "crunchyroll"
    match = _BRAND_PATTERN.search(name)
    return match.group(1) if match else None


def identity(p):
    keyword = brand_keyword(p)
    slug = BRAND_KEYS.get(keyword)
    if slug in _TILES:
        return slug, "ChatGPT" if keyword == "chatgpt" else _LABELS.get(slug, slug.title())
    name = unicodedata.normalize("NFKC", str(p.get("name") or "")).strip()
    return "", name[:24] or "Product"


@lru_cache(maxsize=2)
def _sheet(name):
    with Image.open(_DIR / f"{name}.png") as image:
        return image.convert("RGBA")


def _logo(slug):
    sheet, i = _TILES[slug]
    x, y = i % 8 * 100, i // 8 * 100
    return _sheet(sheet).crop((x, y, x+100, y+100)).resize((144, 144), Image.Resampling.LANCZOS)


def _font(size):
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=120)
def _cover(slug, title):
    image = Image.new("RGB", (900, 284), "#062d27")
    draw = ImageDraw.Draw(image)
    for x in range(470, 1150, 17):
        draw.ellipse((x, -195, x+540, 415), outline="#165447", width=1)
    draw.rounded_rectangle((63, 51, 245, 233), radius=49, fill="#fffdf5")
    if slug:
        logo = _logo(slug)
        image.paste(logo, (82, 70), logo)
    else:
        # Unknown products get a neutral ticket instead of a guessed brand.
        draw.rounded_rectangle((92, 99, 216, 185), radius=14, fill="#106858")
        for x in (92, 216):
            draw.ellipse((x-10, 132, x+10, 152), fill="#fffdf5")
        for y in range(105, 180, 16):
            draw.line((175, y, 175, y+8), fill="#fffdf5", width=3)
        draw.text((135, 144), "C", font=_font(48), fill="#fffdf5", anchor="mm")
    draw.text((291, 71), "C U P P O N'S   S T O R E", font=_font(24), fill="#F2D289")
    size = 65
    while size > 26 and draw.textlength(title, font=_font(size)) > 538:
        size -= 3
    draw.text((290, 138), title, font=_font(size), fill="#FFFDF3", anchor="lm", stroke_width=1)
    draw.rounded_rectangle((293, 207, 384, 211), radius=2, fill="#EEC272")
    out = BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


class Cover(BufferedInputFile):
    def __init__(self, identity):
        self.identity = identity
        super().__init__(_cover(*identity), filename="product.jpg")


def photo(p, *, refresh=False):
    key = identity(p)
    if refresh:
        _ids.pop(key, None)
    return _ids.get(key) or Cover(key)


def remember(src, file_id):
    if isinstance(src, Cover):
        _ids[src.identity] = file_id
        if len(_ids) > 256:
            _ids.popitem(last=False)
