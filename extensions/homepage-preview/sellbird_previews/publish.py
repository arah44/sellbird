"""Publish preview pages on Cloudflare: one Worker serves every page from KV.

`setup()` creates (once) a KV namespace and a Worker named `sellbird-previews`
on the account's workers.dev subdomain. `publish()` writes one page under an
opaque key with an expiry, then checks the public URL serves exactly it.

With SELLBIRD_PREVIEW_LEAD_TO and SELLBIRD_PREVIEW_LEAD_FROM set, each page
carries a "get this website" form. The Worker emails each submission to
LEAD_TO through Cloudflare Email Service, sent from LEAD_FROM (an address on a
domain onboarded to Email Sending), with the visitor as Reply-To.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re

import httpx

API = "https://api.cloudflare.com/client/v4"
WORKER = "sellbird-previews"
KV_TITLE = "sellbird-previews"
TTL_SECONDS = 60 * 24 * 3600          # pages expire on their own after 60 days
VERIFY_SECONDS = 90

WORKER_JS = r"""
const KEY = /^\/([a-z0-9-]{12,80})\/?$/;
const LEAD = /^\/([a-z0-9-]{12,80})\/lead$/;
const EMAIL_RE = /^[^\s@<>"]{1,64}@[^\s@<>"]{1,190}\.[a-z]{2,}$/i;
function headers(env) {
  const form = env.LEAD_TO ? "'self'" : "'none'";
  return {
    "content-type": "text/html; charset=utf-8",
    "x-robots-tag": "noindex, nofollow",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "content-security-policy":
      `default-src 'none'; img-src https: data:; style-src 'unsafe-inline'; base-uri 'none'; form-action ${form}; frame-ancestors 'none'`,
    "cache-control": "public, max-age=300",
  };
}
function note(env, title, body, status) {
  const esc = (s) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  return new Response(
    `<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">` +
    `<title>${esc(title)}</title><body style="font:17px/1.6 system-ui,sans-serif;max-width:560px;margin:15vh auto;padding:0 24px">` +
    `<h1 style="font-size:26px">${esc(title)}</h1><p>${esc(body)}</p>`,
    { status, headers: { ...headers(env), "cache-control": "no-store" } });
}
async function lead(request, env, key) {
  if (!env.LEAD_TO || !env.LEAD_FROM || !env.EMAIL) return new Response("Not found", { status: 404 });
  const page = await env.PAGES.get(key);
  if (page === null) return note(env, "This preview has expired", "Nothing was sent.", 404);
  if (Number(request.headers.get("content-length") || 0) > 8000)
    return note(env, "That was too long", "Please shorten your message and try again.", 413);
  const f = await request.formData();
  const get = (k, n) => String(f.get(k) || "").trim().slice(0, n);
  if (get("company_site", 200)) return note(env, "Thanks", "We'll be in touch soon.", 200);  // a bot filled the hidden field
  const name = get("name", 120), email = get("email", 254), phone = get("phone", 40), msg = get("message", 2000);
  if (!name || !EMAIL_RE.test(email))
    return note(env, "Please add your name and email", "Go back and fill in both, then send again.", 400);
  const title = (page.match(/<title>([^<]{0,200})<\/title>/) || [, key])[1];
  const url = new URL(request.url);
  const text = [`A visitor asked about a homepage preview.`, ``,
    `Preview: ${title}`, `Link: ${url.origin}/${key}`, ``,
    `Name: ${name}`, `Email: ${email}`, `Phone: ${phone || "-"}`, ``, msg || "(no message)"].join("\n");
  try {
    await env.EMAIL.send({ to: env.LEAD_TO, from: { email: env.LEAD_FROM, name: "Homepage previews" },
                           replyTo: email, subject: `New lead: ${title}`.slice(0, 200), text });
  } catch (e) {
    return note(env, "That didn't send", "Something went wrong on our side. Please try again later.", 502);
  }
  return note(env, "Thanks, we got it", "We'll be in touch soon.", 200);
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/robots.txt")
      return new Response("User-agent: *\nDisallow: /\n", { headers: { "content-type": "text/plain" } });
    const l = url.pathname.match(LEAD);
    if (l && request.method === "POST") return lead(request, env, l[1]);
    const m = url.pathname.match(KEY);
    if (!m || request.method !== "GET") return new Response("Not found", { status: 404 });
    const html = await env.PAGES.get(m[1]);
    if (html === null) return new Response("This preview has expired.", { status: 404 });
    return new Response(html, { headers: headers(env) });
  },
};
"""


class PublishError(RuntimeError):
    pass


def lead_settings() -> tuple[str, str]:
    """Where lead-form submissions go, and the address they're sent from.
    Both or neither: ("", "") means pages have no form."""
    to = os.environ.get("SELLBIRD_PREVIEW_LEAD_TO", "").strip()
    sender = os.environ.get("SELLBIRD_PREVIEW_LEAD_FROM", "").strip()
    if bool(to) != bool(sender):
        raise PublishError("Set both SELLBIRD_PREVIEW_LEAD_TO and SELLBIRD_PREVIEW_LEAD_FROM, or neither")
    for value in filter(None, (to, sender)):
        if not re.fullmatch(r"[^\s@<>\"]+@[^\s@<>\"]+\.[A-Za-z]{2,}", value):
            raise PublishError(f"{value!r} isn't an email address")
    return to, sender


def _creds() -> tuple[str, dict]:
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not (account and token):
        raise PublishError("CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN aren't set in .env")
    return account, {"Authorization": f"Bearer {token}"}


def _ok(r: httpx.Response, what: str) -> dict:
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or not body.get("success", False):
        errors = "; ".join(str(e.get("message")) for e in body.get("errors") or []) or r.text[:200]
        raise PublishError(f"{what} failed ({r.status_code}): {errors}")
    return body


async def _namespace_id(c: httpx.AsyncClient, account: str, h: dict) -> str:
    body = _ok(await c.get(f"{API}/accounts/{account}/storage/kv/namespaces",
                           headers=h, params={"per_page": 100}), "listing KV namespaces")
    for ns in body.get("result") or []:
        if ns.get("title") == KV_TITLE:
            return ns["id"]
    body = _ok(await c.post(f"{API}/accounts/{account}/storage/kv/namespaces",
                            headers=h, json={"title": KV_TITLE}), "creating the KV namespace")
    return body["result"]["id"]


async def _subdomain(c: httpx.AsyncClient, account: str, h: dict) -> str:
    body = _ok(await c.get(f"{API}/accounts/{account}/workers/subdomain", headers=h),
               "reading the workers.dev subdomain")
    return body["result"]["subdomain"]


async def setup() -> dict:
    """Create or update the KV namespace and the Worker. Safe to run again."""
    account, h = _creds()
    async with httpx.AsyncClient(timeout=60) as c:
        ns = await _namespace_id(c, account, h)
        bindings = [{"type": "kv_namespace", "name": "PAGES", "namespace_id": ns}]
        lead_to, lead_from = lead_settings()
        if lead_to:
            bindings += [{"type": "send_email", "name": "EMAIL"},
                         {"type": "plain_text", "name": "LEAD_TO", "text": lead_to},
                         {"type": "plain_text", "name": "LEAD_FROM", "text": lead_from}]
        metadata = {
            "main_module": "worker.js",
            "compatibility_date": "2026-12-01",
            "bindings": bindings,
        }
        files = {
            "metadata": (None, json.dumps(metadata), "application/json"),
            "worker.js": ("worker.js", WORKER_JS, "application/javascript+module"),
        }
        _ok(await c.put(f"{API}/accounts/{account}/workers/scripts/{WORKER}",
                        headers=h, files=files), "uploading the Worker")
        _ok(await c.post(f"{API}/accounts/{account}/workers/scripts/{WORKER}/subdomain",
                         headers=h, json={"enabled": True, "previews_enabled": False}),
            "turning on the workers.dev route")
        sub = await _subdomain(c, account, h)
    return {"namespace_id": ns, "base_url": f"https://{WORKER}.{sub}.workers.dev", "lead_to": lead_to}


async def publish(key: str, html: str, setup_info: dict) -> str:
    """Write the page under ``key`` and return its URL once the public copy
    matches what was written."""
    account, h = _creds()
    ns, base = setup_info["namespace_id"], setup_info["base_url"]
    async with httpx.AsyncClient(timeout=60) as c:
        _ok(await c.put(f"{API}/accounts/{account}/storage/kv/namespaces/{ns}/values/{key}",
                        headers={**h, "Content-Type": "text/html"},
                        params={"expiration_ttl": TTL_SECONDS}, content=html.encode()),
            "uploading the page")
    url = f"{base}/{key}"
    await verify(url, html)
    return url


async def verify(url: str, html: str) -> None:
    want = hashlib.sha256(html.encode()).hexdigest()
    waited, last = 0, ""
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as c:
        while waited <= VERIFY_SECONDS:
            try:
                r = await c.get(url, headers={"Cache-Control": "no-cache"})
                if r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == want:
                    return
                last = f"HTTP {r.status_code}"
                if r.status_code == 200:
                    last = "the served page doesn't match what was uploaded"
            except httpx.HTTPError as e:
                last = type(e).__name__
            await asyncio.sleep(5)
            waited += 5
    raise PublishError(f"the preview isn't being served correctly at {url}: {last}")
