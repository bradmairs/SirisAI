"""Price watch (NEXT_VERSION): "tell me when this drops below $300", with a link.

The page is fetched once a day (SIRISAI_PRICE_WATCH_HOUR_LOCAL, 9am) and its price read from what shops publish for search
engines: the product data in JSON-LD, or the price meta tags. Prices are never guessed from the page's words, because a
page is full of other products' prices; a shop that publishes neither, or that turns automated visitors away, is said
straight away when you ask. The address goes through the same guard as reading any web page (public sites only).

Below the price you gave: a card and a push, and the watch is done. With no price given, any new low is said and it keeps
watching. It gives up after 180 days, and says so if the page can't be read three days running.
"""

from __future__ import annotations

import html
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "prices"
KEY = "prices:watches"
MOST = 20
DAYS = 180
_SIGNS = {"USD": "$", "AUD": "$", "NZD": "$", "CAD": "$", "SGD": "$", "GBP": "£", "EUR": "€"}


class CantRead(ValueError):
    pass


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.meta: dict[str, str] = {}
        self.items: dict[str, list[str]] = {}
        self.title = ""
        self._in: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "script" and "ld+json" in a.get("type", "").lower():
            self._in = "ld"
            self.blocks.append("")
        elif tag == "title" and not self.title:
            self._in = "title"
        if tag == "meta" and a.get("content"):
            self.meta.setdefault((a.get("property") or a.get("name") or "").lower(), a["content"])
        if a.get("itemprop") in ("price", "priceCurrency") and a.get("content"):
            self.items.setdefault(a["itemprop"], []).append(a["content"])

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "title"):
            self._in = None

    def handle_data(self, data: str) -> None:
        if self._in == "ld":
            self.blocks[-1] += data
        elif self._in == "title":
            self.title += data


def _amount(value: Any) -> float | None:
    """1299, "1,299.00", "$1 299.00" and "1.299,00"."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    text = re.sub(r"[^\d.,]", "", str(value))
    if not text:
        return None
    if re.search(r",\d{1,2}$", text) and text.count(",") == 1:
        text = text.replace(".", "").replace(",", ".")
    text = text.replace(",", "")
    if text.count(".") > 1:
        return None
    try:
        return float(text) or None
    except ValueError:
        return None


def _products(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, list):
        for n in node:
            found += _products(n)
    elif isinstance(node, dict):
        kinds = node.get("@type")
        if {"Product", "ProductGroup"} & set(kinds if isinstance(kinds, list) else [kinds]):
            return [node]   # not its "related products"
        for key in ("@graph", "mainEntity", "itemListElement", "item"):
            found += _products(node.get(key))
    return found


def _offer(offers: Any) -> dict[str, Any] | None:
    """The cheapest offer that's in stock, or the cheapest."""
    rows = []
    for o in offers if isinstance(offers, list) else [offers]:
        if not isinstance(o, dict):
            continue
        spec = o.get("priceSpecification")
        spec = spec[0] if isinstance(spec, list) and spec else spec
        price = _amount(o.get("price")) or _amount(o.get("lowPrice")) or (_amount(spec.get("price")) if isinstance(spec, dict) else None)
        if price is None and o.get("offers"):
            nested = _offer(o["offers"])
            if nested:
                rows.append(nested)
            continue
        if price is not None:
            currency = o.get("priceCurrency") or (spec.get("priceCurrency") if isinstance(spec, dict) else None)
            rows.append({"price": price, "currency": str(currency or "")[:3].upper(), "in_stock": not re.search(r"OutOfStock|SoldOut|Discontinued", str(o.get("availability") or ""))})
    return min(rows, key=lambda r: (not r["in_stock"], r["price"])) if rows else None


def read_price(page: str) -> dict[str, Any]:
    """{name, price, currency, in_stock} from a product page, or CantRead."""
    parsed = _Page()
    parsed.feed(page)
    name = " ".join(html.unescape(parsed.meta.get("og:title") or parsed.title).split())[:120]
    products = []
    for block in parsed.blocks:
        try:
            products += _products(json.loads(block.strip().removesuffix(";"), strict=False))
        except ValueError:
            continue
    for product in products:
        offers = product.get("offers") or [v.get("offers") for v in product.get("hasVariant") or [] if isinstance(v, dict)]
        found = _offer(offers)
        if found:
            return {"name": " ".join(html.unescape(str(product.get("name") or name)).split())[:120], **found}
    for key in ("product:price:amount", "og:price:amount", "product:sale_price:amount"):
        price = _amount(parsed.meta.get(key))
        if price:
            return {"name": name, "price": price, "currency": parsed.meta.get(key.replace("amount", "currency"), "")[:3].upper(), "in_stock": True}
    prices = {p for p in map(_amount, parsed.items.get("price", [])) if p}
    if len(prices) == 1:   # several would be several products
        return {"name": name, "price": prices.pop(), "currency": (parsed.items.get("priceCurrency") or [""])[0][:3].upper(), "in_stock": True}
    raise CantRead("That page doesn't publish a price SirisAI can read.")


