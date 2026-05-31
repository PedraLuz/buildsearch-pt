"""
BuildSearch PT — Backend Scraper
Scrapes: Leroy Merlin PT, AKI PT, Maxmat PT, Brico Depôt PT
Deploy on Render.com (free tier) or Railway
"""

from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
import asyncio
import re
import json
import time
from typing import Optional
from bs4 import BeautifulSoup
from urllib.parse import quote_plus, urljoin
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="BuildSearch PT API",
    description="Real-time construction material price comparison across Portuguese stores",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── HEADERS (rotate to avoid blocks) ──
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Cache-Control": "max-age=0",
}

TIMEOUT = 12.0

# ─────────────────────────────────────────────
# LEROY MERLIN PT
# ─────────────────────────────────────────────
async def scrape_leroymerlin(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        url = f"https://www.leroymerlin.pt/pesquisa?q={quote_plus(query)}&page=1"
        resp = await client.get(url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning(f"LeroyMerlin returned {resp.status_code}")
            return results

        soup = BeautifulSoup(resp.text, "html.parser")

        # Try multiple selectors (site may update)
        cards = (
            soup.select("article.product-item") or
            soup.select("[data-testid='product-card']") or
            soup.select(".product-card") or
            soup.select("li.product")
        )

        for card in cards[:8]:
            try:
                # Name
                name_el = (
                    card.select_one("[data-testid='product-name']") or
                    card.select_one(".product-name") or
                    card.select_one("h2") or
                    card.select_one("h3")
                )
                name = name_el.get_text(strip=True) if name_el else None
                if not name:
                    continue

                # Price
                price_el = (
                    card.select_one("[data-testid='product-price']") or
                    card.select_one(".product-price") or
                    card.select_one(".price") or
                    card.select_one("[class*='price']")
                )
                price_text = price_el.get_text(strip=True) if price_el else ""
                price = parse_price(price_text)
                if not price:
                    continue

                # URL
                link_el = card.select_one("a[href]")
                product_url = ""
                if link_el:
                    href = link_el.get("href", "")
                    product_url = href if href.startswith("http") else f"https://www.leroymerlin.pt{href}"

                # Image
                img_el = card.select_one("img")
                image = img_el.get("src") or img_el.get("data-src") if img_el else ""

                # Reference
                ref = card.get("data-product-id") or card.get("data-sku") or ""

                results.append({
                    "store": "lm",
                    "store_name": "Leroy Merlin",
                    "name": clean_name(name),
                    "price": price,
                    "url": product_url,
                    "image": image,
                    "ref": ref,
                })
            except Exception as e:
                logger.debug(f"LM card parse error: {e}")
                continue

    except Exception as e:
        logger.error(f"LeroyMerlin scrape error: {e}")

    return results


# ─────────────────────────────────────────────
# AKI PT
# ─────────────────────────────────────────────
async def scrape_aki(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        url = f"https://www.aki.pt/pesquisa?q={quote_plus(query)}"
        resp = await client.get(url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning(f"AKI returned {resp.status_code}")
            return results

        soup = BeautifulSoup(resp.text, "html.parser")

        cards = (
            soup.select(".product-miniature") or
            soup.select("article.product") or
            soup.select(".product-item") or
            soup.select("[class*='ProductCard']")
        )

        for card in cards[:8]:
            try:
                name_el = (
                    card.select_one(".product-title") or
                    card.select_one("h2") or
                    card.select_one("h3") or
                    card.select_one("[class*='name']")
                )
                name = name_el.get_text(strip=True) if name_el else None
                if not name:
                    continue

                price_el = (
                    card.select_one(".price") or
                    card.select_one("[class*='price']") or
                    card.select_one(".product-price")
                )
                price_text = price_el.get_text(strip=True) if price_el else ""
                price = parse_price(price_text)
                if not price:
                    continue

                link_el = card.select_one("a[href]")
                product_url = ""
                if link_el:
                    href = link_el.get("href", "")
                    product_url = href if href.startswith("http") else f"https://www.aki.pt{href}"

                img_el = card.select_one("img")
                image = img_el.get("src") or img_el.get("data-src") if img_el else ""

                results.append({
                    "store": "aki",
                    "store_name": "AKI",
                    "name": clean_name(name),
                    "price": price,
                    "url": product_url,
                    "image": image,
                    "ref": "",
                })
            except Exception as e:
                logger.debug(f"AKI card parse error: {e}")
                continue

    except Exception as e:
        logger.error(f"AKI scrape error: {e}")

    return results


# ─────────────────────────────────────────────
# MAXMAT PT
# ─────────────────────────────────────────────
async def scrape_maxmat(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        # Maxmat uses a search endpoint
        url = f"https://www.maxmat.pt/search?q={quote_plus(query)}&type=product"
        resp = await client.get(url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning(f"Maxmat returned {resp.status_code}")
            return results

        soup = BeautifulSoup(resp.text, "html.parser")

        cards = (
            soup.select(".product-item") or
            soup.select("[class*='product-card']") or
            soup.select("li.grid__item") or
            soup.select(".card-wrapper")
        )

        for card in cards[:8]:
            try:
                name_el = (
                    card.select_one(".card__heading") or
                    card.select_one(".product-item-name") or
                    card.select_one("h2") or
                    card.select_one("h3")
                )
                name = name_el.get_text(strip=True) if name_el else None
                if not name:
                    continue

                price_el = (
                    card.select_one(".price-item--regular") or
                    card.select_one(".price") or
                    card.select_one("[class*='price']")
                )
                price_text = price_el.get_text(strip=True) if price_el else ""
                price = parse_price(price_text)
                if not price:
                    continue

                link_el = card.select_one("a[href]")
                product_url = ""
                if link_el:
                    href = link_el.get("href", "")
                    product_url = href if href.startswith("http") else f"https://www.maxmat.pt{href}"

                img_el = card.select_one("img")
                image = img_el.get("src") or img_el.get("data-src") if img_el else ""

                results.append({
                    "store": "mxm",
                    "store_name": "Maxmat",
                    "name": clean_name(name),
                    "price": price,
                    "url": product_url,
                    "image": image,
                    "ref": "",
                })
            except Exception as e:
                logger.debug(f"Maxmat card parse error: {e}")
                continue

    except Exception as e:
        logger.error(f"Maxmat scrape error: {e}")

    return results


# ─────────────────────────────────────────────
# BRICO DEPÔT PT
# ─────────────────────────────────────────────
async def scrape_bricodepot(query: str, client: httpx.AsyncClient) -> list:
    results = []
    try:
        url = f"https://www.bricodepot.pt/search/?q={quote_plus(query)}"
        resp = await client.get(url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning(f"BricoDepot returned {resp.status_code}")
            return results

        soup = BeautifulSoup(resp.text, "html.parser")

        cards = (
            soup.select(".product-item") or
            soup.select("article.product") or
            soup.select(".productBlock") or
            soup.select("[class*='product-card']")
        )

        for card in cards[:8]:
            try:
                name_el = (
                    card.select_one(".product-name") or
                    card.select_one("h2") or
                    card.select_one("h3") or
                    card.select_one("[class*='title']")
                )
                name = name_el.get_text(strip=True) if name_el else None
                if not name:
                    continue

                price_el = (
                    card.select_one(".price") or
                    card.select_one("[class*='price']") or
                    card.select_one(".product-price")
                )
                price_text = price_el.get_text(strip=True) if price_el else ""
                price = parse_price(price_text)
                if not price:
                    continue

                link_el = card.select_one("a[href]")
                product_url = ""
                if link_el:
                    href = link_el.get("href", "")
                    product_url = href if href.startswith("http") else f"https://www.bricodepot.pt{href}"

                img_el = card.select_one("img")
                image = img_el.get("src") or img_el.get("data-src") if img_el else ""

                results.append({
                    "store": "brico",
                    "store_name": "Brico Depôt",
                    "name": clean_name(name),
                    "price": price,
                    "url": product_url,
                    "image": image,
                    "ref": "",
                })
            except Exception as e:
                logger.debug(f"BricoDepot card parse error: {e}")
                continue

    except Exception as e:
        logger.error(f"BricoDepot scrape error: {e}")

    return results


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def parse_price(text: str) -> Optional[float]:
    """Extract float price from any price string format"""
    if not text:
        return None
    # Remove currency symbols, spaces, newlines
    cleaned = re.sub(r'[€\s\n\r\t]', '', text)
    # Handle both comma and dot decimal separators
    # Portuguese format: 1.234,56 → 1234.56
    if re.search(r'\d{1,3}\.\d{3},\d{2}', cleaned):
        cleaned = cleaned.replace('.', '').replace(',', '.')
    elif ',' in cleaned and '.' in cleaned:
        # 1,234.56 format
        cleaned = cleaned.replace(',', '')
    elif ',' in cleaned:
        # 12,99 → 12.99
        cleaned = cleaned.replace(',', '.')
    # Extract first valid float
    match = re.search(r'\d+\.?\d*', cleaned)
    if match:
        try:
            val = float(match.group())
            if 0.01 <= val <= 99999:
                return round(val, 2)
        except ValueError:
            pass
    return None


def clean_name(name: str) -> str:
    """Clean and truncate product name"""
    name = re.sub(r'\s+', ' ', name).strip()
    return name[:120] if len(name) > 120 else name


def group_by_store(results: list) -> dict:
    """Group results by store, keep cheapest per store"""
    by_store = {}
    for r in results:
        sid = r["store"]
        if sid not in by_store or r["price"] < by_store[sid]["price"]:
            by_store[sid] = r
    return by_store


def find_best(results: list) -> Optional[dict]:
    if not results:
        return None
    return min(results, key=lambda x: x["price"])


# ─────────────────────────────────────────────
# ROUTES
# ─────────────────────────────────────────────
@app.get("/")
async def root():
    return {
        "name": "BuildSearch PT API",
        "version": "1.0.0",
        "status": "running",
        "stores": ["Leroy Merlin", "AKI", "Maxmat", "Brico Depôt"],
        "docs": "/docs"
    }


@app.get("/health")
async def health():
    return {"status": "ok", "timestamp": int(time.time())}


@app.get("/search")
async def search(
    q: str = Query(..., min_length=2, max_length=200, description="Search query"),
    stores: Optional[str] = Query(None, description="Comma-separated store IDs: lm,aki,mxm,brico")
):
    """
    Search for construction materials across all Portuguese stores.
    Returns real-time scraped prices.
    """
    if not q or len(q.strip()) < 2:
        raise HTTPException(status_code=400, detail="Query too short")

    query = q.strip()
    selected = stores.split(",") if stores else ["lm", "aki", "mxm", "brico"]

    # Run all scrapers concurrently
    async with httpx.AsyncClient() as client:
        tasks = []
        if "lm" in selected:
            tasks.append(("lm", scrape_leroymerlin(query, client)))
        if "aki" in selected:
            tasks.append(("aki", scrape_aki(query, client)))
        if "mxm" in selected:
            tasks.append(("mxm", scrape_maxmat(query, client)))
        if "brico" in selected:
            tasks.append(("brico", scrape_bricodepot(query, client)))

        store_results = await asyncio.gather(*[t[1] for t in tasks], return_exceptions=True)

    # Flatten all results, skip errors
    all_results = []
    store_status = {}
    for i, (store_id, _) in enumerate(tasks):
        res = store_results[i]
        if isinstance(res, Exception):
            logger.error(f"Store {store_id} failed: {res}")
            store_status[store_id] = "error"
        elif isinstance(res, list):
            all_results.extend(res)
            store_status[store_id] = f"{len(res)} results"
        else:
            store_status[store_id] = "no results"

    # Sort all results by price
    all_results.sort(key=lambda x: x["price"])

    best = find_best(all_results)
    cheapest_by_store = group_by_store(all_results)

    return {
        "query": query,
        "total": len(all_results),
        "stores_searched": len(tasks),
        "store_status": store_status,
        "best": best,
        "cheapest_by_store": cheapest_by_store,
        "results": all_results[:40],  # Return top 40
        "timestamp": int(time.time())
    }


@app.get("/stores")
async def list_stores():
    return {
        "stores": [
            {"id": "lm",    "name": "Leroy Merlin", "url": "https://www.leroymerlin.pt", "color": "#1f7a3a"},
            {"id": "aki",   "name": "AKI",           "url": "https://www.aki.pt",          "color": "#c62828"},
            {"id": "mxm",   "name": "Maxmat",        "url": "https://www.maxmat.pt",       "color": "#1565c0"},
            {"id": "brico", "name": "Brico Depôt",   "url": "https://www.bricodepot.pt",   "color": "#e65100"},
        ]
    }
