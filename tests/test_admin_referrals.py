"""Offline referral reports use only the admin session and public profile fields."""
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

import demo
import admin_referrals as reports
import webadmin as admin
from db import DB, DBError


def guest(uid, sponsor=10, **kwargs):
    return dict(tg_id=uid, invite_owner=sponsor, created_at="2026-12-20T12:00:00", **kwargs)


def award(uid, revoked=False):
    return dict(guest=uid, owner_id=10, revoked_at="2026-12-24" if revoked else None,
                amount=Decimal("0.025"), remaining=0)


class ReferralReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_paid_guest_once_legacy_pending_revoked_and_self(self):
        db = AsyncMock()
        db._fetch_all.side_effect = [
            [guest(11, verified_at="2026-12-21"), guest(12), guest(13, None, referred_by=10),
             guest(14), guest(10), guest(15, 20, referred_by=10)],
            [award(11), award(14, True)]]
        groups = await reports.load(db, [10, 20])
        self.assertEqual(reports.ranked(groups), [10, 20])
        self.assertEqual(reports.summary(groups[10]), dict(Verified=1, Pending=1, Legacy=1, Revoked=1))
        self.assertEqual(groups[20][0].uid, 15)
        users, awards = db._fetch_all.await_args_list
        self.assertIn("invite_owner.in.(10,20)", users.args[1]["or"])
        self.assertEqual(awards.args[1]["owner_id"], "in.(10,20)")
        for call in (users, awards):
            for field in ("invite_device", "invite_network", "invite_code", "captcha_hash"):
                self.assertNotIn(field, call.args[1]["select"])

    async def test_paging_beyond_rest_limit(self):
        db = object.__new__(DB)
        async def query(method, path, params):
            self.assertEqual(method, "GET")
            if path == "/invite_awards":
                return []
            return [guest(i) for i in range(100, 1100)] if not params["offset"] else [guest(1100)]
        db._req = query
        groups = await reports.load(db)
        self.assertEqual(len(groups[10]), 1001)


class AdminReferralPages(AioHTTPTestCase):
    async def get_application(self):
        self.db = AsyncMock()
        self.owner = dict(tg_id=10, first_name="A & B", username="owner", created_at="2026-12-01",
                          last_seen=None, is_banned=False, balance=1, total_spent=2, invite_owner=9)
        self.db.get_user.return_value = self.owner
        self.db.search_users.return_value = [self.owner]
        self.db.user_signups.return_value = {}
        self.db.stats.return_value = {"users": 100}
        self.db.list_orders.return_value = self.db.list_audit_for.return_value = []
        self.db._req.return_value = [self.owner, dict(tg_id=9, first_name="Parent", username=None),
                                     dict(tg_id=11, first_name="<script>", username="guest")]
        self.guests = [guest(11), guest(12), guest(13, None, referred_by=10), guest(14)]
        self.db._fetch_all.side_effect = lambda path, *_: {
            "/users": self.guests, "/invite_awards": [award(11), award(14, True)], "/deposits": []}[path]
        app = web.Application()
        admin.setup(app, SimpleNamespace(db=self.db, bot=None, get_products=None, MARKUPS={},
                                         markup=None, set_runtime=None, E=None))
        self.path = admin.C.ADMIN_WEB_PATH
        self.auth = {"Cookie": "adm=" + admin.make_token()}
        return app

    async def get(self, path):
        response = await self.client.get(self.path + path, headers=self.auth)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return await response.text()

    async def test_auth_links_guest_status_and_credits(self):
        response = await self.client.get(self.path + "/referrals?owner=10", allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.db._fetch_all.assert_not_awaited()
        directory = await self.get("/users")
        self.assertIn('referrals?owner=10">4 ›', directory)
        self.assertIn("1 referrer · 4 invitations", await self.get("/referrals"))
        detail = await self.get("/referrals?owner=10")
        self.assertIn("&lt;script&gt;", detail)
        self.assertIn("@guest", detail)
        self.assertIn('users/11"', detail)
        for status in reports.STATES:
            self.assertIn(f">{status}</span>", detail)
        page = await self.get("/users/10")
        self.assertIn("Referred by", page)
        self.assertIn('users/9">Parent', page)
        self.assertIn("0.05 USDT", page)
        self.assertIn("0.025 USDT", page)
        self.assertTrue(all(c.args[0] == "GET" for c in self.db._req.await_args_list))

    async def test_filter_paging_empty_and_outage(self):
        self.guests.extend(guest(uid) for uid in range(100, 130))
        page = await self.get("/referrals?owner=10&status=Pending")
        self.assertIn("page=1&amp;owner=10&amp;status=Pending", page)
        self.assertNotIn("@guest", page)
        self.assertIn("No matching referrals", await self.get("/referrals?owner=99"))
        self.db._fetch_all.side_effect = DBError("unavailable")
        self.assertIn("temporarily unavailable", await self.get("/referrals"))
        self.assertIn("A &amp; B", await self.get("/users"))
        self.assertIn("Adjust wallet", await self.get("/users/10"))
