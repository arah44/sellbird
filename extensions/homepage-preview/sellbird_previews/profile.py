"""Turn research into a business profile: the only thing the page is built from.

Facts (name, phone, address, hours, rating) are copied from the Google listing
by code. The model writes only the copy (tagline, intro, services, reasons to
choose them, colours), and that copy is validated against a fixed schema.
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel, Field, field_validator

from .research import Research

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class Service(BaseModel):
    title: str = Field(max_length=60)
    blurb: str = Field(max_length=200)


class Copy(BaseModel):
    """What the model writes."""
    tagline: str = Field(max_length=90)
    intro: str = Field(max_length=400)
    services: list[Service] = Field(min_length=2, max_length=6)
    reasons: list[str] = Field(min_length=2, max_length=4)       # why customers pick them
    cta: str = Field(max_length=40)
    primary_color: str
    accent_color: str
    tone: str = Field(max_length=60)

    @field_validator("primary_color", "accent_color")
    @classmethod
    def _hex(cls, v: str) -> str:
        v = (v or "").strip()
        if not _HEX.match(v):
            raise ValueError("must be a #rrggbb colour")
        return v

    @field_validator("reasons")
    @classmethod
    def _short(cls, v: list[str]) -> list[str]:
        return [s.strip()[:140] for s in v if s.strip()]


class Facts(BaseModel):
    """What code copies from the Google listing."""
    name: str
    category: str = ""
    phone: str = ""
    address: str = ""
    city: str = ""
    website: str = ""
    rating: float | None = None
    review_count: int = 0
    hours: list[tuple[str, str]] = []     # [("Monday", "8:00–17:00"), ...]
    logo: str = ""
    main_image: str = ""


class Profile(BaseModel):
    business_id: str
    facts: Facts
    copy_: Copy = Field(alias="copy")

    model_config = {"populate_by_name": True}


def _hhmm(t: dict) -> str:
    return f"{int(t.get('hour', 0))}:{int(t.get('minute', 0)):02d}"


def facts_from_listing(listing: dict) -> Facts:
    rating = listing.get("rating") or {}
    hours: list[tuple[str, str]] = []
    table = ((listing.get("work_time") or {}).get("work_hours") or {}).get("timetable") or {}
    for day in DAYS:
        slots = table.get(day)
        if slots is None:
            continue
        span = ", ".join(f"{_hhmm(s.get('open') or {})}–{_hhmm(s.get('close') or {})}"
                         for s in slots if s) or "Closed"
        hours.append((day.capitalize(), span))
    https = lambda u: u if isinstance(u, str) and u.startswith("https://") else ""  # noqa: E731
    return Facts(
        name=(listing.get("title") or "").strip(),
        category=(listing.get("category") or "").strip(),
        phone=(listing.get("phone") or "").strip(),
        address=(listing.get("address") or "").strip(),
        city=((listing.get("address_info") or {}).get("city") or "").strip(),
        website=(listing.get("url") or "").strip(),
        rating=rating.get("value"),
        review_count=int(rating.get("votes_count") or 0),
        hours=hours,
        logo=https(listing.get("logo")),
        main_image=https(listing.get("main_image")),
    )


PROMPT = """You are writing the copy for a one-page website concept for a local business.
The owner will see it as a free mockup of what their homepage could look like.

{rule}

Business facts (verified, from its Google listing):
{facts}

Google listing extras (descriptions, categories, attributes, review topics):
{listing}

Customer reviews:
{reviews}

Pages from the business's current website (may be missing):
{site}

Write JSON with exactly these keys:
- "tagline": one line, under 90 characters, specific to this business and city.
- "intro": 2-3 plain sentences on what they do and for whom. Under 400 characters.
- "services": 3-6 objects {{"title", "blurb"}}: services they actually offer, taken from
  the site, listing or reviews. Blurb under 200 characters. Never invent a service.
- "reasons": 2-4 short reasons customers choose them, drawn from what reviews praise.
  Paraphrase; never quote a review, name a reviewer, or state a number of years,
  awards, licences, guarantees or prices unless the facts above say so.
- "cta": a short call-to-action button label (e.g. "Book a repair").
- "primary_color", "accent_color": #rrggbb colours that suit the business
  (use its current brand colours if the site makes them clear).
- "tone": a few words describing the voice you used.

Write in plain, confident English. No hype words ("cutting-edge", "unparalleled",
"seamless"), no exclamation marks."""


def build_prompt(r: Research, facts: Facts) -> str:
    from sellbird.untrusted import UNTRUSTED_RULE, fence
    extras = {k: r.listing.get(k) for k in (
        "description", "category", "additional_categories", "attributes",
        "place_topics", "snippet", "services") if r.listing.get(k)}
    reviews = "\n".join(f"- ({rv.get('rating')}/5) {rv['text']}" for rv in r.reviews[:30])
    site = "\n\n".join(f"[{p['url']}] {p['title']}\n{p['text']}" for p in r.site_pages)
    return PROMPT.format(
        rule=UNTRUSTED_RULE,
        facts=json.dumps(facts.model_dump(exclude={"logo", "main_image", "hours"}), indent=1),
        listing=fence(json.dumps(extras, default=str)[:6000], "google listing"),
        reviews=fence(reviews or "(none)", "google reviews"),
        site=fence(site or "(no website)", "business website"),
    )


async def build_profile(r: Research, brain) -> Profile:
    facts = facts_from_listing(r.listing)
    if not facts.name:
        raise ValueError("the listing has no business name")
    prompt = build_prompt(r, facts)
    last_error = ""
    for _ in range(2):
        raw = await brain.think_json(
            prompt + (f"\n\nYour last answer was rejected: {last_error}. Fix it." if last_error else ""),
            agent="previews", task="profile")
        if raw is None:
            last_error = "it wasn't valid JSON"
            continue
        try:
            return Profile(business_id=r.business_id, facts=facts, copy=Copy.model_validate(raw))
        except Exception as e:  # noqa: BLE001 - pydantic error text goes back to the model
            last_error = str(e)[:500]
    raise ValueError(f"the model didn't produce a valid profile: {last_error}")