def money(price: float, currency: str) -> str:
    sign = _SIGNS.get(currency, "$" if not currency else "")
    return f"{sign}{price:,.2f}".removesuffix(".00") + (f" {currency}" if currency and not sign else "")


def look(siris: "SirisAI", url: str) -> dict[str, Any]:
    import httpx

    from app.websearch.client import WebAccessError, WebSearchClient

    client = getattr(siris, "web_client", None) or WebSearchClient()
    try:
        page = client.page(url)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        raise CantRead("That shop turns automated visitors away." if code in (401, 403, 405, 429, 503) else f"The page answered with an error ({code}).") from exc
    except (httpx.HTTPError, WebAccessError) as exc:
        raise CantRead(str(exc)[:200] or "The page couldn't be opened.") from exc
    return read_price(page)


def watches(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(KEY) or [])


def create(siris: "SirisAI", url: str, below: float | None = None, what: str = "", now: datetime | None = None) -> dict[str, Any]:
    from app.core.user_context import get_current_user_id

    now = now or datetime.now(UTC)
    items = watches(siris)
    if below is not None and below <= 0:
        raise ValueError("The price to wait for has to be more than nothing.")
    if len(items) >= MOST and not any(w["url"] == url for w in items):
        raise ValueError(f"There are already {MOST} price watches; cancel one first.")
    seen = look(siris, url)
    name = " ".join(what.split())[:120] or seen["name"] or "that"
    price = money(seen["price"], seen["currency"])
    if below is not None and seen["price"] < below and seen["in_stock"]:
        return {"watching": False, "already": True, "what": name, "price": seen["price"], "message": f"{name} is already {price}, under {money(below, seen['currency'])}."}
    items = [w for w in items if w["url"] != url]   # asked again: the new price replaces the old one
    entry = {"id": (siris.state.get(f"{KEY}:last") or 0) + 1, "url": url, "what": name, "below": below, "price": seen["price"], "lowest": seen["price"],
             "currency": seen["currency"], "until": (now + timedelta(days=DAYS)).isoformat(), "checked": now.isoformat(), "failed": 0, "user": get_current_user_id()}
    siris.state.set(f"{KEY}:last", entry["id"])
    siris.state.set(KEY, [*items, entry])
    target = f"drops below {money(below, seen['currency'])}" if below is not None else "gets cheaper"
    stock = "" if seen["in_stock"] else " and out of stock"
    return {"watching": True, "id": entry["id"], "what": name, "price": seen["price"],
            "message": f"{name} is {price} now{stock}. I'll check once a day and tell you when it {target}."}


def cancel(siris: "SirisAI", watch_id: int) -> bool:
    items = watches(siris)
    kept = [w for w in items if w["id"] != watch_id]
    siris.state.set(KEY, kept)
    return len(kept) < len(items)


def _tell(siris: "SirisAI", w: dict[str, Any], title: str, body: str, push: bool = True) -> None:
    siris.attention.raise_item(f"price:{w['id']}", "alert", title[:200], source=SOURCE, severity="attention" if push else "info", body=f"{body}\n{w['url']}".strip())
    if push and siris.tools.get("notify") is not None:
        try:
            siris.run_tool("notify", {"title": "Price drop", "message": f"{title} {w['url']}"}, trigger=f"price watch: '{w['what']}'")
        except Exception:  # noqa: BLE001 - it's in the feed either way
            logger.info("Couldn't push a price", exc_info=True)


def check(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    kept, told = [], 0
    items = watches(siris)
    for w in items:
        if datetime.fromisoformat(w["until"]) < now:
            _tell(siris, w, f"Stopped watching the price of {w['what']}", f"It's been {DAYS} days. The lowest was {money(w['lowest'], w['currency'])}.", push=False)
            continue
        try:
            seen = look(siris, w["url"])
            if w["currency"] and seen["currency"] and seen["currency"] != w["currency"]:
                raise CantRead(f"The price is in {seen['currency']} now, not {w['currency']}.")
        except CantRead as exc:
            w = {**w, "failed": w["failed"] + 1}
            if w["failed"] == 3:
                _tell(siris, w, f"Can't read the price of {w['what']} any more", f"{exc} I'll keep trying.", push=False)
            kept.append(w)
            continue
        price, was = seen["price"], w["price"]
        hit = seen["in_stock"] and (price < w["below"] if w["below"] is not None else price < w["lowest"])
        w = {**w, "price": price, "checked": now.isoformat(), "failed": 0, "lowest": min(w["lowest"], price) if seen["in_stock"] else w["lowest"]}
        if hit:
            told += 1
            _tell(siris, w, f"{w['what']} is {money(price, w['currency'])} now", f"It was {money(was, w['currency'])}." if was != price else "")
        if not hit or w["below"] is None:
            kept.append(w)
    # One added or cancelled while the pages were being read stays so.
    after = {w["id"]: w for w in watches(siris)}
    done = {w["id"] for w in items} - {w["id"] for w in kept}
    siris.state.set(KEY, [next((k for k in kept if k["id"] == i), w) for i, w in after.items() if i not in done])
    return {"checked": len(items), "told": told}
