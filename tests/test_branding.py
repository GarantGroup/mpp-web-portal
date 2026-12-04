"""
Tests for GARANT Service corporate branding (index.html + garant-service-logo.png).
"""

import re

from backend.app.core.config import settings

LOGO_PATH = "/garant-service-logo.png"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def test_logo_is_served_as_png(client):
    resp = client.get(LOGO_PATH)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.content.startswith(PNG_SIGNATURE)


def test_logo_is_public_when_auth_enabled(client, monkeypatch):
    """The login gate renders the logo before sign-in, so it must not require auth."""
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    assert client.get(LOGO_PATH).status_code == 200
    assert client.get("/").status_code == 200


def test_index_uses_garant_branding(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    assert "<title>GARANT Service" in html
    assert f'<link rel="icon" type="image/png" href="{LOGO_PATH}">' in html
    # Logo appears on both the login gate and the application header
    assert len(re.findall(rf'<img[^>]+src="{re.escape(LOGO_PATH)}"[^>]+alt="GARANT Service"', html)) >= 2
    assert "--primary: #001C36" in html
    assert "--brand-red: #C02F2E" in html


def test_index_local_asset_links_resolve(client):
    """Every root-relative src/href in index.html must point at a file the app actually serves."""
    html = client.get("/").text
    local_refs = set(re.findall(r'(?:src|href)="(/[^"/][^"]*)"', html))
    local_refs = {ref for ref in local_refs if not ref.startswith("/api/")}
    assert LOGO_PATH in local_refs

    broken = {ref: client.get(ref).status_code for ref in local_refs}
    broken = {ref: code for ref, code in broken.items() if code != 200}
    assert not broken, f"index.html references assets that are not served: {broken}"
