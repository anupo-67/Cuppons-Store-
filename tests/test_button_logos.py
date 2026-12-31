import unittest
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from PIL import Image

import demo  # Isolated test settings
import button_logos as logos
import main


def product(name, **raw):
    return dict(name=name, key="sku", raw=raw, stock=2, price=Decimal("1"))


class MissingButtonLogos(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(main.CE, on=True))
        self.enterContext(patch.dict(main.BRANDS, {}, clear=True))
        self.enterContext(patch.object(logos, "_express_id", None))

    def test_categories_and_items_only_fill_gaps(self):
        for label, slug in [("ADOBE EXPRESS", "adobe"), ("GROK", "grok"), ("Pop VPN", "popvpn")]:
            item = product(label + " 1 Month")
            expected = logos._LOGOS[slug]
            category = main.brand_btn(label, [item])
            self.assertEqual(category.icon_custom_emoji_id, expected)
            self.assertEqual(category.text, label)
            self.assertEqual(category.callback_data, f"sh:{main.cid(label)}:0")
            for linear in (True, False):
                self.assertEqual(main.shop_item_btn(item, linear).icon_custom_emoji_id, expected)
        self.assertEqual(main.BRANDS, {})
        main.CE["on"] = False
        self.assertIsNone(main.brand_btn("GROK", []).icon_custom_emoji_id)
        self.assertIsNone(main.shop_item_btn(product("Grok"), False).icon_custom_emoji_id)

    def test_current_category_majority_and_supplier_icons_win(self):
        original = "112233445566778899"
        supplier = "223344556677889900"
        main.BRANDS.update({"eleven": original, "grok": original, "adobe express": original})
        previous = dict(main.BRANDS)
        logos._express_id = "333333333333333333"
        for label in ("ELEVEN READER ULTRA", "ELEVENLABS", "GROK", "ADOBE EXPRESS"):
            self.assertEqual(main.brand_btn(label, []).icon_custom_emoji_id, original)
            item = product(label, custom_emoji_id=supplier)
            self.assertEqual(main.shop_item_btn(item, False).icon_custom_emoji_id, supplier)
        member = product("VPN service", emoji_id=supplier)
        self.assertEqual(main.brand_btn("VPN", [member]).icon_custom_emoji_id, supplier)
        self.assertEqual(main.BRANDS, previous)

    def test_shared_vpn_category_and_provider_icons(self):
        items = [product(name) for name in ("Express VPN", "Pop VPN", "Proton VPN", "NORD VPN",
                                            "𝖲URFSHARK 𝖵𝖯𝖭", "HMA Android")]
        ids = {main.shop_item_btn(p, False).icon_custom_emoji_id for p in items}
        self.assertNotIn(None, ids)
        self.assertEqual(len(ids), len(items))
        icon = main.brand_btn("VPN", items).icon_custom_emoji_id
        self.assertEqual(icon, logos._VPN_SHIELD)
        self.assertNotIn(icon, ids)
        self.assertIsNone(main.brand_btn("Mixed", items).icon_custom_emoji_id)

    async def test_express_uses_official_art_once_and_never_rewrites_the_map(self):
        bot = AsyncMock()
        bot.me.return_value = SimpleNamespace(username="StoreBot")
        doc = "1234567890123456789"
        pack = SimpleNamespace(sticker_type="custom_emoji", stickers=[SimpleNamespace(custom_emoji_id=doc)])
        missing = TelegramBadRequest(method=None, message="STICKERSET_INVALID")
        bot.get_sticker_set.side_effect = [missing, pack, pack]
        for _ in range(2):
            await logos.prepare_express(bot, {8})
        bot.create_new_sticker_set.assert_awaited_once()
        args = bot.create_new_sticker_set.await_args.kwargs
        self.assertEqual(args["user_id"], 8)
        self.assertEqual(args["sticker_type"], "custom_emoji")
        with Image.open(BytesIO(args["stickers"][0].sticker.data)) as image:
            self.assertEqual(image.size, (100, 100))
        self.assertEqual(main.brand_btn("ADOBE EXPRESS", []).icon_custom_emoji_id, doc)
        self.assertEqual(main.shop_item_btn(product("Adobe Express 12m"), False).icon_custom_emoji_id, doc)
        self.assertEqual(main.BRANDS, {})
