"""Shared account prices and public supplier pricing. Never mutate cached listings."""
import asyncio
import json
from decimal import Decimal, ROUND_UP

import config as C

import stock

FIXED = {}
_LOCK = asyncio.Lock()
_SETTING = "supplier_fixed_prices"


async def load(db):
    async with _LOCK:
        raw = await db.get_setting(_SETTING)
        values = {key: Decimal(value) for key, value in json.loads(raw or "{}").items()}
        FIXED.clear()
        FIXED.update(values)


async def save(db, markups, key, mode, value=None):
    """A fixed rule takes precedence until a new percentage or reset is saved."""
    async with _LOCK:
        if mode == "percent":
            await db.set_markup(key, value)
            markups[key] = value
        elif mode == "reset":
            await db.del_markup(key)
            markups.pop(key, None)
        elif mode != "fixed":
            raise ValueError("Unknown pricing mode")
        if mode == "fixed" or key in FIXED:
            updated = FIXED.copy()
            if mode == "fixed":
                updated[key] = value
            else:
                updated.pop(key, None)
            await db.set_setting(_SETTING, json.dumps(updated, default=str))
            FIXED.clear()
            FIXED.update(updated)


def personal(p, user):
    """Use the public listing key even when private inventory supplies the order."""
    prices = user.get("product_prices") if isinstance(user, dict) else None
    value = (prices or {}).get(p["key"])
    return Decimal(str(value)) if value is not None else None


def floor(cost):
    margin = max(Decimal(0), C.API_MIN_MARGIN)
    return (Decimal(str(cost)) * (1 + margin / 100)).quantize(Decimal("0.000001"), rounding=ROUND_UP)


def blocked(p, user):
    price = personal(p, user)
    source = stock.source(p)
    # Private inventory cost is checked under the product lock in stock_buy_priced.
    return (price is not None and not stock.local(source["key"])
            and (source["price"] <= 0 or price < floor(source["price"])))


def checks(p, user):
    """Before V66 is installed, keep using the existing checkout functions."""
    if not isinstance(user, dict) or "product_prices" not in user:
        return {}
    args = dict(p_personal=personal(p, user), p_margin=C.API_MIN_MARGIN)
    if stock.local(stock.source(p)["key"]):
        args["p_listing"] = p["key"]
    else:
        args["p_cost"] = p["price"]
    return args


def total(p, qty, markup, user=None):
    unit = personal(p, user)
    if unit is not None:
        return unit * qty
    source = stock.source(p)
    key = source["key"]
    if stock.local(key):
        return source["price"] * qty
    if key in FIXED:
        return FIXED[key] * qty
    return markup(source["price"] * qty, key)


def label(key, markups, default):
    if key in FIXED:
        return f"{FIXED[key].normalize():f} USDT fixed"
    return f"{markups.get(key, default).normalize():f}%"
