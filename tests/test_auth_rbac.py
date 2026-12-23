"""Login and role-based access control on every endpoint."""
from fastapi.routing import APIRoute

from app import audit, auth, db
from app.main import PUBLIC_API_ROUTES, app
from conftest import PASSWORDS, login


def _protected_routes():
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith(("/api", "/mock")) and route.path not in PUBLIC_API_ROUTES:
            yield route


def _role_dependencies(route: APIRoute):
    return [d.call for d in route.dependant.dependencies if hasattr(d.call, "allowed_roles")]


def test_every_api_route_declares_a_role_check():
    routes = list(_protected_routes())
    assert len(routes) >= 7
    missing = [r.path for r in routes if not _role_dependencies(r)]
    assert missing == [], f"routes without require_role: {missing}"


def test_every_protected_route_rejects_anonymous_requests(client):
    for route in _protected_routes():
        for method in route.methods:
            res = client.request(method, route.path)
            assert res.status_code == 401, f"{method} {route.path} answered {res.status_code} without login"


def test_every_protected_route_enforces_its_roles(client):
    """For each route, each role that is NOT allowed gets 403; each allowed role gets past the role
    check (it may then get 404/422 because the walker sends no path data or body)."""
    for route in _protected_routes():
        allowed = set(_role_dependencies(route)[0].allowed_roles)
        for role in auth.ROLES:
            client.cookies.clear()
            login(client, role)
            for method in route.methods:
                if route.path == "/api/auth/logout":
                    continue                        # would end the session mid-test; covered below
                status = client.request(method, route.path).status_code
                if role in allowed:
                    assert status not in (401, 403), f"{role} should reach {method} {route.path}, got {status}"
                else:
                    assert status == 403, f"{role} should be refused {method} {route.path}, got {status}"


def test_wrong_role_is_audited(client):
    login(client, "officer")
    assert client.get("/api/audit/export.csv").status_code == 403
    denied = [e for e in audit.entries() if e["action"] == "access_denied"]
    assert denied and denied[0]["actor"] == "MOCK-VO-001"


def test_login_success_and_me(client):
    login(client, "reviewer")
    me = client.get("/api/me").json()
    assert me == {"id": "MOCK-REV-001", "username": "reviewer", "display_name": "Test Reviewer",
                  "role": "reviewer", "simulation": False}


def test_officer_is_labelled_simulation(client):
    login(client, "officer")
    me = client.get("/api/me").json()
    assert me["simulation"] is True and "SIMULATION" in me["display_name"]


def test_wrong_password_is_refused_and_audited(client):
    res = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert res.status_code == 401
    assert "visa_session" not in res.cookies
    assert any(e["action"] == "login_failed" for e in audit.entries())


def test_logout_ends_the_session(client):
    login(client, "admin")
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/me").status_code == 401


def test_passwords_and_session_tokens_are_stored_hashed(client):
    login(client, "admin")
    for row in db.q("SELECT password_hash FROM users"):
        assert row["password_hash"].startswith("pbkdf2_sha256$")
        assert all(pw not in row["password_hash"] for pw in PASSWORDS.values())
    token = client.cookies.get("visa_session")
    assert token and db.q1("SELECT 1 FROM sessions WHERE token_hash=?", (token,)) is None


def test_public_routes_need_no_login(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/login").status_code == 200
