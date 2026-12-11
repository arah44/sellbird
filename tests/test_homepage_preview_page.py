"""The homepage-preview extension's dashboard page (extensions/homepage-preview)."""

import json

import pytest

plugin = pytest.importorskip("sellbird_previews.plugin")


def _job(root, folder, job, name=""):
    d = root / folder
    d.mkdir()
    (d / "job.json").write_text(json.dumps(job))
    if name:
        (d / "profile.json").write_text(json.dumps({"facts": {"name": name}}))


def test_the_page_lists_previews_newest_first_and_links_only_live_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin, "_data_dir", lambda: tmp_path)
    (tmp_path / "cloudflare.json").write_text("{}")
    _job(tmp_path, "cid_1", {"business_id": "cid:1", "status": "ready",
                             "url": "https://previews.example.com/acme-1",
                             "updated_at": "2026-01-02T10:00:00+00:00"}, name="Acme Repairs")
    _job(tmp_path, "cid_2", {"business_id": "cid:2", "status": "failed", "error": "no listing",
                             "url": "https://previews.example.com/old",
                             "updated_at": "2026-01-03T10:00:00+00:00"})

    page = plugin.page()

    assert [r["cells"] for r in page["rows"]] == [
        ["cid:2", "Failed", "2026-01-03", "no listing"],
        ["Acme Repairs", "Live", "2026-01-02", ""],
    ]
    assert [r["link"] for r in page["rows"]] == ["", "https://previews.example.com/acme-1"]


def test_the_extension_adds_its_page_and_route():
    from sellbird.extensions import Registry
    registry = Registry()
    plugin.install(registry)
    assert registry.pages["previews"]["api"] == "/api/ext/previews/page"
    paths = [r.path for router in registry.routers for r in router.routes]
    assert "/api/ext/previews/page" in paths


# ── the lead form ──

render = pytest.importorskip("sellbird_previews.render")
profile_mod = pytest.importorskip("sellbird_previews.profile")
publish = pytest.importorskip("sellbird_previews.publish")


def _profile():
    return profile_mod.Profile(
        business_id="cid:1",
        facts=profile_mod.Facts(name="Acme <Repairs>", phone="+1 555 010 0000"),
        copy=profile_mod.Copy(
            tagline="Repairs done right", intro="We fix things.",
            services=[{"title": "Fixing", "blurb": "We fix."}, {"title": "Tuning", "blurb": "We tune."}],
            reasons=["Quick", "Careful"], cta="Call us",
            primary_color="#223344", accent_color="#ffcc00", tone="plain"))


def test_a_page_has_no_form_unless_leads_are_set_up():
    assert "<form" not in render.render(_profile())


def test_the_lead_form_posts_to_the_page_and_says_who_made_the_concept():
    html = render.render(_profile(), made_by="Example Studio", lead_action="/acme-repairs-0a1b2c3d4e5f/lead")
    assert '<form method="post" action="/acme-repairs-0a1b2c3d4e5f/lead">' in html
    assert "made by Example Studio, not by Acme &lt;Repairs&gt;" in html
    assert 'name="company_site"' in html          # the hidden field bots fill in


def test_lead_settings_are_both_or_neither(monkeypatch):
    monkeypatch.delenv("SELLBIRD_PREVIEW_LEAD_TO", raising=False)
    monkeypatch.delenv("SELLBIRD_PREVIEW_LEAD_FROM", raising=False)
    assert publish.lead_settings() == ("", "")
    monkeypatch.setenv("SELLBIRD_PREVIEW_LEAD_TO", "leads@example.com")
    with pytest.raises(publish.PublishError, match="both"):
        publish.lead_settings()
    monkeypatch.setenv("SELLBIRD_PREVIEW_LEAD_FROM", "not an address")
    with pytest.raises(publish.PublishError, match="isn't an email"):
        publish.lead_settings()
    monkeypatch.setenv("SELLBIRD_PREVIEW_LEAD_FROM", "previews@example.com")
    assert publish.lead_settings() == ("leads@example.com", "previews@example.com")
