"""Framing policy for served pages, asserted against the header helper.

Share pages (/share/*) exist to be embedded by the crew site; every other
page - the admin UI above all - must refuse framing so it cannot be
clickjacked. API JSON is never framed, so it gets no frame-ancestors.
"""

import asyncio

import httpx

from app.main import app, security_headers


def test_admin_ui_cannot_be_framed():
    for path in ("/", "/servers", "/settings", "/servers/1"):
        headers = security_headers(path)
        assert headers["Content-Security-Policy"] == "frame-ancestors 'none'", path
        assert headers["X-Frame-Options"] == "DENY", path


def test_share_pages_allow_the_crew_site():
    for path in ("/share/c/abc", "/share/m/abc", "/share/s/abc"):
        headers = security_headers(path)
        policy = headers["Content-Security-Policy"]
        assert policy.startswith("frame-ancestors 'self'"), path
        assert "https://*.crew-server.de" in policy, path
        assert "https://crew-server.de" in policy.split(), path
        # An allowlist cannot be expressed with X-Frame-Options.
        assert "X-Frame-Options" not in headers, path


def test_api_json_gets_no_frame_policy():
    for path in ("/api/health", "/api/public/stats/abc/meta", "/api/servers"):
        headers = security_headers(path)
        assert "Content-Security-Policy" not in headers, path
        assert "X-Frame-Options" not in headers, path


def test_nosniff_everywhere():
    for path in ("/", "/share/s/abc", "/api/health"):
        assert security_headers(path)["X-Content-Type-Options"] == "nosniff", path


def test_unknown_share_routes_cannot_frame_the_app():
    for path in ("/share/", "/share/x/abc", "/share/s/abc/settings", "/share/c/"):
        assert security_headers(path)["X-Frame-Options"] == "DENY"


def test_policy_applies_to_real_responses_and_cors_preflights():
    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/")
            assert response.headers["X-Frame-Options"] == "DENY"
            assert response.headers["Referrer-Policy"] == "no-referrer"
            response = await client.get("/api/health")
            assert response.json() == {"status": "ok"}
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers["X-Content-Type-Options"] == "nosniff"

            origin = "https://crew-server.de"
            headers = {"Origin": origin, "Access-Control-Request-Method": "GET"}
            public = await client.options("/api/public/stats/abc/meta", headers=headers)
            assert public.headers["Access-Control-Allow-Origin"] == origin
            assert "Access-Control-Allow-Credentials" not in public.headers
            private = await client.options("/api/servers", headers=headers)
            assert "Access-Control-Allow-Origin" not in private.headers

    asyncio.run(check())


def test_invalid_forms_do_not_echo_passwords_or_complete_inputs():
    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/api/auth/login", json={"password": "private-value"})
            assert response.status_code == 422
            assert "private-value" not in response.text
            error = response.json()["detail"][0]
            assert error["loc"] == ["body", "email"]
            assert set(error) == {"type", "loc", "msg"}
            response = await client.post(
                "/api/auth/bootstrap-claim",
                json={"email": "me@example.org", "password": "private", "admin_password": "secret"},
            )
            assert response.status_code == 422
            assert "private" not in response.text
            assert "secret" not in response.text

    asyncio.run(check())
