"""Special pricing must not escape the authenticated wallet or the selected product."""
import unittest
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

import demo
import main
import resellerapi as api
import stock
import supplier_pricing as pricing
import webadmin as admin
import website

KEY = "Plan:1M"
ITEM = dict(key=KEY, name="Private <Plan>", price=Decimal("2"), stock=10, max=10)
USER = dict(tg_id=71, balance=30, product_prices={KEY:"2.234567"})
UNIT = Decimal("2.234567")


class PriceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(pricing.FIXED, {KEY:Decimal("5")}, clear=True))
        self.enterContext(patch.object(main.C, "API_MIN_MARGIN", Decimal(10)))
        self.enterContext(patch.object(api.ctx, "qty_limit", main.qty_limit))
        self.enterContext(patch.multiple(website.ctx, qty_limit=main.qty_limit, markup=main.markup))
        self.enterContext(patch.dict(main._quotes, {}, clear=True))

    async def test_catalog_markup_for_one_wallet_and_future_items(self):
        user = dict(USER, catalog_markup=Decimal("150"))
        new = dict(ITEM, key="future", price=Decimal(10))
        own = dict(ITEM, key="own_1234567890abcdef", price=Decimal(8), _unit_cost=Decimal(3))
        for item, unit in ((ITEM, 5), (new, 25), (own, Decimal("7.5"))):
            self.assertEqual(main.unit_price(item, user), unit)
            self.assertEqual(website._pub(item, user)["usd"], float(unit))
            self.assertEqual(api.total_for(item, 2, user), 2 * unit)
            self.assertEqual(pricing.checks(item, user)["p_personal"], unit)
        self.assertTrue(pricing.blocked(dict(own, _unit_cost=0), user))
        self.assertTrue(pricing.blocked(new, dict(user, catalog_markup=9)))
        self.assertEqual(main.unit_price(ITEM, USER), UNIT)
        user["catalog_markup"] = None
        self.assertEqual(main.unit_price(ITEM, user), UNIT)
        self.assertEqual(main.unit_price(new, user), main.unit_price(new))

    async def test_markup_replaces_normal_markup_across_channels(self):
        user = dict(USER, product_prices={KEY: "markup:150"})
        item = dict(ITEM, price=Decimal("10"))
        with patch.dict(pricing.FIXED, {}, clear=True), patch.dict(main.MARKUPS, {KEY: Decimal("97")}):
            self.assertEqual(main.unit_price(item), Decimal("19.70"))
            self.assertEqual(main.unit_price(item, user), 25)
            self.assertEqual(website._pub(item, user)["usd"], 25)
            self.assertEqual(api.total_for(item, 2, user), 50)
            self.assertEqual(main.unit_price(item, dict(USER, product_prices={})), Decimal("19.70"))
            self.assertIn("25.00 USDT", main.confirm_view(user, item, 1)[0])
        # The special markup also replaces a fixed public retail price.
        self.assertEqual(main.unit_price(item, user), 25)
        self.assertEqual(main.unit_price(dict(item, price=Decimal("11")), user), Decimal("27.5"))
        self.assertTrue(pricing.blocked(item, dict(USER, product_prices={KEY:"markup:9"})))
        self.assertEqual(pricing.markup_price(Decimal(".000001"), Decimal(".000001")), Decimal(".000002"))

    async def test_private_markup_uses_active_source_without_exposing_cost(self):
        local = "own_1234567890abcdef"
        db = AsyncMock()
        db._req.return_value = [dict(key=local, name=ITEM["name"], price="16", cost="3", active=True,
                                     available=3, max_qty=2, category="Demo", description="", reseller=False)]
        p = stock.merge({KEY: ITEM}, await stock.catalog(db))[KEY]
        user = dict(USER, product_prices={KEY: "markup:150"})
        self.assertEqual(main.unit_price(p, user), Decimal("7.50"))
        self.assertEqual(website._pub(p, user)["usd"], 7.5)
        self.assertNotIn("_unit_cost", website._pub(p, user))
        self.assertEqual(pricing.checks(p, user)["p_listing"], KEY)
        self.assertEqual(api.total_for(stock.for_reseller(p), 1, user), 5)
        stock.source(p)["_unit_cost"] = Decimal(0)
        self.assertTrue(pricing.blocked(p, user))

    async def test_retail_private_quotes_and_pending(self):
        self.assertEqual(main.unit_price(ITEM), 5)
        self.assertEqual(main.unit_price(ITEM, USER), UNIT)
        self.assertEqual(main.unit_price(ITEM, {"tg_id":72}), 5)
        self.assertEqual(website._pub(ITEM, USER)["usd"], float(UNIT))
        self.assertEqual(api.total_for(ITEM, 2, USER), UNIT * 2)
        self.assertEqual(api.product_json(ITEM, USER)["price_usd"], str(UNIT))
        self.assertIn(str(2 * UNIT), main.confirm_view(USER, ITEM, 2)[0])
        self.assertIn(str(UNIT), main.product_screen(ITEM, 1, 71, USER)[0])
        self.assertIn(str(UNIT), main.shop_item_btn(ITEM, True, USER).text)
        self.assertNotIn(str(UNIT), main._alert_content("alert_new", ITEM)[0])
        self.assertNotIn(str(UNIT), main.feed.t_purchase("User", ITEM, 1, None))
        user = dict(USER, pending_product_key=KEY, pending_qty=2, balance=1)
        with patch.object(main, "get_products", AsyncMock(return_value={KEY: ITEM})):
            info = await main.pending_info(user)
            self.assertEqual(info["short"], 2 * UNIT - 1)
        self.assertEqual(main.unit_price(ITEM), 5)
        self.assertEqual(main.unit_price(dict(ITEM, key="another"), USER), main.unit_price(dict(ITEM, key="another")))

    async def test_bot_quote_race_and_charge(self):
        cb = NS(from_user=NS(id=71, first_name="Test"), bot=None, answer=AsyncMock())
        db = AsyncMock()
        db.reserve.return_value = dict(created=True)
        db.settle.return_value = dict(changed=True, balance=20, order={"charged":2 * UNIT})
        result = {"order": {"items":["a","b"], "total_usdt":"4"}}
        with patch.multiple(main, db=db, get_products=AsyncMock(return_value={KEY: ITEM}), show=AsyncMock(),
                            track=Mock(), spawn=lambda task: task.close(), deliver=AsyncMock()), \
                patch.object(main.api, "purchase", AsyncMock(return_value=result)) as purchase:
            for user in (dict(USER, product_prices={}), dict(USER, product_prices={KEY:"2.19"}), USER):
                _, keyboard = main.confirm_view(USER, ITEM, 2)
                cb.data = keyboard.inline_keyboard[0][0].callback_data
                await main.cb_buy(cb, user)
                if user is not USER:
                    db.reserve.assert_not_awaited()
                    purchase.assert_not_awaited()
            self.assertEqual(db.reserve.await_args.kwargs["p_personal"], UNIT)
            self.assertEqual(db.settle.await_args.kwargs["charge"], 2 * UNIT)
            purchase.assert_awaited_once()

    async def test_site_charges_exact_total_and_reviews_changed_supplier_cost(self):
        row = {"order_id": "WB_test", "tg_id": 71, "held": 2 * UNIT, "idem_key": "ref"}
        held = {"created": True, "order": row}
        db, supplier, feed = AsyncMock(), AsyncMock(), AsyncMock()
        supplier.purchase.return_value = {"order": {"items": ["one", "two"], "total_usdt": "4"}}
        db._req.side_effect = [held, {"changed": True, "order": dict(row, charged=2 * UNIT), "balance": 1},
                               held, {"order": dict(row, status="review")}]
        with patch.multiple(website.ctx, db=db, get_products=AsyncMock(return_value={KEY: ITEM}),
                            supplier=supplier, spawn=lambda task: task.close(), feed_purchase=feed,
                            notify_admins=AsyncMock()), patch.object(website, "_receipt", AsyncMock()):
            me = {"uid": 71, "user": USER}
            await website._buy_locked(me, KEY, 2, "ref", str(UNIT))
            self.assertEqual(db._req.await_args_list[0].args[1], "/rpc/web_reserve_priced")
            self.assertEqual(db._req.await_args_list[0].kwargs["body"]["p_held"], 2 * UNIT)
            self.assertEqual(db._req.await_args.kwargs["body"]["p_charge"], 2 * UNIT)
            self.assertIsNone(feed.call_args.args[-1])
            supplier.purchase.return_value["order"]["total_usdt"] = "4.10"
            await website._buy_locked(me, KEY, 2, "second", str(UNIT))
            self.assertEqual(db._req.await_args.kwargs["body"]["p_status"], "review")
            feed.assert_called_once()

    async def test_site_rechecks_floor_and_rejects_stale_total(self):
        db = AsyncMock()
        with patch.multiple(website.ctx, db=db, get_products=AsyncMock(return_value={KEY:ITEM}),
                            qty_limit=main.qty_limit, markup=main.markup):
            for old, user in (("5", USER), ("2", dict(USER, product_prices={KEY:"2"}))):
                with self.assertRaises(website.WErr) as error:
                    await website._buy_locked({"uid":71,"user":user}, KEY, 1, "order", old)
                self.assertEqual(error.exception.status,409)
                db._req.assert_not_awaited()


