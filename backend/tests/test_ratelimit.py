from fastapi.testclient import TestClient

from app import ratelimit
from app.main import app


def test_search_rate_limited_per_ip(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(ratelimit, "limits", lambda: {"search": (2, 60), "investigation": (1, 3600), "ai": (1, 3600)})
    c = TestClient(app)
    ok = {"x-forwarded-for": "1.2.3.4"}
    assert c.get("/api/health", headers=ok).status_code == 200
    from starlette.requests import Request

    def req(ip):
        return Request({"type": "http", "method": "GET", "path": "/api/search", "headers": [(b"x-forwarded-for", ip.encode())],
                        "query_string": b"", "client": ("9.9.9.9", 1)})
    assert ratelimit.check(req("1.2.3.4"), False) is None
    assert ratelimit.check(req("1.2.3.4"), False) is None
    blocked = ratelimit.check(req("1.2.3.4"), False)
    assert blocked and "recherches" in blocked[0]
    assert ratelimit.check(req("5.6.7.8"), False) is None  # autre IP non affectée
    ratelimit.reset()


def test_spoofed_client_ip_header_ignored_without_key():
    from starlette.requests import Request
    ratelimit.reset()
    r = Request({"type": "http", "method": "GET", "path": "/api/search", "query_string": b"",
                 "headers": [(b"x-osint-client-ip", b"6.6.6.6"), (b"x-forwarded-for", b"6.6.6.6, 1.1.1.1")],
                 "client": ("9.9.9.9", 1)})
    assert ratelimit.client_ip(r, trusted=False) == "1.1.1.1"
    assert ratelimit.client_ip(r, trusted=True) == "6.6.6.6"
