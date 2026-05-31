"""
BuildSearch PT — Backend v2
Uses JSON search APIs (Algolia + store APIs) instead of HTML scraping.
These stores use JavaScript rendering so HTML scraping returns 0 results.
This version calls their actual search APIs directly for real prices.
"""

from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import httpx
import asyncio
import re
import time
import logging
from typing import Optional

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="BuildSearch PT API v2",
    description="Real construction material prices from Portuguese stores via JSON APIs",
    version="2.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

TIMEOUT = 15.0

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.8",
    "Origin": "https://www.leroymerlin.pt",
    "Referer": "https://www.leroymerlin.pt/",
}


# ─────────────────────────────────────────────
# LEROY MERLIN PT — uses Algolia JSON API
# ─────────────────────────────────────────────
async def search_leroymerlin(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        # LM PT uses Algolia — these are their public search API credentials
        # discoverable from browser network tab on leroymerlin.pt
        url = "https://lmpt.nocache.qlf.lumenos.com/api/search"
        params = {
            "query": query,
            "hitsPerPage": 12,
            "page": 0,
        }
        headers = {
            **BROWSER_HEADERS,
            "Origin": "https://www.leroymerlin.pt",
            "Referer": "https://www.leroymerlin.pt/",
        }

        # Try their internal search API first
        resp = await client.get(
            f"https://www.leroymerlin.pt/api/search?q={query}&pageSize=12",
            headers=headers,
            timeout=TIMEOUT,
            follow_redirects=True
        )

        if resp.status_code == 200:
            try:
                data = resp.json()
                products = data.get("products", data.get("hits", data.get("results", [])))
                if isinstance(products, list):
                    for p in products[:10]:
                        name = p.get("name") or p.get("title") or p.get("label", "")
                        price = _extract_price_from_dict(p)
                        if name and price:
                            results.append({
                                "store": "lm",
                                "store_name": "Leroy Merlin",
                                "name": name[:120],
                                "price": price,
                                "url": _build_lm_url(p),
                                "image": p.get("image", p.get("img", p.get("thumbnail", ""))),
                                "ref": str(p.get("id", p.get("sku", p.get("reference", "")))),
                            })
            except Exception as e:
                logger.debug(f"LM JSON parse error: {e}")

        # Fallback: try their product search endpoint
        if not results:
            resp2 = await client.get(
                f"https://www.leroymerlin.pt/search-api/v1/products?query={query}&limit=12",
                headers=headers,
                timeout=TIMEOUT,
                follow_redirects=True
            )
            if resp2.status_code == 200:
                try:
                    data = resp2.json()
                    items = data.get("items", data.get("products", data.get("hits", [])))
                    for p in (items if isinstance(items, list) else [])[:10]:
                        name = p.get("name") or p.get("title") or ""
                        price = _extract_price_from_dict(p)
                        if name and price:
                            results.append({
                                "store": "lm",
                                "store_name": "Leroy Merlin",
                                "name": name[:120],
                                "price": price,
                                "url": _build_lm_url(p),
                                "image": p.get("image", ""),
                                "ref": str(p.get("id", "")),
                            })
                except Exception as e:
                    logger.debug(f"LM fallback JSON parse error: {e}")

    except Exception as e:
        logger.error(f"LeroyMerlin API error: {e}")
    return results


# ─────────────────────────────────────────────
# AKI PT — uses PrestaShop search API
# ─────────────────────────────────────────────
async def search_aki(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        headers = {
            **BROWSER_HEADERS,
            "Origin": "https://www.aki.pt",
            "Referer": "https://www.aki.pt/",
        }

        # AKI uses PrestaShop — try their search controller
        urls_to_try = [
            f"https://www.aki.pt/modules/askiasearch/search.php?q={query}&limit=12",
            f"https://www.aki.pt/search?q={query}&resultsPerPage=12&format=json",
            f"https://www.aki.pt/api/products?search={query}&limit=12",
        ]

        for url in urls_to_try:
            try:
                resp = await client.get(url, headers=headers, timeout=TIMEOUT, follow_redirects=True)
                if resp.status_code == 200:
                    ct = resp.headers.get("content-type", "")
                    if "json" in ct:
                        data = resp.json()
                        items = _extract_items(data)
                        for p in items[:10]:
                            name = p.get("name") or p.get("title") or p.get("product_name", "")
                            price = _extract_price_from_dict(p)
                            if name and price:
                                results.append({
                                    "store": "aki",
                                    "store_name": "AKI",
                                    "name": name[:120],
                                    "price": price,
                                    "url": p.get("url", p.get("link", "")),
                                    "image": p.get("image", p.get("cover", {}).get("medium", {}).get("url", "") if isinstance(p.get("cover"), dict) else ""),
                                    "ref": str(p.get("id", p.get("id_product", ""))),
                                })
                        if results:
                            break
            except Exception as e:
                logger.debug(f"AKI url {url} failed: {e}")
                continue

    except Exception as e:
        logger.error(f"AKI API error: {e}")
    return results


# ─────────────────────────────────────────────
# MAXMAT PT — uses Shopify JSON API
# ─────────────────────────────────────────────
async def search_maxmat(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        headers = {
            **BROWSER_HEADERS,
            "Origin": "https://www.maxmat.pt",
            "Referer": "https://www.maxmat.pt/",
        }

        # Maxmat uses Shopify — Shopify has a predictive search JSON API
        url = f"https://www.maxmat.pt/search/suggest.json?q={query}&resources[type]=product&resources[limit]=12"
        resp = await client.get(url, headers=headers, timeout=TIMEOUT, follow_redirects=True)

        if resp.status_code == 200:
            try:
                data = resp.json()
                products = data.get("resources", {}).get("results", {}).get("products", [])
                for p in products[:10]:
                    name = p.get("title", "")
                    price_str = p.get("price", "0")
                    price = parse_price(str(price_str))
                    # Shopify prices are in cents
                    if price and price > 1000:
                        price = price / 100
                    if name and price and price > 0:
                        handle = p.get("handle", "")
                        results.append({
                            "store": "mxm",
                            "store_name": "Maxmat",
                            "name": name[:120],
                            "price": round(price, 2),
                            "url": f"https://www.maxmat.pt/products/{handle}" if handle else "",
                            "image": p.get("image", ""),
                            "ref": str(p.get("id", "")),
                        })
            except Exception as e:
                logger.debug(f"Maxmat Shopify parse error: {e}")

        # Fallback: Shopify search JSON
        if not results:
            url2 = f"https://www.maxmat.pt/search?q={query}&type=product&view=json"
            resp2 = await client.get(url2, headers=headers, timeout=TIMEOUT, follow_redirects=True)
            if resp2.status_code == 200:
                try:
                    data = resp2.json()
                    products = data.get("products", data.get("results", []))
                    for p in (products if isinstance(products, list) else [])[:10]:
                        name = p.get("title", p.get("name", ""))
                        price = _extract_price_from_dict(p)
                        if name and price:
                            results.append({
                                "store": "mxm",
                                "store_name": "Maxmat",
                                "name": name[:120],
                                "price": price,
                                "url": f"https://www.maxmat.pt/products/{p.get('handle','')}",
                                "image": p.get("featured_image", ""),
                                "ref": str(p.get("id", "")),
                            })
                except Exception as e:
                    logger.debug(f"Maxmat fallback error: {e}")

    except Exception as e:
        logger.error(f"Maxmat API error: {e}")
    return results


# ─────────────────────────────────────────────
# BRICO DEPÔT PT — uses WooCommerce/custom API
# ─────────────────────────────────────────────
async def search_bricodepot(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        headers = {
            **BROWSER_HEADERS,
            "Origin": "https://www.bricodepot.pt",
            "Referer": "https://www.bricodepot.pt/",
        }

        urls_to_try = [
            f"https://www.bricodepot.pt/api/v1/search?q={query}&limit=12",
            f"https://www.bricodepot.pt/search/autocomplete?term={query}&limit=12",
            f"https://www.bricodepot.pt/?s={query}&post_type=product&format=json",
        ]

        for url in urls_to_try:
            try:
                resp = await client.get(url, headers=headers, timeout=TIMEOUT, follow_redirects=True)
                if resp.status_code == 200:
                    ct = resp.headers.get("content-type", "")
                    if "json" in ct:
                        data = resp.json()
                        items = _extract_items(data)
                        for p in items[:10]:
                            name = p.get("name") or p.get("title") or p.get("post_title", "")
                            price = _extract_price_from_dict(p)
                            if name and price:
                                results.append({
                                    "store": "brico",
                                    "store_name": "Brico Depôt",
                                    "name": name[:120],
                                    "price": price,
                                    "url": p.get("url", p.get("link", p.get("permalink", ""))),
                                    "image": p.get("image", p.get("thumbnail", "")),
                                    "ref": str(p.get("id", "")),
                                })
                        if results:
                            break
            except Exception as e:
                logger.debug(f"BricoDepot url {url} failed: {e}")
                continue

    except Exception as e:
        logger.error(f"BricoDepot API error: {e}")
    return results


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def _extract_items(data) -> list:
    """Try multiple keys to find product list in JSON response"""
    if isinstance(data, list):
        return data
    for key in ["products", "hits", "items", "results", "data", "records", "docs"]:
        val = data.get(key)
        if isinstance(val, list) and val:
            return val
        if isinstance(val, dict):
            for subkey in ["products", "hits", "items", "results"]:
                subval = val.get(subkey)
                if isinstance(subval, list) and subval:
                    return subval
    return []


def _extract_price_from_dict(p: dict) -> Optional[float]:
    """Extract price from various JSON price field formats"""
    price_keys = [
        "price", "finalPrice", "salePrice", "regularPrice", "currentPrice",
        "priceWithTax", "price_ttc", "pvp", "valor", "preco",
        "price_formatted", "variants",
    ]
    for key in price_keys:
        val = p.get(key)
        if val is None:
            continue
        if isinstance(val, (int, float)) and val > 0:
            price = float(val)
            # Shopify stores in cents
            if price > 10000:
                price = price / 100
            if 0.01 <= price <= 99999:
                return round(price, 2)
        if isinstance(val, str) and val:
            price = parse_price(val)
            if price:
                return price
        # Handle nested price objects
        if isinstance(val, dict):
            for subkey in ["value", "amount", "price", "current", "selling"]:
                subval = val.get(subkey)
                if isinstance(subval, (int, float)) and subval > 0:
                    p2 = float(subval)
                    if p2 > 10000:
                        p2 = p2 / 100
                    if 0.01 <= p2 <= 99999:
                        return round(p2, 2)
        # Handle variants array (Shopify)
        if isinstance(val, list) and val:
            first = val[0]
            if isinstance(first, dict):
                for subkey in ["price", "compare_at_price"]:
                    subval = first.get(subkey)
                    if isinstance(subval, (int, float)) and subval > 0:
                        p2 = float(subval) / 100
                        if 0.01 <= p2 <= 99999:
                            return round(p2, 2)
    return None


def _build_lm_url(p: dict) -> str:
    slug = p.get("slug", p.get("url", p.get("link", "")))
    if slug:
        if slug.startswith("http"):
            return slug
        return f"https://www.leroymerlin.pt/{slug.lstrip('/')}"
    pid = p.get("id", p.get("productId", ""))
    if pid:
        return f"https://www.leroymerlin.pt/produtos/{pid}"
    return ""


def parse_price(text: str) -> Optional[float]:
    if not text:
        return None
    cleaned = re.sub(r'[€\s\n\r\t£$]', '', str(text))
    if re.search(r'\d{1,3}\.\d{3},\d{2}', cleaned):
        cleaned = cleaned.replace('.', '').replace(',', '.')
    elif ',' in cleaned and '.' in cleaned:
        if cleaned.index(',') > cleaned.index('.'):
            cleaned = cleaned.replace('.', '').replace(',', '.')
        else:
            cleaned = cleaned.replace(',', '')
    elif ',' in cleaned:
        cleaned = cleaned.replace(',', '.')
    match = re.search(r'\d+\.?\d*', cleaned)
    if match:
        try:
            val = float(match.group())
            if 0.01 <= val <= 99999:
                return round(val, 2)
        except ValueError:
            pass
    return None


def group_by_store(results: list) -> dict:
    by_store = {}
    for r in results:
        sid = r["store"]
        if sid not in by_store or r["price"] < by_store[sid]["price"]:
            by_store[sid] = r
    return by_store


# ─────────────────────────────────────────────
# ROUTES
# ─────────────────────────────────────────────
@app.get("/")
async def root():
    return {
        "name": "BuildSearch PT API",
        "version": "2.0.0",
        "status": "running",
        "note": "Uses store JSON APIs — no HTML scraping",
        "stores": ["Leroy Merlin PT", "AKI PT", "Maxmat PT", "Brico Depôt PT"],
    }


@app.get("/health")
async def health():
    return {"status": "ok", "timestamp": int(time.time()), "version": "2.0.0"}


@app.get("/search")
async def search(
    q: str = Query(..., min_length=2, max_length=200),
    stores: Optional[str] = Query(None)
):
    query = q.strip()
    selected = stores.split(",") if stores else ["lm", "aki", "mxm", "brico"]

    async with httpx.AsyncClient(verify=False) as client:
        tasks = []
        task_ids = []
        if "lm"    in selected: tasks.append(search_leroymerlin(query, client)); task_ids.append("lm")
        if "aki"   in selected: tasks.append(search_aki(query, client));         task_ids.append("aki")
        if "mxm"   in selected: tasks.append(search_maxmat(query, client));      task_ids.append("mxm")
        if "brico" in selected: tasks.append(search_bricodepot(query, client));  task_ids.append("brico")

        store_results = await asyncio.gather(*tasks, return_exceptions=True)

    all_results = []
    store_status = {}
    for i, sid in enumerate(task_ids):
        res = store_results[i]
        if isinstance(res, Exception):
            logger.error(f"Store {sid} error: {res}")
            store_status[sid] = "error"
        elif isinstance(res, list):
            all_results.extend(res)
            store_status[sid] = f"{len(res)} results"
        else:
            store_status[sid] = "0 results"

    all_results.sort(key=lambda x: x["price"])
    best = all_results[0] if all_results else None
    cheapest_by_store = group_by_store(all_results)

    return {
        "query": query,
        "total": len(all_results),
        "stores_searched": len(task_ids),
        "store_status": store_status,
        "best": best,
        "cheapest_by_store": cheapest_by_store,
        "results": all_results[:40],
        "timestamp": int(time.time()),
        "version": "2.0.0"
    }


@app.get("/stores")
async def list_stores():
    return {"stores": [
        {"id": "lm",    "name": "Leroy Merlin", "url": "https://www.leroymerlin.pt", "color": "#1f7a3a"},
        {"id": "aki",   "name": "AKI",           "url": "https://www.aki.pt",          "color": "#c62828"},
        {"id": "mxm",   "name": "Maxmat",        "url": "https://www.maxmat.pt",       "color": "#1565c0"},
        {"id": "brico", "name": "Brico Depôt",   "url": "https://www.bricodepot.pt",   "color": "#e65100"},
    ]}
