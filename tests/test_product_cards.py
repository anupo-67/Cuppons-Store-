import unittest
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from PIL import Image

import demo  # Disposable settings for bot imports.
import main
import product_cards as cards


class ProductCards(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(cards._ids, {}, clear=True))
        self.enterContext(patch.dict(main.S.OVR, {}, clear=True))
        self.enterContext(patch.dict(main.LOGO_FILES, {}, clear=True))
        self.enterContext(patch.object(main.C, "WELCOME_FX", False))
        self.enterContext(patch.object(main, "track", Mock()))
        self.p = dict(key="offer", name="Chat GPT Plus", price=Decimal("4"), stock=22, max=20, raw={})
        self.user = dict(tg_id=25, balance="12", total_spent="3")
        self.msg = Mock(spec=Message, message_id=50, chat=NS(id=25), photo=[],
                        from_user=NS(id=25, first_name="Test"), answer=AsyncMock(),
                        answer_photo=AsyncMock(), delete=AsyncMock())
        self.bot = AsyncMock()
        self.cb = Mock(spec=CallbackQuery, message=self.msg, from_user=self.msg.from_user,
                       answer=AsyncMock(), bot=self.bot)
        self.sent = NS(photo=[NS(file_id="saved-file")])
        self.bot.edit_message_media.return_value = self.sent
        self.msg.answer_photo.return_value = self.sent

    def test_logos_and_unknown_item(self):
        for name, slug in [("Chat GPT Plus", "openai"), ("Eleven Reader Ultra", "elevenreader"),
                           ("Elevenlabs", "elevenlabs"), ("Amazon prime Vedio", "primevideo"),
                           ("𝖲URFSHARK 𝖵𝖯𝖭", "surfshark"), ("Hotmail", "microsoftoutlook"),
                           ("New plan", "")]:
            self.assertEqual(cards.identity({"name": name})[0], slug)
            with Image.open(BytesIO(cards.photo({"name": name}).data)) as cover:
                self.assertEqual((cover.format, cover.size), ("JPEG", (900, 284)))
        self.assertEqual(cards.identity({"name": "1 Link", "raw": {"description": "Crunchy Roll"}})[0],
                         "crunchyroll")

    async def test_product_image_in_place_and_reuse(self):
        expected, keyboard = main.product_screen(self.p, 1, 25, self.user)
        await main.render_product(self.cb, self.p, 25, user=self.user)
        args = self.bot.edit_message_media.await_args.kwargs
        self.assertIsInstance(args["media"].media, cards.Cover)
        self.assertEqual(args["media"].caption, expected)
        self.assertEqual(args["reply_markup"], keyboard)
        self.assertEqual(cards.photo(self.p), "saved-file")
        self.msg.photo = self.sent.photo
        await main.render_product(self.cb, self.p, 25, user=self.user)
        self.bot.edit_message_caption.assert_awaited_once()
        self.bot.edit_message_media.assert_awaited_once()
        self.msg.delete.assert_not_awaited()
        self.p["name"] = "Canva Pro"
        await main.render_product(self.cb, self.p, 25, user=self.user)
        media = self.bot.edit_message_media.await_args.kwargs["media"].media
        self.assertEqual(media.identity[0], "canva")

    async def test_start_and_return_home_are_text_only(self):
        expected, buttons = main.home_view(self.user, self.msg.from_user)
        await main.cmd_start(self.msg, NS(args=None), self.user, AsyncMock())
        self.msg.answer.assert_awaited_once_with(expected, reply_markup=buttons)
        self.msg.photo = self.sent.photo
        await main.cb_home(self.cb, self.user, AsyncMock())
        self.assertEqual(self.msg.answer.await_count, 2)
        self.msg.answer.assert_awaited_with(expected, reply_markup=buttons)
        self.msg.delete.assert_awaited_once()
        self.msg.answer_photo.assert_not_awaited()
        self.bot.edit_message_media.assert_not_awaited()
        self.bot.edit_message_caption.assert_not_awaited()

    async def test_deep_link_and_custom_photo_priority(self):
        cmd = NS(args="p_" + main.pkh("offer"))
        with patch.object(main, "get_products", AsyncMock(return_value={"offer": self.p})):
            await main.cmd_start(self.msg, cmd, self.user, AsyncMock())
        self.assertIsInstance(self.msg.answer_photo.await_args.args[0], cards.Cover)
        main.LOGO_FILES["offer"] = "custom-file"
        await main.render_product(self.cb, self.p, 25, user=self.user)
        self.assertEqual(self.bot.edit_message_media.await_args.kwargs["media"].media, "custom-file")

    async def test_invalid_photo_falls_back_to_local_cover(self):
        self.p["raw"]["image_url"] = "https://image.invalid/broken.jpg"
        error = TelegramBadRequest(method=None, message="failed to get HTTP URL content")
        self.bot.edit_message_media.side_effect = error
        self.msg.answer_photo.side_effect = [error, self.sent]
        await main.render_product(self.cb, self.p, 25, user=self.user)
        self.assertIsInstance(self.msg.answer_photo.await_args.args[0], cards.Cover)
        self.msg.delete.assert_awaited_once()
