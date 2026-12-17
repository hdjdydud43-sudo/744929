"""
tgmandi_api.py — TGMandi REST API v1 wrapper (async, aiohttp)
Base URL : https://tgmandi.myvipsite.fun/api/v1
Auth     : X-Api-Key header
"""

import asyncio
import logging
from datetime import datetime, timezone

import aiohttp

logger = logging.getLogger(__name__)

BASE_URL = "https://tgmandi.myvipsite.fun/api/v1"

# Flag map: ISO-2 → emoji
FLAG_MAP: dict[str, str] = {
    "IN": "🇮🇳", "US": "🇺🇸", "MM": "🇲🇲", "BD": "🇧🇩", "PH": "🇵🇭",
    "NG": "🇳🇬", "ID": "🇮🇩", "MX": "🇲🇽", "TH": "🇹🇭", "IR": "🇮🇷",
    "PK": "🇵🇰", "GH": "🇬🇭", "MY": "🇲🇾", "VE": "🇻🇪", "KH": "🇰🇭",
    "LK": "🇱🇰", "EC": "🇪🇨", "CM": "🇨🇲", "GT": "🇬🇹", "PA": "🇵🇦",
    "CR": "🇨🇷", "CL": "🇨🇱", "RU": "🇷🇺", "BR": "🇧🇷", "AR": "🇦🇷",
    "CO": "🇨🇴", "PE": "🇵🇪", "EG": "🇪🇬", "ET": "🇪🇹", "KE": "🇰🇪",
    "TZ": "🇹🇿", "UG": "🇺🇬", "ZA": "🇿🇦", "GH": "🇬🇭", "SN": "🇸🇳",
    "MA": "🇲🇦", "DZ": "🇩🇿", "TN": "🇹🇳", "GB": "🇬🇧", "FR": "🇫🇷",
    "DE": "🇩🇪", "IT": "🇮🇹", "ES": "🇪🇸", "TR": "🇹🇷", "UA": "🇺🇦",
    "PL": "🇵🇱", "RO": "🇷🇴", "NL": "🇳🇱", "BE": "🇧🇪", "SE": "🇸🇪",
    "NO": "🇳🇴", "DK": "🇩🇰", "FI": "🇫🇮", "PT": "🇵🇹", "GR": "🇬🇷",
    "CZ": "🇨🇿", "HU": "🇭🇺", "BG": "🇧🇬", "RS": "🇷🇸", "HR": "🇭🇷",
    "SK": "🇸🇰", "SI": "🇸🇮", "LT": "🇱🇹", "LV": "🇱🇻", "EE": "🇪🇪",
    "KZ": "🇰🇿", "UZ": "🇺🇿", "AZ": "🇦🇿", "GE": "🇬🇪", "AM": "🇦🇲",
    "TJ": "🇹🇯", "KG": "🇰🇬", "TM": "🇹🇲", "AF": "🇦🇫", "NP": "🇳🇵",
    "LK": "🇱🇰", "MV": "🇲🇻", "BT": "🇧🇹", "VN": "🇻🇳", "KH": "🇰🇭",
    "LA": "🇱🇦", "TW": "🇹🇼", "HK": "🇭🇰", "SG": "🇸🇬", "JP": "🇯🇵",
    "KR": "🇰🇷", "CN": "🇨🇳", "MN": "🇲🇳", "AU": "🇦🇺", "NZ": "🇳🇿",
    "SA": "🇸🇦", "AE": "🇦🇪", "QA": "🇶🇦", "KW": "🇰🇼", "BH": "🇧🇭",
    "OM": "🇴🇲", "YE": "🇾🇪", "IQ": "🇮🇶", "SY": "🇸🇾", "JO": "🇯🇴",
    "LB": "🇱🇧", "PS": "🇵🇸", "IL": "🇮🇱",
}

def get_flag(iso2: str) -> str:
    code = str(iso2 or "").strip().upper()
    code = {"UK": "GB", "EL": "GR"}.get(code, code)
    if code in FLAG_MAP:
        return FLAG_MAP[code]
    if len(code) == 2 and code.isascii() and code.isalpha():
        return "".join(chr(ord(ch) + 127397) for ch in code)
    return "🌐"

def fmt_ts(ts) -> str:
    if not ts:
        return "Unknown"
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%d %b %Y %H:%M UTC")
    except Exception:
        return str(ts)

