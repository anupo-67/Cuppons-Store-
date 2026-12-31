"""Binance amount selection with fake Telegram messages and no payment requests."""
import unittest
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery

import demo
import main


class BinanceQuickAmounts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(main.C, "MIN_DEPOSIT_BINANCE", Decimal("0.1")))
        self.enterContext(patch.object(main.C, "MAX_DEPOSIT_BINANCE", Decimal("100")))
        self.enterContext(patch.object(main.C, "BINANCE_PAY_ID", "12345678"))
        self.gateway = self.enterContext(patch.object(main, "bpay", AsyncMock()))
        self.track = self.enterContext(patch.object(main, "track"))
        self.enterContext(patch.object(main.offer, "arm", AsyncMock()))
        self.enterContext(patch.object(main, "spawn", side_effect=lambda coro: coro.close()))
        self.enterContext(patch.dict(main.S.OVR, {}, clear=True))
        self.cb = Mock(spec=CallbackQuery)
        self.cb.from_user = NS(id=7)
        self.cb.bot = AsyncMock()
        self.cb.answer = AsyncMock()
        self.cb.message = NS(chat=NS(id=7), message_id=33, photo=[NS(file_id="wallet")], reply_markup=None)
        self.state = FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=7, user_id=7))

    def last_screen(self):
        kwargs = self.cb.bot.edit_message_caption.await_args.kwargs
        self.assertEqual((kwargs["chat_id"], kwargs["message_id"]), (7, 33))
        return kwargs["caption"], kwargs["reply_markup"].inline_keyboard

    async def test_quick_grid_and_order_prompt(self):
        await main.cb_bp(self.cb, self.state)
        text, rows = self.last_screen()
        self.assertIn("Binance Pay", text)
        self.assertIn("type the exact USDT amount", text)
        self.assertEqual([[b.text for b in r] for r in rows[:-1]], [["+$2", "+$5", "+$10"], ["+$20"]])
        self.assertEqual([b.callback_data for b in rows[-1]], ["wallet"])
        for row in rows[:-1]:
            for button in row:
                self.cb.data = button.callback_data
                amount = Decimal(button.text[2:])
                await main.cb_bp_quick(self.cb, self.state)
                text, payment = self.last_screen()
                self.assertIn(f"{amount:.2f} USDT", text)
                self.assertEqual(payment[0][0].copy_text.text, main.C.BINANCE_PAY_ID)
                self.assertEqual(payment[1][0].callback_data, f"bpo:{amount:.2f}")
                self.assertEqual(payment[2][0].callback_data, "bp")
                self.assertIsNone(await self.state.get_state())
                self.track.assert_called_with(7, "deposit_started", amount=amount, meta={"method": "binancepay"})
        self.cb.data = payment[1][0].callback_data
        await main.cb_bp_order(self.cb, self.state)
        self.assertEqual((await self.state.get_data())["expect"], "20.00")
        self.assertEqual(await self.state.get_state(), main.BpState.waiting.state)
        self.gateway.incoming.assert_not_awaited()

    async def test_custom_keeps_decimal_amount_and_back(self):
        await main.cb_bp(self.cb, self.state)
        self.assertEqual(await self.state.get_state(), main.BpAmtState.waiting.state)
        self.assertEqual(self.last_screen()[1][-1][0].callback_data, "wallet")
        msg = NS(text="120", delete=AsyncMock(), bot=self.cb.bot, from_user=self.cb.from_user)
        await main.msg_bp_amount(msg, self.state)
        self.track.assert_not_called()
        self.assertEqual(self.last_screen()[1][0][0].callback_data, "bpa:2")
        self.assertEqual(await self.state.get_state(), main.BpAmtState.waiting.state)
        msg.text = "12.50 USDT"
        await main.msg_bp_amount(msg, self.state)
        self.assertEqual(self.last_screen()[1][1][0].callback_data, "bpo:12.50")
        self.assertIsNone(await self.state.get_state())

    async def test_limits_and_stale_buttons(self):
        main.C.MIN_DEPOSIT_BINANCE = Decimal("5")
        main.C.MAX_DEPOSIT_BINANCE = Decimal("25")
        self.assertEqual(main.bp_quick_amounts(), [5, 10, 20])
        for action in ("bpa:2", "bpa:15", "bpa:100", "bpa:7", "bpa:NaN", "bpa:-5"):
            self.cb.data = action
            await main.cb_bp_quick(self.cb, self.state)
            self.assertTrue(self.cb.answer.await_args.kwargs["show_alert"])
        self.track.assert_not_called()
        main.C.MIN_DEPOSIT_BINANCE = Decimal("101")
        main.C.MAX_DEPOSIT_BINANCE = Decimal("500")
        await main.cb_bp(self.cb, self.state)
        self.assertEqual(self.last_screen()[1][0][0].callback_data, "wallet")

    async def test_disabled_gateway(self):
        main.C.BINANCE_PAY_ID = ""
        self.cb.data = "bpa:5"
        for handler in (main.cb_bp, main.cb_bp_quick):
            await handler(self.cb, self.state)
            self.assertTrue(self.cb.answer.await_args.kwargs["show_alert"])
        self.cb.bot.edit_message_caption.assert_not_awaited()
        self.track.assert_not_called()
