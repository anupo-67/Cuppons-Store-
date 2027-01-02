"""Read-only referral reports for authenticated store administrators."""
import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

import httpx

from db import DBError

READ_ERRORS = (DBError, httpx.HTTPError, TimeoutError)
STATES = ("Verified", "Pending", "Revoked", "Legacy")


@dataclass(frozen=True)
class Guest:
    uid: int
    status: str
    joined: str | None
    amount: Decimal | None


def owner(user):
    return user.get("invite_owner") or user.get("referred_by")


def summary(guests):
    return Counter(g.status for g in guests)


def ranked(groups):
    return sorted(groups, key=lambda uid: (-len(groups[uid]), uid))


async def load(db, owners=None):
    """Read two narrow, paged sets. Prefer the award ledger, then the current link, then legacy."""
    users = {"select": "tg_id,invite_owner,referred_by,created_at,verified_at,invite_reward"}
    awards = {"select": "guest,owner_id,amount,revoked_at"}
    if owners is not None:
        if not owners:
            return {}
        match = "in.(" + ",".join(str(int(uid)) for uid in owners) + ")"
        users["or"] = f"(invite_owner.{match},and(invite_owner.is.null,referred_by.{match}))"
        awards["owner_id"] = match
    else:
        users["or"] = "(invite_owner.not.is.null,referred_by.not.is.null)"

    people, ledger = await asyncio.gather(db._fetch_all("/users", users, "tg_id"),
                                          db._fetch_all("/invite_awards", awards, "guest"))
    by_guest = {}
    for u in people:
        sponsor = owner(u)
        if not sponsor or sponsor == u["tg_id"]:
            continue
        state = "Legacy" if not u.get("invite_owner") else ("Verified" if u.get("verified_at") else "Pending")
        amount = u.get("invite_reward") if state == "Verified" else None
        by_guest[u["tg_id"]] = sponsor, Guest(u["tg_id"], state, u["created_at"], amount)
    for award in ledger:
        uid = award["guest"]
        joined = by_guest[uid][1].joined if uid in by_guest else None
        state = "Revoked" if award.get("revoked_at") else "Verified"
        by_guest[uid] = award["owner_id"], Guest(uid, state, joined, award["amount"])

    groups = defaultdict(list)
    for sponsor, guest in by_guest.values():
        groups[sponsor].append(guest)
    for guests in groups.values():
        guests.sort(key=lambda g: (g.joined or "", g.uid), reverse=True)
    return groups


async def profiles(db, ids):
    """Fetch names for only the visible page."""
    if not ids:
        return {}
    rows = await db._req("GET", "/users", params={
        "select": "tg_id,first_name,username",
        "tg_id": "in.(" + ",".join(str(int(uid)) for uid in ids) + ")"})
    return {r["tg_id"]: r for r in rows}


def label(profile, uid):
    username = profile.get("username")
    name = profile.get("first_name") or ""
    return (name + (" @" + username if username else "")).strip() or str(uid)
