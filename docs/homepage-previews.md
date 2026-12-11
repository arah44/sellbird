# Homepage previews

An optional extension, in `extensions/homepage-preview/`, that builds a
one-page homepage concept for a local business and publishes it on Cloudflare.
It's for people who sell websites: the first email can link to a concept made
for that business.

## Install

From the repository root, with the venv active:

```sh
pip install -e ./extensions/homepage-preview
```

It needs `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` in `.env` (the
token needs Workers Scripts and Workers KV Storage edit rights), and
`DATAFORSEO_LOGIN` / `DATAFORSEO_PASSWORD` for the Google listing and reviews.

## Use

```sh
sellbird preview setup            # once: the KV namespace and the Worker that serves pages
sellbird preview build cid:123    # Google cid or place id
sellbird preview list
```

`build` options: `--website URL` uses that site instead of the listing's,
`--no-reviews` skips the reviews lookup, `--no-publish` builds the page on
disk only, `--reuse-research` rebuilds from the last research with no
DataForSEO spend, and `--made-by NAME` names you in the concept banner and
lead form.

The dashboard shows every preview under **Outbound → Previews**, with a link
to each live one.

## How a page is built

1. **Research** (`research.py`): the Google listing, its reviews and up to four
   pages of the business's current site.
2. **Profile** (`profile.py`): the facts (name, phone, address, hours, rating)
   are copied from the listing by code. Claude writes only the copy: tagline,
   intro, services, reasons, button label and colours. The prompt is `PROMPT`
   in `profile.py`; edit it there to change how pages read.
3. **Render** (`render.py`): one static HTML page, every value escaped, no
   scripts or tracking, marked as a concept and asking not to be indexed.
4. **Publish** (`publish.py`): written to Workers KV under an opaque key for 60
   days, then checked at its public URL before it's called ready.

Everything a build produced is kept under `data/previews/<business>/`, so a
rebuild keeps the same URL.

## Lead form

Each page can end with a "get this website" form. It's clearly yours (the
concept maker's), never the business's own contact form, so its customers
don't mistake it for a way to reach the business. The Worker emails each
submission to you, with the visitor's address as Reply-To.

1. Onboard a domain you own to Cloudflare Email Sending:
   `npx wrangler email sending enable yourdomain.example`.
2. Add to `.env`:
   ```dotenv
   SELLBIRD_PREVIEW_LEAD_TO=you@yourdomain.example
   SELLBIRD_PREVIEW_LEAD_FROM=previews@yourdomain.example
   ```
3. Run `sellbird preview setup` (or any build) to update the Worker, then
   rebuild the pages that should carry the form.

Without both settings, pages have no form. A hidden field catches simple
bots; there's no other rate limit.
