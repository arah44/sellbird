"""Render a profile into one static, self-contained HTML page.

Every value is escaped. The page has no scripts or tracking, asks not to be
indexed, and says plainly that it's a concept, not the official site. With a
``lead_action`` it ends with one form, "get this website", that is plainly the
concept maker's, never the business's own contact form: its customers must
not mistake it for a way to reach the business.
"""

from __future__ import annotations

from html import escape

from .profile import Profile


def _text_on(hex_color: str) -> str:
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#111111" if lum > 0.6 else "#ffffff"


def _tel(phone: str) -> str:
    return "".join(ch for ch in phone if ch.isdigit() or ch == "+")


def _show_phone(phone: str) -> str:
    digits = _tel(phone).lstrip("+")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return phone


def _lead_form(action: str, name: str, maker: str, e) -> str:
    return f"""<section class="lead"><div class="wrap">
<h2>Like this? Get it as {e(name)}'s real website</h2>
<p>This concept was made by {e(maker)}, not by {e(name)}. Leave your details and {e(maker)} will be in touch about building it.</p>
<form method="post" action="{e(action)}">
<label>Your name<input name="name" required maxlength="120" autocomplete="name"></label>
<label>Email<input name="email" type="email" required maxlength="254" autocomplete="email"></label>
<label>Phone (optional)<input name="phone" maxlength="40" autocomplete="tel"></label>
<label>Anything we should know? (optional)<textarea name="message" maxlength="2000" rows="4"></textarea></label>
<label class="hp" aria-hidden="true">Leave this empty<input name="company_site" tabindex="-1" autocomplete="off"></label>
<button class="btn" type="submit">Send</button>
</form>
</div></section>"""


def render(profile: Profile, made_by: str = "", lead_action: str = "") -> str:
    f, c = profile.facts, profile.copy_
    e = lambda s: escape(str(s or ""), quote=True)  # noqa: E731
    on_primary = _text_on(c.primary_color)
    on_accent = _text_on(c.accent_color)
    hero_bg = (f"linear-gradient(rgba(0,0,0,.55),rgba(0,0,0,.55)),url('{e(f.main_image)}') center/cover"
               if f.main_image else c.primary_color)
    hero_fg = "#ffffff" if f.main_image else on_primary
    call = (f'<a class="btn" href="tel:{e(_tel(f.phone))}">{e(c.cta)}</a>' if f.phone
            else f'<span class="btn">{e(c.cta)}</span>')
    services = "\n".join(
        f'<div class="card"><h3>{e(s.title)}</h3><p>{e(s.blurb)}</p></div>' for s in c.services)
    reasons = "\n".join(f"<li>{e(r)}</li>" for r in c.reasons)
    rating = ""
    if f.rating and f.review_count:
        rating = (f'<p class="rating">★ {e(f"{f.rating:.1f}")} on Google '
                  f'· {e(f.review_count)} reviews</p>')
    hours = "".join(f"<tr><td>{e(d)}</td><td>{e(h)}</td></tr>" for d, h in f.hours)
    hours_block = f'<div><h3>Hours</h3><table>{hours}</table></div>' if hours else ""
    logo = f'<img class="logo" src="{e(f.logo)}" alt="">' if f.logo else ""
    by = f", made by {e(made_by)}" if made_by else ""
    lead = _lead_form(lead_action, f.name, made_by or "us", e) if lead_action else ""
    contact = "".join(filter(None, [
        f'<p><a href="tel:{e(_tel(f.phone))}">{e(_show_phone(f.phone))}</a></p>' if f.phone else "",
        f"<p>{e(f.address)}</p>" if f.address else "",
    ]))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="referrer" content="no-referrer">
