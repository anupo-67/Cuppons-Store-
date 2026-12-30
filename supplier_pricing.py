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


SIX = Decimal("0.000001")


def split_rule(value):
    """V66 saved decimal strings. Percentage rules include their calculation base."""
    raw = str(value)
    if raw.startswith("markup:"):
        return "markup", Decimal(raw.removeprefix("markup:"))
    return "fixed", Decimal(raw)


def unit_cost(p):
    source = stock.source(p)
    return source.get("_unit_cost") if stock.local(source["key"]) else source["price"]


def markup_price(cost, percent):
    """Use the same markup convention as the store, rounded up per unit."""
    if cost is None or cost <= 0:
        return Decimal(0)
    return (cost * (100 + percent) / 100).quantize(SIX, rounding=ROUND_UP)


def personal(p, user):
    """Use the public listing key even when private inventory supplies the order."""
    if not isinstance(user, dict):
        return None
    if user.get("catalog_markup") is not None:
        return markup_price(unit_cost(p), Decimal(str(user["catalog_markup"])))
    value = (user.get("product_prices") or {}).get(p["key"])
    if value is None:
        return None
    mode, amount = split_rule(value)
    return markup_price(unit_cost(p), amount) if mode == "markup" else amount


def floor(cost):
    margin = max(Decimal(0), C.API_MIN_MARGIN)
    return (Decimal(str(cost)) * (1 + margin / 100)).quantize(Decimal("0.000001"), rounding=ROUND_UP)


def blocked(p, user):
    price = personal(p, user)
    if price is None:
        return False
    cost = unit_cost(p)
    if price <= 0 or price >= 100000000 or cost is None:
        return True
    return (cost <= 0 and not stock.local(stock.source(p)["key"])) or price < floor(cost)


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