def fmt_last_seen(ts) -> str:
    if not ts:
        return "Unknown"
    try:
        diff = int(datetime.now(timezone.utc).timestamp()) - int(ts)
        if diff < 60:
            return f"{diff}s ago"
        elif diff < 3600:
            return f"{diff // 60}m ago"
        elif diff < 86400:
            return f"{diff // 3600}h ago"
        else:
            return f"{diff // 86400}d ago"
    except Exception:
        return "Unknown"


class TGMandiAPI:
    def __init__(self, cfg: dict):
        self.api_key  = cfg.get("tgmandi_api_key", "")
        self.base_url = cfg.get("tgmandi_api_url", BASE_URL).rstrip("/")
        self._headers = {
            "X-Api-Key":   self.api_key,
            "Content-Type": "application/json",
        }
        self._iso2: dict = {}        # ISO-3 code -> ISO-2 (filled by get_countries)
        self._page_size: dict = {}   # country code -> real API page size

    _STATUS_CODES = {
        401: "unauthorized", 402: "insufficient_balance", 403: "forbidden",
        404: "not_found", 409: "price_changed", 410: "not_available",
        422: "invalid_request", 429: "rate_limited", 502: "service_error",
        503: "maintenance",
    }

    @classmethod
    def _error_code(cls, data, status: int) -> str:
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            code = err.get("code") or err.get("message")
            if code:
                return str(code)
        elif isinstance(err, str) and err:
            return err
        return cls._STATUS_CODES.get(status, "api_error")

    async def _request(self, method: str, path: str, params: dict = None,
                       json: dict = None, timeout: int = 15) -> dict:
        """All failures are raised as ValueError(<code>); network problems -> 'network_error'."""
        url = f"{self.base_url}{path}"
        try:
            async with aiohttp.ClientSession() as s:
                async with s.request(method, url, headers=self._headers, params=params, json=json,
                                     timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                    status = r.status
                    try:
                        data = await r.json(content_type=None)
                    except Exception:
                        data = None
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.warning("TGMandi %s %s network error: %r", method, path, exc)
            raise ValueError("network_error")
        if not isinstance(data, dict):
            raise ValueError(self._STATUS_CODES.get(status, f"http_{status}"))
        if not data.get("ok"):
            raise ValueError(self._error_code(data, status))
        return data

    async def _get(self, path: str, params: dict = None) -> dict:
        return await self._request("GET", path, params=params)

    async def _post(self, path: str, json: dict = None, timeout: int = 30) -> dict:
        return await self._request("POST", path, json=json or {}, timeout=timeout)

    # ── Profile ────────────────────────────────────────────────────────────────

    async def get_me(self) -> dict:
        data = await self._get("/me")
        return data["data"]

    # ── Countries ──────────────────────────────────────────────────────────────

    async def get_countries(self, server: int = 1) -> list:
        """
        Returns list of countries sorted by min price.
        Each: {code, iso2, name, flag, min_price, stock}
        min_price & stock fetched from first-page accounts call per country.
        Uses a lightweight approach: just country list, prices filled lazily.
        """
        data = await self._get("/countries")
        raw  = data["data"]["countries"]

        # Build country list with flag; min_price filled from accounts call
        countries = []
        for c in raw:
            raw_code = c.get("iso2") or c.get("code") or ""
            iso2 = str(raw_code).strip().upper()[:2]
            self._iso2[str(c.get("code", iso2))] = iso2
            countries.append({
                "code":      c.get("code", iso2),
                "iso2":      iso2,
                "name":      c.get("name", iso2),
                "flag":      get_flag(iso2),
                "min_price": 0.0,
                "stock":     0,
            })
        return countries

    async def get_countries_with_prices(self, server: int = 1) -> list:
        """
        Countries + min price + stock.
        Calls /accounts once per country is expensive for 100+ countries,
        so we call /accounts with page=1 to get the cheapest and total.
        Batches 5 at a time to avoid hammering.
        """
        countries = await self.get_countries(server)

        import asyncio

        async def enrich(c: dict):
            try:
                res = await self._get("/accounts", {"country": c["code"], "sort": "price_asc", "page": 1})
                items = res["data"].get("items", [])
                total = res["data"].get("total", 0)
                c["stock"]     = total
                c["min_price"] = items[0]["price"] if items else 0.0
            except Exception as exc:
                if server == 2 and "rate_limited" in str(exc).lower():
                    raise
                c["stock"]     = 0
                c["min_price"] = 0.0
            return c

        # Keep Server 1 behavior as-is; limit Server 2 to two in-flight calls.
        results = []
        batch_size = 2 if server == 2 else 8
        for i in range(0, len(countries), batch_size):
            batch = countries[i:i + batch_size]
            if server == 2:
                tasks = [asyncio.create_task(enrich(c)) for c in batch]
                try:
                    enriched = await asyncio.gather(*tasks)
                except Exception:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    raise
            else:
                enriched = await asyncio.gather(*[enrich(c) for c in batch])
            results.extend(enriched)

        # Filter out zero-stock, sort by min_price
        results = [c for c in results if c["stock"] > 0]
        results.sort(key=lambda x: x["min_price"])
        return results

    # ── Accounts ───────────────────────────────────────────────────────────────

    def _flag_for(self, country: str) -> str:
        country = str(country or "")
        return get_flag(self._iso2.get(country) or country[:2])

    async def get_accounts(self, country_code: str, page: int = 1,
                            filters: dict = None, cursor: str = None) -> dict:
        params = {"country": country_code, "sort": "price_asc"}
        if cursor:
            params["cursor"] = cursor
        else:
            params["page"] = page
        if filters:
            params.update(filters)
        data  = await self._get("/accounts", params)
        raw   = data["data"]
        items = raw.get("items", [])
        has_more = raw.get("has_more", False)
        if has_more and items:
            self._page_size[country_code] = len(items)

        for item in items:
            item["flag"]          = self._flag_for(item.get("country", ""))
            item["uploaded_fmt"]  = fmt_ts(item.get("uploaded_at"))
            item["last_seen_fmt"] = fmt_last_seen(item.get("last_seen"))

        return {
            "accounts":     items,
            "total_stock":  raw.get("total", len(items)),
            "has_more":     has_more,
            "next_cursor":  raw.get("next", ""),
            "page_size":    self._page_size.get(country_code, 0),
        }

    async def get_account_detail(self, acc_id: str) -> dict:
        data = await self._get(f"/accounts/{acc_id}")
        acc  = data["data"]["account"]
        acc["flag"]          = self._flag_for(acc.get("country", ""))
        acc["uploaded_fmt"]  = fmt_ts(acc.get("uploaded_at"))
        acc["last_seen_fmt"] = fmt_last_seen(acc.get("last_seen"))
        return acc

    # ── Orders ─────────────────────────────────────────────────────────────────

    async def buy_account(self, acc_id: str, max_price: float = None) -> dict:
        payload = {}
        if max_price is not None:
            payload["max_price"] = max_price
        data = await self._post(f"/accounts/{acc_id}/buy", payload, timeout=30)
        return data["data"]

    async def bulk_buy(self, country: str, quantity: int, max_price: float = None) -> dict:
        payload = {"country": country, "quantity": quantity}
        if max_price is not None:
            payload["max_price"] = max_price
        data = await self._post("/bulk-buy", payload, timeout=90)
        return data["data"]

    async def get_orders(self, limit: int = 50, offset: int = 0) -> list:
        data = await self._get("/orders", {"limit": limit, "offset": offset})
        return data["data"]["orders"]

    async def get_order(self, order_no: str) -> dict:
        data = await self._get(f"/orders/{order_no}")
        return data["data"]["order"]

    async def get_login_code(self, order_no: str) -> dict:
        data = await self._get(f"/orders/{order_no}/code")
        return data["data"]

    async def terminate_bot_session(self, order_no: str) -> dict:
        data = await self._post(f"/orders/{order_no}/terminate-bot-session")
        return data["data"]

    async def terminate_all_sessions(self, order_no: str) -> dict:
        data = await self._post(f"/orders/{order_no}/terminate-sessions")
        return data["data"]

    async def get_transactions(self) -> list:
        data = await self._get("/transactions")
        return data["data"]["transactions"]

    async def get_origins(self) -> list:
        data = await self._get("/origins")
        return data["data"]["origins"]

    async def bulk_session_zip(self, order_nos: list) -> bytes:
        url = f"{self.base_url}/orders/bulk-session"
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(url, headers=self._headers,
                                 params={"order_nos": ",".join(order_nos)},
                                 timeout=aiohttp.ClientTimeout(total=90)) as r:
                    if r.status >= 400 or "json" in (r.content_type or "").lower():
                        try:
                            data = await r.json(content_type=None)
                        except Exception:
                            data = None
                        raise ValueError(self._error_code(data, r.status))
                    return await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise ValueError("network_error")

    # ── System ─────────────────────────────────────────────────────────────────

    async def health(self) -> dict:
        data = await self._get("/health")
        return data["data"]

    async def get_notice(self) -> str | None:
        try:
            data = await self._get("/notice")
            n = data["data"]
            if n.get("enabled"):
                return n.get("text", "")
        except Exception:
            pass
        return None
