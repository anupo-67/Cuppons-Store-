"""Telegram product buttons must fit 64 UTF-8 bytes and keep the original order key."""
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import demo
import main


NAME = "ChatGPT Plus 1-Month Private Account Icloud UPI No warranty"


class ProductButtons(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = dict(tg_id=123, balance=10000)
        self.cb = SimpleNamespace(from_user=SimpleNamespace(id=123), answer=AsyncMock())
        self.state = AsyncMock()
        self.catalog = {}
        self.enterContext(patch.multiple(main, get_products=AsyncMock(return_value=self.catalog),
                                         show=AsyncMock(), ask=AsyncMock(), track=Mock(), db=AsyncMock(),
                                         render_product=AsyncMock(), ALERTS_OFF={}, _quotes={}))

    def add(self, key):
        p = dict(key=key, name=NAME, stock=500, max=500, price=Decimal("1.20"), raw={})
        self.catalog[key] = p
        return p

    def buttons(self, markup):
        buttons = [b for row in markup.inline_keyboard for b in row if b.callback_data]
        for b in buttons:
            self.assertTrue(1 <= len(b.callback_data.encode()) <= 64, b.callback_data)
        return buttons

    async def test_reported_listing_and_quantity_round_trip(self):
        p = self.add(NAME)
        self.assertEqual(len(f"q:{NAME}:500".encode()), 65)
        self.cb.data = main.shop_item_btn(p, False).callback_data
        self.assertEqual(self.cb.data, "p:" + NAME)
        await main.cb_product(self.cb, self.state)
        main.render_product.assert_awaited_once_with(self.cb, p, 123, user=None)
        buttons = self.buttons(main.product_screen(p, 1, 123)[1])
        for qty in (10, 100, 500):
            self.cb.data = next(b.callback_data for b in buttons if b.text == str(qty))
            if qty == 10:
                self.assertEqual(self.cb.data, f"q:{NAME}:10")  # exactly 64 bytes
            await main.cb_qty(self.cb, self.user, self.state)
            pay, back, *_ = self.buttons(main.show.await_args.args[2])
            quote = main._quotes[pay.callback_data.removeprefix("buy:")]
            self.assertEqual(quote[2:4], (NAME, qty))
            self.cb.data = back.callback_data
            await main.cb_product_qty(self.cb, self.state)
            main.render_product.assert_awaited_with(self.cb, p, 123, qty, user=None)

    async def test_multibyte_key_terms_custom_quantity_and_alerts(self):
        key = "plan:" + "🎁" * 18
        self.add(key + "2")
        p = self.add(key)
        p["raw"]["terms"] = "Use once."
        shop = main.shop_item_btn(p, True).callback_data
        self.assertLessEqual(len(shop.encode()), 64)
        for sid, extra in (("alert_new", {}), ("alert_stock", {"added": 1, "total": 500})):
            self.assertEqual(self.buttons(main._alert_content(sid, p, **extra)[1])[0].callback_data, shop)
        self.cb.data = shop
        await main.cb_product(self.cb, self.state)
        main.track.assert_called_once_with(123, "product_view", product_key=key)
        buttons = self.buttons(main.product_screen(p, 1, 123)[1])
        self.cb.data = next(b.callback_data for b in buttons if b.callback_data.startswith("pcq"))
        await main.cb_custom_qty(self.cb, self.state)
        self.assertEqual(main.ask.await_args.kwargs["key"], key)
        self.assertEqual(main.ask.await_args.args[4], shop)
        self.assertFalse(any(b.callback_data.startswith("hu") for b in buttons))
        self.cb.data = next(b.callback_data for b in buttons if b.callback_data.startswith("q"))
        await main.cb_qty(self.cb, self.user, self.state)
        self.assertIn("Use once.", main.show.await_args.args[1])
        self.buttons(main.show.await_args.args[2])
        self.cb.data = next(b.callback_data for b in buttons if b.callback_data.startswith("pal"))
        await main.cb_product_alerts(self.cb)
        main.render_product.assert_awaited_with(self.cb, p, 123, user=None)
        self.buttons(main.confirm_view(self.user, p, 500)[1])

    async def test_missing_or_ambiguous_token_cannot_select_another_listing(self):
        p = self.add(NAME)
        self.cb.data = main.product_callback("q", NAME, 500)
        self.catalog.clear()
        self.add(NAME + "2")
        await main.cb_qty(self.cb, self.user, self.state)
        self.assertFalse(main._quotes)
        self.catalog[NAME] = p
        with patch.object(main, "_product_token", return_value=main._product_token(NAME)):
            await main.cb_qty(self.cb, self.user, self.state)
        self.assertFalse(main._quotes)