<title>{e(f.name)} · homepage concept</title>
<style>
:root {{ --p: {c.primary_color}; --a: {c.accent_color}; --on-p: {on_primary}; --on-a: {on_accent}; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 17px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1d1d1f; background: #fafafa; }}
a {{ color: inherit; }}
.concept {{ background: #1d1d1f; color: #f5f5f7; font-size: 13px; text-align: center; padding: 8px 16px; }}
header {{ display: flex; align-items: center; gap: 12px; padding: 16px 24px; background: #fff; border-bottom: 1px solid #eee; }}
header .name {{ font-weight: 700; font-size: 18px; }}
header .cat {{ color: #666; font-size: 14px; }}
.logo {{ width: 40px; height: 40px; border-radius: 8px; object-fit: cover; }}
.hero {{ background: {hero_bg}; color: {hero_fg}; padding: 96px 24px 88px; }}
.wrap {{ max-width: 1040px; margin: 0 auto; }}
.hero h1 {{ font-size: clamp(30px, 5vw, 52px); line-height: 1.1; margin: 0 0 16px; max-width: 760px; }}
.hero p {{ font-size: 19px; max-width: 640px; margin: 0 0 28px; opacity: .95; }}
.btn {{ display: inline-block; background: var(--a); color: var(--on-a); padding: 14px 26px; border-radius: 10px; font-weight: 600; text-decoration: none; }}
.rating {{ margin-top: 20px !important; font-size: 15px !important; }}
section {{ padding: 64px 24px; }}
h2 {{ font-size: 30px; margin: 0 0 28px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 18px; }}
.card {{ background: #fff; border: 1px solid #eee; border-top: 4px solid var(--p); border-radius: 12px; padding: 22px; }}
.card h3 {{ margin: 0 0 8px; font-size: 19px; }}
.card p {{ margin: 0; color: #444; }}
.why {{ background: var(--p); color: var(--on-p); }}
.why ul {{ list-style: none; padding: 0; margin: 0; display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }}
.why li {{ font-size: 18px; padding-left: 28px; position: relative; }}
.why li::before {{ content: "✓"; position: absolute; left: 0; font-weight: 700; }}
.contact .grid {{ align-items: start; }}
table {{ border-collapse: collapse; }}
td {{ padding: 4px 18px 4px 0; vertical-align: top; }}
.lead form {{ display: grid; gap: 14px; max-width: 520px; }}
.lead label {{ display: grid; gap: 6px; font-size: 15px; font-weight: 600; }}
.lead input, .lead textarea {{ font: inherit; font-weight: 400; padding: 10px 12px; border: 1px solid #ccc; border-radius: 8px; background: #fff; }}
.lead .btn {{ border: 0; cursor: pointer; justify-self: start; font: inherit; font-weight: 600; }}
.lead .hp {{ position: absolute; left: -10000px; width: 1px; height: 1px; overflow: hidden; }}
footer {{ padding: 28px 24px; color: #777; font-size: 13px; text-align: center; border-top: 1px solid #eee; }}
@media (max-width: 600px) {{ .hero {{ padding: 64px 20px; }} section {{ padding: 48px 20px; }} }}
</style>
</head>
<body>
<div class="concept">Homepage concept for {e(f.name)}{by}. This is a mockup, not the official website.</div>
<header>{logo}<div><div class="name">{e(f.name)}</div><div class="cat">{e(f.category)}{(" · " + e(f.city)) if f.city else ""}</div></div></header>
<div class="hero"><div class="wrap">
<h1>{e(c.tagline)}</h1>
<p>{e(c.intro)}</p>
{call}
{rating}
</div></div>
<section><div class="wrap">
<h2>What we do</h2>
<div class="grid">
{services}
</div>
</div></section>
<section class="why"><div class="wrap">
<h2>Why customers choose us</h2>
<ul>
{reasons}
</ul>
</div></section>
<section class="contact"><div class="wrap">
<h2>Get in touch</h2>
<div class="grid">
<div>{contact}{call}</div>
{hours_block}
</div>
</div></section>
{lead}
<footer>A homepage concept for {e(f.name)}. Business details from its public Google listing.</footer>
</body>
</html>
"""
