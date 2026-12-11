"""Sellbird extension entry point: `sellbird preview setup|build|list`.

A build: Google listing + reviews + current site → profile (Claude) →
static page → Cloudflare → verified URL. Everything a build produced is kept
under data/previews/<business>/ so a rebuild reuses the same URL.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path


def _data_dir() -> Path:
    from sellbird.state import DB_PATH
    d = Path(DB_PATH).parent / "previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40] or "business"


def _job_dir(business_id: str) -> Path:
    d = _data_dir() / re.sub(r"[^A-Za-z0-9_-]+", "_", business_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, default=str))


async def _setup_info(force: bool = False) -> dict:
    from . import publish
    cache = _data_dir() / "cloudflare.json"
    info = {} if force else _read(cache)
    # The Worker carries the lead address: set it up again when that changes.
    if not info or info.get("lead_to", "") != publish.lead_settings()[0]:
        info = await publish.setup()
        _write(cache, info)
    return info


async def build(business: str, *, website: str = "", reviews: bool = True,
                do_publish: bool = True, made_by: str = "", reuse_research: bool = False) -> dict:
    from sellbird.brain import Brain
    from sellbird.config import load_config, load_env
    from sellbird.state import StateManager

    from . import publish as pub
    from .profile import build_profile
    from .render import render
    from .research import Research, parse_business_id, research

    env = load_env()
    config = load_config()
    business_id = parse_business_id(business)
    d = _job_dir(business_id)
    job = _read(d / "job.json") or {"business_id": business_id,
                                    "created_at": datetime.now(timezone.utc).isoformat()}

    def step(name: str, **extra):
        job.update(status=name, updated_at=datetime.now(timezone.utc).isoformat(), **extra)
        _write(d / "job.json", job)
        print(f"  · {name}" + (f": {extra}" if extra and name != "ready" else ""))

    try:
        if reuse_research and (d / "research.json").exists():
            r = Research(**_read(d / "research.json"))
            step("research reused")
        else:
            step("researching")
            r = await research(env, business_id, website_override=website, with_reviews=reviews)
            _write(d / "research.json", r.__dict__)
            step("researched", reviews=len(r.reviews), site_pages=len(r.site_pages),
                 dataforseo_usd=round(r.cost_usd, 4), notes=r.notes)

        step("profiling")
        state = StateManager()
        await state.init_db()
        profile = await build_profile(r, Brain(state, config.brain))
        _write(d / "profile.json", profile.model_dump(by_alias=True))

        job.setdefault("key", f"{_slug(profile.facts.name)}-{secrets.token_hex(6)}")
        lead_action = f"/{job['key']}/lead" if pub.lead_settings()[0] else ""
        html = render(profile, made_by=made_by, lead_action=lead_action)
        (d / "index.html").write_text(html)
        step("rendered", file=str(d / "index.html"))

        if not do_publish:
            return job
        step("publishing", key=job["key"])
        url = await pub.publish(job["key"], html, await _setup_info())
        step("ready", url=url, error="")
        return job
    except Exception as e:
        step("failed", error=f"{type(e).__name__}: {e}")
        raise


def _configure(parser):
    sub = parser.add_subparsers(dest="preview_cmd", required=True)
    sub.add_parser("setup", help="Create or update the Cloudflare Worker that serves previews")
    b = sub.add_parser("build", help="Build and publish a preview for one business")
    b.add_argument("business", help="Google cid (cid:123 or 123) or place id")
    b.add_argument("--website", default="", help="Use this site instead of the listing's")
    b.add_argument("--no-reviews", action="store_true", help="Skip the reviews lookup")
    b.add_argument("--no-publish", action="store_true", help="Build the page locally only")
    b.add_argument("--reuse-research", action="store_true",
                   help="Rebuild from the last research (no DataForSEO spend)")
    b.add_argument("--made-by", default="", help="Who the concept banner says made it")
    sub.add_parser("list", help="Previews built so far")

    def run(args):
        from sellbird.config import load_env
        load_env()   # .env → os.environ, for the Cloudflare keys
        if args.preview_cmd == "setup":
            info = asyncio.run(_setup_info(force=True))
            print(f"Previews are served from {info['base_url']}/<key>")
        elif args.preview_cmd == "build":
            print(f"Building a preview for {args.business}")
            try:
                job = asyncio.run(build(args.business, website=args.website,
                                        reviews=not args.no_reviews,
                                        do_publish=not args.no_publish, made_by=args.made_by,
                                        reuse_research=args.reuse_research))
            except Exception as e:  # noqa: BLE001
                print(f"Failed: {e}")
                return 1
            print(f"\n{job.get('url') or job.get('file')}")
        else:
            for d in sorted(_data_dir().iterdir()):
                job = _read(d / "job.json") if d.is_dir() else {}
                if job:
                    print(f"{job.get('status'):10} {job.get('business_id'):30} {job.get('url', '')}")
        return 0
    return run


STATUS_WORDS = {"ready": "Live", "rendered": "Built, not published", "failed": "Failed"}


def jobs() -> list[dict]:
    """Every preview built so far, newest first, with its business name."""
    out = []
    for d in _data_dir().iterdir():
        job = _read(d / "job.json") if d.is_dir() else {}
        if not job:
            continue
        name = (_read(d / "profile.json").get("facts") or {}).get("name") or job.get("business_id", "")
        out.append({**job, "name": name})
    return sorted(out, key=lambda j: j.get("updated_at") or "", reverse=True)


def page() -> dict:
    """The dashboard view: one row per preview, linked when it's live."""
    return {
        "intro": "Homepage concepts built for prospects. Build one with "
                 "sellbird preview build <cid>.",
        "empty": "No previews yet. Build one with: sellbird preview build <cid>",
        "columns": ["Business", "Status", "Updated", "Problem"],
        "rows": [{
            "cells": [j["name"],
                      STATUS_WORDS.get(j.get("status"), str(j.get("status") or "").capitalize()),
                      str(j.get("updated_at") or "")[:10],
                      j.get("error") or ""],
            "link": j.get("url") if j.get("status") == "ready" else "",
        } for j in jobs()],
    }


def _router():
    from fastapi import APIRouter
    router = APIRouter()

    @router.get("/api/ext/previews/page")
    async def previews_page():
        return page()

    return router


def install(registry):
    registry.add_cli_command("preview", _configure, help="Homepage previews for prospects")
    registry.add_router(_router())
    registry.add_page("previews", title="Previews", place="outbound", api="/api/ext/previews/page")
