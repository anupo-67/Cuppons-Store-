"""Async client for the Cuppon'sHub Reseller API v1."""
import asyncio
import logging
from collections import Counter
from decimal import Decimal

import httpx

log = logging.getLogger("cupponhub")


def product_terms(raw: dict) -> tuple[str, str]:
    """Use supplier policy text first, then its full customer-facing description."""
    for field in ("terms", "terms_of_service", "terms_and_conditions", "tos", "product_terms",
                  "description", "short_description", "desc"):
        value = raw.get(field)
        if isinstance(value, list):
            value = "\n".join(line.strip() for line in value if isinstance(line, str) and line.strip())
        if isinstance(value, str) and value.strip():
            return field, value.replace("\r\n", "\n").replace("\r", "\n").strip()
    return "missing", ""


class APIError(Exception):
    """API answered with an error (or request provably never reached the server)."""

    def __init__(self, status: int, code: str):
        super().__init__(f"{status}:{code}")
        self.status, self.code = status, code


class APIUncertain(Exception):
    """Purchase request may or may not have been processed (timeout etc.)."""


def delivery(result, qty):
    order = result["order"]
    items, cost = order["items"], Decimal(str(order["total_usdt"]))
    if (not isinstance(items, list) or len(items) != qty or not cost.is_finite() or cost < 0
            or any(not isinstance(item, (str, dict)) or not item or not str(item).strip() for item in items)):
        raise APIUncertain("Incomplete supplier delivery")
    return order, items, cost


def uncertain(status):
    return status >= 500 or 0 < status < 400 or status == 408


class CupponAPI:
    def __init__(self, api_key: str, base: str):
        self.base = base
        self._terms_coverage = None
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            headers={
                "X-API-Key": api_key,
                "Accept": "application/json",
                "User-Agent": "CupponHubTelegramBot/1.0",
            },
            follow_redirects=True,
        )

    async def close(self):
        await self.http.aclose()

    async def _request(self, method, action, params=None, body=None, idem=None):
        q = {"action": action, **(params or {})}
        headers = {"Idempotency-Key": idem} if idem else {}
        try:
            r = await self.http.request(method, self.base, params=q, json=body, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise APIError(0, "unreachable") from e
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400 or not data.get("ok"):
            raise APIError(r.status_code, str(data.get("error", "http_error")))
        return data

    async def balance(self) -> Decimal:
        d = await self._request("GET", "balance")
        return Decimal(d["balance_usdt"])

    async def products(self) -> list[dict]:
        d = await self._request("GET", "products")
        out = []
        for p in d.get("products", []):
            out.append(
                {
                    "key": p["key"],
                    "name": p.get("name", p["key"]),
                    "stock": int(p.get("stock", 0)),
                    "price": Decimal(str(p.get("price_usdt_from", "0"))),
                    "max": int(p.get("max_quantity", 500)),
                    "raw": p,
                }
            )
        # Track coverage without logging product text, prices or credentials.
        coverage = Counter(product_terms(p["raw"])[0] for p in out)
        if coverage != self._terms_coverage:
            log.info("Supplier checkout fields %s", dict(coverage))
            self._terms_coverage = coverage
        return out

    async def order(self, order_id: str) -> dict:
        d = await self._request("GET", "order", {"order_id": order_id})
        return d["order"]

    async def purchase(self, product: str, quantity: int, idem_key: str) -> dict:
        """Retries with the SAME idempotency key, so a retry can never double-debit."""
        ambiguous = False
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            try:
                d = await self._request(
                    "POST", "purchase", body={"product": product, "quantity": quantity}, idem=idem_key
                )
                return d
            except APIError as e:
                ambiguous |= uncertain(e.status)
                if e.status == 429 or e.status >= 500:
                    last_exc = e
                    await asyncio.sleep(2 * attempt)
                    continue
                if ambiguous:
                    raise APIUncertain("Supplier outcome unknown") from e
                raise
            except httpx.HTTPError as e:  # read timeout / dropped connection after sending
                ambiguous = True
                log.warning("purchase attempt %s uncertain: %r", attempt, e)
                last_exc = e
                await asyncio.sleep(2 * attempt)
        if not ambiguous and isinstance(last_exc, APIError):
            raise last_exc
        raise APIUncertain(repr(last_exc))
