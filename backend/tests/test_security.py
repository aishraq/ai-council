"""Only the app's own page may use the API; other websites and rebound domains are refused."""

import pytest


@pytest.mark.parametrize("headers", [
    {"sec-fetch-site": "cross-site"},                       # a website you have open
    {"origin": "https://evil.example"},                     # a non-browser client claiming another origin
    {"origin": "null"},                                     # sandboxed iframe or local file
    {"host": "evil.example"},                               # DNS rebinding: evil.example -> 127.0.0.1
    {"host": "evil.example:8787", "origin": "http://evil.example:8787", "sec-fetch-site": "same-origin"},
])
def test_requests_from_elsewhere_are_refused(client, headers):
    for method, url in [("POST", "/api/check"), ("POST", "/api/conversations"), ("GET", "/api/conversations")]:
        r = client.request(method, url, headers=headers, json={} if method == "POST" else None)
        assert r.status_code == 403, (method, url, headers)


@pytest.mark.parametrize("headers", [
    {},                                                     # curl, scripts on this Mac
    {"host": "127.0.0.1:8787", "origin": "http://127.0.0.1:8787", "sec-fetch-site": "same-origin"},
    {"host": "localhost:5173", "origin": "http://localhost:5173", "sec-fetch-site": "same-origin"},  # dev server
    {"host": "[::1]:8787", "origin": "http://[::1]:8787"},
    {"sec-fetch-site": "none"},                             # typed into the address bar
])
def test_the_apps_own_page_and_local_tools_are_allowed(client, headers):
    assert client.get("/api/conversations", headers=headers).status_code == 200
