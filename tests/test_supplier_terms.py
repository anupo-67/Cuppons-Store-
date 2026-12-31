"""API terms in Telegram checkout, with no live orders or wallet charges."""
import html
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import demo  # Configure the isolated test environment before importing the bot.
import main
from cupponhub import product_terms


class SupplierTerms(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.user = dict(tg_id=123, balance=100, pending_product_key="plan", pending_qty=2)
        self.cb = SimpleNamespace(from_user=SimpleNamespace(id=123), data="q:plan:2",
                                  answer=AsyncMock(), bot=AsyncMock())
        self.state = AsyncMock()
        self.state.get_data.return_value = {"key": "plan"}
        self.raw = dict(key="plan", name="One month", stock=5, max_quantity=4,
                        price_usdt_from="2.50", description="Public product info",
                        terms=["One month <only>", "Support & replacement"])
        with patch.object(main.api, "_request", AsyncMock(return_value={"products": [self.raw]})):
            self.p, = await main.api.products()
        self.catalog = {"plan": self.p}
        self.enterContext(patch.multiple(main, get_products=AsyncMock(return_value=self.catalog),
                                         db=AsyncMock(), show=AsyncMock(), answer_in=AsyncMock(),
                                         _quotes={}))
        main.db.get_user.return_value = self.user

    async def test_all_quantity_routes_use_api_before_payment(self):
        await main.cb_qty(self.cb, self.user, self.state)
        await main.msg_custom_qty(SimpleNamespace(text="2", from_user=self.cb.from_user),
                                  self.state, self.user)
        await main.cb_resume_buy(self.cb, self.user, self.state)
        self.assertEqual(main.show.await_count, 2)
        views = [call.args[1:3] for call in main.show.await_args_list]
        views.append(main.answer_in.await_args.args[2:4])
        for text, keyboard in views:
            self.assertIn("Terms of Service", text)
            self.assertIn("One month &lt;only&gt;\nSupport &amp; replacement", text)
            self.assertNotIn("Manual guide", text)
            self.assertNotIn("Public product info", text)
            self.assertIn("× 2", text)
            pay = keyboard.inline_keyboard[0][0]
            self.assertIn("I Agree — Pay Now", pay.text)
            quote = main._quotes[pay.callback_data.removeprefix("buy:")]
            self.assertEqual(quote[1:4], (123, "plan", 2))
            self.assertEqual(quote[5], main.checkout_terms(self.p))
        main.db.reserve.assert_not_awaited()

    async def test_changed_api_policy_blocks_payment(self):
        await main.cb_qty(self.cb, self.user, self.state)
        self.cb.data = main.show.await_args.args[2].inline_keyboard[0][0].callback_data
        self.raw["terms"] = "Updated policy"
        with patch.object(main.api, "purchase", AsyncMock()) as purchase:
            await main.cb_buy(self.cb, self.user)
            purchase.assert_not_awaited()
        main.get_products.assert_awaited_with(force=True)
        main.db.reserve.assert_not_awaited()
        self.assertIn("terms changed", main.show.await_args.args[1])
        self.assertFalse(main._quotes)

    async def test_description_fallback_and_missing_terms(self):
        self.raw["terms"] = "  "
        self.assertEqual(main.checkout_terms(self.p), "Public product info")
        self.raw["description"] = None
        self.assertEqual(main.checkout_terms(self.p), "")
        self.assertEqual(product_terms({"terms": {"id": 12}, "desc": "Valid"})[1], "Valid")
        self.assertEqual(product_terms({"short_description": "Brief", "tos": "Full"})[1], "Full")

    async def test_all_terms_visible_even_with_zero_balance(self):
        self.raw["terms"] = "Warranty\n" + "A" * 1800 + " end"
        await main.cb_qty(self.cb, dict(self.user, balance=0), self.state)
        text, buttons = main.show.await_args.args[1:3]
        self.assertIn(self.raw["terms"], text)
        self.assertIn("I Agree — Pay Now", buttons.inline_keyboard[0][0].text)
        self.cb.bot.send_message.assert_not_awaited()
        main.db.reserve.assert_not_awaited()

    async def test_oversize_policy_sends_every_line_before_payment_button(self):
        self.raw["terms"] = "🛒<x>&" * 1700 + "\nFinal condition"
        await main.cb_qty(self.cb, self.user, self.state)
        first, buttons = main.show.await_args.args[1:3]
        self.assertIsNone(buttons)
        rest = self.cb.bot.send_message.await_args_list
        self.assertTrue(rest)
        for call in rest[:-1]:
            self.assertIsNone(call.kwargs["reply_markup"])
        markup = rest[-1].kwargs["reply_markup"]
        self.assertIn("I Agree — Pay Now", markup.inline_keyboard[0][0].text)
        parts = [first] + [call.args[1] for call in rest]
        for part in parts:
            self.assertLessEqual(len(html.unescape(part).encode("utf-16-le")), 8192)
        self.assertIn(self.raw["terms"], html.unescape("".join(parts)))
        self.assertEqual(len(main._quotes), 1)

    async def test_supplier_details_do_not_switch_to_private_restock(self):
        self.catalog["plan"] = dict(self.p, _source=dict(own=True, key="own_test",
                                                       raw={"description": "Private stock"}))
        self.assertEqual(main.checkout_terms(self.catalog["plan"]), "Private stock")
        with patch.object(main.C, "CUPPON_API_KEY", "test"), patch.object(
                main, "_supplier_products", AsyncMock(return_value={"plan": self.p})):
            self.assertEqual(await main.delivery_terms("plan"), main.checkout_terms(self.p))

    async def test_legacy_guides_retired_without_affecting_other_settings(self):
        await main.retire_manual_guides()
        main.db._req.assert_awaited_once_with("PATCH", "/settings", params={"key": "eq.howto"},
                                             body={"key": "howto_archive"}, prefer="return=minimal")
        self.assertNotIn("howto", main.S.REG["product"]["buttons"])
        self.assertNotIn("sethowto", main.ADMIN_HELP)
        await main.cb_retired_guide(self.cb)
        self.assertIn("quantity", self.cb.answer.await_args.args[0])

    async def test_photo_uses_text_instead_of_truncating_policy(self):
        bot = AsyncMock()
        policy = "🛒" * 650
        await main.edit_ref(bot, (123, 52, True), policy, "keyboard")
        bot.edit_message_caption.assert_not_awaited()
        bot.send_message.assert_awaited_once_with(123, policy, reply_markup="keyboard",
                                                 disable_web_page_preview=True)
        bot.edit_message_reply_markup.assert_awaited_once_with(chat_id=123, message_id=52, reply_markup=None)
