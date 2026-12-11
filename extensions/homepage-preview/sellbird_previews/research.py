"""Gather raw material about one business: its Google listing, reviews and site.

Everything returned here is untrusted: it came from Google users and the
business's own website. It only ever reaches the model fenced, and the page is
rendered from the validated profile, never from this.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger("sellbird_previews.research")

API = "https://api.dataforseo.com/v3"
REVIEW_WAIT_SECONDS = 180
REVIEW_POLL_SECONDS = 10
MAX_PAGES = 4
MAX_PAGE_BYTES = 1_500_000
MAX_TEXT_PER_PAGE = 6000
# Pages worth reading after the homepage, by link text or path.
_USEFUL = re.compile(r"about|service|what-we-do|team|contact|our-work|projects|equipment|repair",
                     re.IGNORECASE)


class ResearchError(RuntimeError):
    pass


@dataclass
class Research:
    business_id: str                  # "cid:123" or "place_id:Ch..."
    listing: dict = field(default_factory=dict)
    reviews: list[dict] = field(default_factory=list)
    site_pages: list[dict] = field(default_factory=list)   # {url, title, text}
    cost_usd: float = 0.0
    notes: list[str] = field(default_factory=list)


def parse_business_id(raw: str) -> str:
    """Normalise "dataforseo:cid:1", "cid:1", a bare number, or a place id."""
    raw = (raw or "").strip()
    raw = raw.removeprefix("dataforseo:")
    if raw.startswith(("cid:", "place_id:", "name:")):
        return raw
    if raw.isdigit():
        return f"cid:{raw}"
    if raw:
        return f"place_id:{raw}"
    raise ResearchError("no business id given")


def _auth(env) -> dict:
    if not (env.dataforseo_login and env.dataforseo_password):
        raise ResearchError("DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD aren't set in .env")
    token = base64.b64encode(f"{env.dataforseo_login}:{env.dataforseo_password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _first_task(body: dict) -> dict:
    tasks = body.get("tasks") or []
    if not tasks:
        raise ResearchError(f"DataForSEO returned no task: {body.get('status_message')}")
    return tasks[0]


async def fetch_listing(client: httpx.AsyncClient, env, business_id: str,
                        location_code: int = 2840) -> tuple[dict, float]:
    # "name:Acme Gym Repair, Denver" looks the business up by name; Google
    # picks the best match, so check the listing it returns is the right one.
    keyword = business_id.removeprefix("name:")
    r = await client.post(f"{API}/business_data/google/my_business_info/live",
                          headers=_auth(env), json=[{
                              "keyword": keyword, "location_code": location_code,
                              "language_code": "en"}])
    r.raise_for_status()
    task = _first_task(r.json())
    if task.get("status_code") != 20000:
        raise ResearchError(f"listing lookup failed: {task.get('status_message')}")
    items = ((task.get("result") or [{}])[0] or {}).get("items") or []
    if not items:
        raise ResearchError("Google has no listing for that id")
    return items[0], float(task.get("cost") or 0)


async def fetch_reviews(client: httpx.AsyncClient, env, listing: dict,
                        depth: int = 30) -> tuple[list[dict], float, str]:
    """Post a reviews task, then poll for it. Returns (reviews, cost, note)."""
    task: dict = {"language_code": "en", "depth": depth, "sort_by": "relevant"}
    if listing.get("cid"):
        task["cid"] = str(listing["cid"])
    elif listing.get("place_id"):
        task["place_id"] = listing["place_id"]
    else:
        return [], 0.0, "no cid or place id to look reviews up by"
    if listing.get("latitude") is not None and listing.get("longitude") is not None:
        task["location_coordinate"] = f"{listing['latitude']:.7f},{listing['longitude']:.7f},2000"
    else:
        task["location_code"] = 2840
    r = await client.post(f"{API}/business_data/google/reviews/task_post",
                          headers=_auth(env), json=[task])
    r.raise_for_status()
    posted = _first_task(r.json())
    if posted.get("status_code") not in (20100, 20000):
        return [], 0.0, f"reviews task refused: {posted.get('status_message')}"
    task_id = posted["id"]
    cost = float(posted.get("cost") or 0)
    waited = 0
    while waited < REVIEW_WAIT_SECONDS:
        await asyncio.sleep(REVIEW_POLL_SECONDS)
        waited += REVIEW_POLL_SECONDS
        g = await client.get(f"{API}/business_data/google/reviews/task_get/{task_id}",
                             headers=_auth(env))
        g.raise_for_status()
        got = _first_task(g.json())
        code = got.get("status_code")
        if code == 20000:
            result = (got.get("result") or [{}])[0] or {}
            items = result.get("items") or []
            reviews = [{
                "rating": (i.get("rating") or {}).get("value"),
                "text": (i.get("review_text") or "")[:1200],
                "owner_answer": bool(i.get("owner_answer")),
            } for i in items if i.get("review_text")]
            return reviews, cost + float(got.get("cost") or 0), ""
        if code not in (40601, 40602):   # 40601/40602: task in queue / handed
            return [], cost, f"reviews task failed: {got.get('status_message')}"
    return [], cost, f"reviews not ready after {REVIEW_WAIT_SECONDS}s; built without them"


def _page_text(html: str, url: str) -> tuple[str, str, list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form"]):
        tag.decompose()
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()[:MAX_TEXT_PER_PAGE]
    host = urlparse(url).netloc.lower()
    links = []
    for a in soup.find_all("a", href=True):
        href = urljoin(url, a["href"]).split("#")[0]
        p = urlparse(href)
        if p.scheme in ("http", "https") and p.netloc.lower() == host and href != url:
            if _USEFUL.search(href) or _USEFUL.search(a.get_text(" ") or ""):
                links.append(href)
    return title, text, list(dict.fromkeys(links))


async def fetch_site(website: str) -> tuple[list[dict], str]:
    """The homepage and a few useful internal pages, through Sellbird's
    public-only HTTP transport (no private addresses, bounded size)."""
    from sellbird.public_http import PublicHTTPTransport
    if not website:
        return [], "no website"
    if not website.startswith(("http://", "https://")):
        website = "https://" + website
    pages: list[dict] = []
    queue = [website]
    seen: set[str] = set()
    async with httpx.AsyncClient(transport=PublicHTTPTransport(), timeout=15,
                                 follow_redirects=True, max_redirects=5,
                                 headers={"User-Agent": "Mozilla/5.0 (preview builder)"}) as c:
        while queue and len(pages) < MAX_PAGES:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            try:
                r = await c.get(url)
            except Exception as e:  # noqa: BLE001 - any fetch failure just skips the page
                if not pages:
                    return [], f"couldn't fetch the site ({type(e).__name__})"
                continue
            if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
                continue
            html = r.text[:MAX_PAGE_BYTES]
            title, text, links = _page_text(html, str(r.url))
            pages.append({"url": str(r.url), "title": title, "text": text})
            if len(pages) == 1:
                queue.extend(links[:MAX_PAGES * 2])
    if pages:
        return pages, ""
    return await _fetch_site_rendered(website)


async def _fetch_site_rendered(website: str) -> tuple[list[dict], str]:
    """Fallback for sites that refuse plain requests: Cloudflare Browser
    Rendering, through the crawler Sellbird's trainer already uses."""
    import os

    from sellbird.trainer import CloudflareCrawler
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not (account and token):
        return [], "the site refused plain requests, and Cloudflare isn't set up to render it"
    try:
        found = await CloudflareCrawler(account, token).crawl(website, max_pages=MAX_PAGES, depth=1)
    except Exception as e:  # noqa: BLE001
        return [], f"the site refused plain requests; rendering failed too ({type(e).__name__})"
    pages = [{"url": u, "title": "", "text": re.sub(r"\s+", " ", md or "").strip()[:MAX_TEXT_PER_PAGE]}
             for u, md in list(found.items())[:MAX_PAGES] if (md or "").strip()]
    return pages, "" if pages else "the site returned no readable pages, even rendered"


async def research(env, business_id: str, website_override: str = "",
                   with_reviews: bool = True) -> Research:
    out = Research(business_id=parse_business_id(business_id))
    async with httpx.AsyncClient(timeout=60) as client:
        out.listing, cost = await fetch_listing(client, env, out.business_id)
        out.cost_usd += cost
        website = website_override or out.listing.get("url") or out.listing.get("domain") or ""
        site_job = asyncio.create_task(fetch_site(website))
        if with_reviews:
            out.reviews, cost, note = await fetch_reviews(client, env, out.listing)
            out.cost_usd += cost
            if note:
                out.notes.append(note)
        out.site_pages, note = await site_job
        if note:
            out.notes.append(note)
    return out