class PriceAdmin(AioHTTPTestCase):
    async def get_application(self):
        self.enterContext(patch.object(main.C, "API_MIN_MARGIN", Decimal(10)))
        self.db = AsyncMock()
        self.db.get_user.return_value = dict(USER, first_name="Name", product_prices={})
        self.products = AsyncMock(return_value={KEY:ITEM})
        app = web.Application()
        admin.setup(app, NS(db=self.db, bot=None, get_products=self.products, MARKUPS={},
                            markup=main.markup, set_runtime=None, E=None))
        self.path = main.C.ADMIN_WEB_PATH + "/users/71/prices"
        token = admin.make_token()
        self.headers = {"Cookie":"adm=" + token}
        self.form = dict(key=KEY, action="save", csrf=admin.csrf_for(token), previous="", value=str(UNIT))
        return app

    async def submit(self, **kw):
        return await self.client.post(self.path, headers=self.headers, data={**self.form, **kw}, allow_redirects=False)

    async def test_admin_all_products_save_edit_reset(self):
        user = self.db.get_user.return_value
        user.update(product_prices={KEY: "2.50"}, catalog_markup=None)
        form = dict(key="", action="save_all")
        for value in ("9.99", "-10", "5e4", "nan", "123456789", "150.0000001"):
            self.assertIn("ok=0", (await self.submit(**form, value=value)).headers["Location"])
        self.assertEqual((await self.submit(**form, csrf="bad")).status, 403)
        self.db._req.assert_not_awaited()
        self.assertIn("ok=1", (await self.submit(**form, value="150")).headers["Location"])
        self.db._req.assert_awaited_once_with("POST", "/rpc/set_user_catalog_markup", body={
            "p_uid": 71, "p_markup": Decimal(150), "p_previous": None})
        user["catalog_markup"] = Decimal("150.000000")
        page = await (await self.client.get(self.path, headers=self.headers)).text()
        self.assertIn("Active · 150%", page)
        self.assertIn("5.00 USDT", page)
        self.assertIn("Reset all", page)
        self.assertNotIn("Save price", page)
        self.assertIn("ok=0", (await self.submit(**form, previous="", value="100")).headers["Location"])
        self.assertIn("ok=0", (await self.submit(previous="2.50", value="20")).headers["Location"])
        self.db._req.assert_awaited_once()
        self.assertIn("ok=1", (await self.submit(**form, previous="150", value="97.5")).headers["Location"])
        self.assertEqual(self.db._req.await_args.kwargs["body"]["p_markup"], Decimal("97.5"))
        user["catalog_markup"] = Decimal("0")
        self.products.side_effect = TimeoutError()
        self.assertIn("Reset all", await (await self.client.get(self.path, headers=self.headers)).text())
        self.assertIn("ok=1", (await self.submit(action="reset_all", previous="0")).headers["Location"])
        self.assertEqual(self.db._req.await_args.kwargs["body"], {"p_uid": 71, "p_markup": None, "p_previous": 0})

    async def test_admin_guard_minimum_and_reset(self):
        self.assertEqual((await self.client.get(self.path, allow_redirects=False)).status, 302)
        self.assertEqual((await self.submit(csrf="bad")).status,403)
        page = await (await self.client.get(self.path, headers=self.headers)).text()
        self.assertIn("Private &lt;Plan&gt;", page)
        self.assertIn("2.20 USDT", page)
        for value in ("0", "-1", "2.199999", "1e8", "NaN", "3.1234567"):
            self.assertIn("ok=0", (await self.submit(value=value)).headers["Location"])
        await self.submit(key="other")
        self.db._req.assert_not_awaited()
        self.assertIn("ok=1", (await self.submit()).headers["Location"])
        self.db._req.assert_awaited_once_with("POST", "/rpc/set_user_price", body={
            "p_uid":71, "p_key":KEY, "p_price":UNIT, "p_previous":None})
        self.db.get_user.return_value.update(USER)
        self.products.return_value = {}
        self.assertIn("ok=0", (await self.submit(action="reset")).headers["Location"])
        self.assertIn("ok=1", (await self.submit(previous=str(UNIT), action="reset")).headers["Location"])
        self.assertIsNone(self.db._req.await_args.kwargs["body"]["p_price"])

    async def test_admin_markup_validation_switch_and_reset(self):
        page = await (await self.client.get(self.path, headers=self.headers)).text()
        self.assertIn("Markup %", page)
        for bad in ("-1", "0", "9.999999", "nan", "15.0000001", "1e2"):
            self.assertIn("ok=0", (await self.submit(mode="markup", value=bad)).headers["Location"])
        await self.submit(mode="discount", value="15")
        self.db._req.assert_not_awaited()
        self.assertIn("ok=1", (await self.submit(mode="markup", value="150")).headers["Location"])
        self.db._req.assert_awaited_once_with("POST", "/rpc/set_user_price_rule", body={
            "p_uid":71, "p_key":KEY, "p_rule":"markup:150", "p_previous":None})
        self.db.get_user.return_value["product_prices"] = {KEY:"markup:150"}
        page = await (await self.client.get(self.path, headers=self.headers)).text()
        self.assertIn("150% markup", page)
        self.assertIn("5.00 USDT", page)
        await self.submit(previous="markup:150", mode="fixed", value="3.50")
        self.assertEqual(self.db._req.await_args.kwargs["body"]["p_rule"], "3.50")
        await self.submit(previous="markup:150", action="reset")
        self.assertIsNone(self.db._req.await_args.kwargs["body"]["p_rule"])

    async def test_private_floor_with_supplier_alias(self):
        local = "own_1234567890abcdef"
        self.products.return_value = {KEY:dict(ITEM, _aliases=(local,))}
        self.db._req.return_value = [{"key":local, "cost":"4.00"}]
        self.assertIn("ok=0", (await self.submit(value="4.39")).headers["Location"])
        self.assertIn("ok=1", (await self.submit(value="4.40")).headers["Location"])
