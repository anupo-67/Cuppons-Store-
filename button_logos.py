"""Missing brand logos for Telegram store buttons. Never write to the admin brand map."""
import asyncio
import logging
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InputSticker

import product_cards

log = logging.getLogger(__name__)

# Telegram custom emoji IDs of the same marks as the local product_art sheets.
# These are global document IDs, not bot-specific file IDs.
_LOGOS = {
    "adobe": "6174665823358035717",
    "applemusic": "6174639366359492420",
    "binance": "6174971242777420672",
    "canva": "6174534942819623259",
    "capcut": "6174466115968705082",
    "claude": "6174551512803452024",
    "codex": "6174708296289624705",
    "coursera": "6174832459499189023",
    "crunchyroll": "6174499135677276079",
    "duolingo": "6174993529362721091",
    "edx": "6174771178905806635",
    "elevenlabs": "6174556567979960139",
    "elevenreader": "6174777213334856456",
    "expressvpn": "6174764319843033482",
    "figma": "6174457852451627144",
    "gaana": "6174785098894811615",
    "gemini": "6174541836242134608",
    "google": "6174858972332304053",
    "grok": "6174728710269183465",
    "hma": "6174484726061999109",
    "ilovepdf": "6174502863708890502",
    "instagram": "6174892846739368398",
    "jetbrains": "6174840087361102468",
    "linkedin": "6174467898380132710",
    "microsoft": "6174923950892524564",
    "microsoftoutlook": "6174551839220967188",
    "muse": "6174814940327586338",
    "netflix": "6174666428948424123",
    "nordvpn": "6174636909638199009",
    "notion": "6174781237719213860",
    "openai": "6174954999211106318",
    "pdf2go": "6174968833300768378",
    "pocketfm": "6172476588332951513",
    "popvpn": "6174818294697042798",
    "primevideo": "6172200877202351262",
    "protonvpn": "6174890918299052394",
    "scribd": "6174839593439863608",
    "spotify": "6174456396457720027",
    "steam": "6174678429087047380",
    "surfshark": "6174585069382936287",
    "telegram": "6174698069972492841",
    "udemy": "6174985901500803231",
    "unity": "6174940366257530075",
    "windows": "6174489429051188816",
    "youtube": "6174807445609652834",
}
_VPN_SHIELD = "6174637927545447848"
_express_id = None


def missing_logo(product):
    keyword = product_cards.brand_keyword(product)
    slug = product_cards.BRAND_KEYS.get(keyword)
    if slug == "adobe" and _express_id and "express" in product.get("name", "").lower():
        return _express_id
    return _LOGOS.get(slug)


def missing_category(name, members):
    # A mixed VPN section represents multiple providers. Keep provider marks on the items.
    if name.strip().casefold() == "vpn":
        return _VPN_SHIELD
    direct = missing_logo({"name": name})
    if direct:
        return direct
    logos = {missing_logo(p) for p in members}
    return logos.pop() if len(logos) == 1 else None


async def _express_pack(bot, owner, name):
    try:
        return await bot.get_sticker_set(name=name)
    except TelegramBadRequest as exc:
        if not any(s in exc.message.lower() for s in ("stickerset_invalid", "sticker set not found",
                                                     "sticker set name is invalid")):
            raise
    # Telegram requires 100x100 static custom emoji. Use the official app artwork.
    from io import BytesIO
    from PIL import Image
    png = BytesIO()
    with Image.open(Path(__file__).parent / "product_art" / "adobe-express.png") as image:
        image.convert("RGBA").resize((100, 100), Image.Resampling.LANCZOS).save(png, "PNG")
    sticker = InputSticker(sticker=BufferedInputFile(png.getvalue(), filename="express.png"),
                           format="static", emoji_list=["🎨"], keywords=["Adobe Express"])
    await bot.create_new_sticker_set(user_id=owner, name=name, title="Cuppon's Store • Express",
                                     stickers=[sticker], sticker_type="custom_emoji", needs_repainting=False)
    return await bot.get_sticker_set(name=name)


async def prepare_express(bot, admins):
    """Use the Adobe mark while Telegram provisions the more specific Express app icon."""
    global _express_id
    if not admins:
        return
    for attempt in range(3):
        try:
            name = f"cs_express_v1_by_{(await bot.me()).username}"
            pack = await _express_pack(bot, min(admins), name)
            if pack.sticker_type == "custom_emoji" and len(pack.stickers) == 1:
                _express_id = pack.stickers[0].custom_emoji_id
            return
        except TelegramRetryAfter as exc:
            if attempt < 2:
                await asyncio.sleep(exc.retry_after + 1)
        except Exception as exc:
            log.warning("Express logo unavailable (%s), using Adobe mark", type(exc).__name__)
            return
