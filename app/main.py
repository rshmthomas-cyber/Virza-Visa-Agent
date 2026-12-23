"""FastAPI application: login, the M1 API endpoints, the mock LinkedIn endpoint and the UI shell.

Access rules:
  - Public (no login): the login page, static files, POST /api/auth/login, GET /api/health.
  - Everything else under /api and /mock declares Depends(require_role(...)); the server checks
    the role on every request. tests/test_auth_rbac.py fails if a route forgets it.
Start with: python -m uvicorn app.main:app   (run.ps1 / run.sh do this for you)
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import audit, auth, config, db, providers

log = logging.getLogger("visa_agent")

PUBLIC_API_ROUTES = {"/api/auth/login", "/api/health"}
ANY_ROLE = ("reviewer", "officer", "admin")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.conn()                                     # create tables if needed
    log.info("Providers: %s", providers.describe())
    yield


app = FastAPI(title="BVS Visa Processing Agent (SANDBOX)", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


# ---------------------------------------------------------------- Pages (no data in them)
@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/app")


@app.get("/login", include_in_schema=False)
def login_page() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "login.html")


@app.get("/app", include_in_schema=False)
def app_page() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "index.html")


# ---------------------------------------------------------------- Auth
class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def api_login(body: LoginBody, response: Response) -> dict[str, Any]:
    result = auth.login(body.username, body.password)
    if result is None:
        raise HTTPException(status_code=401, detail="Wrong username or password")
    token, user = result
    response.set_cookie(auth.COOKIE_NAME, token, httponly=True, samesite="strict",
                        max_age=config.SESSION_HOURS * 3600)
    return {"user": user}


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response,
               user: dict = Depends(auth.require_role(*ANY_ROLE))) -> dict[str, str]:
    auth.logout(request.cookies.get(auth.COOKIE_NAME, ""))
    audit.record(actor=user["id"], action="logout")
    response.delete_cookie(auth.COOKIE_NAME)
    return {"status": "logged out"}


@app.get("/api/me")
def api_me(user: dict = Depends(auth.require_role(*ANY_ROLE))) -> dict[str, Any]:
    return user


# ---------------------------------------------------------------- Health (public, no secrets)
@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {"status": "ok", "sandbox": True, "providers": providers.describe()}


@app.get("/api/config/providers")
def api_providers(user: dict = Depends(auth.require_role("admin"))) -> dict[str, str]:
    return providers.describe()


# ---------------------------------------------------------------- Audit log (F11)
@app.get("/api/audit")
def api_audit(case_id: str | None = None, limit: int = 200,
              user: dict = Depends(auth.require_role("reviewer", "admin"))) -> list[dict[str, Any]]:
    return audit.entries(case_id=case_id, limit=min(limit, 1000))


@app.get("/api/audit/verify")
def api_audit_verify(user: dict = Depends(auth.require_role("reviewer", "admin"))) -> dict[str, Any]:
    result = audit.verify_chain()
    audit.record(actor=user["id"], action="audit_verified", detail={"valid": result["valid"]})
    return result


@app.get("/api/audit/export.csv")
def api_audit_export(user: dict = Depends(auth.require_role("admin"))) -> PlainTextResponse:
    audit.record(actor=user["id"], action="audit_exported")
    return PlainTextResponse(audit.export_csv(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=audit_log.csv"})


# ---------------------------------------------------------------- Mail catcher inbox
@app.get("/api/mail")
def api_mail(employer_id: str | None = None,
             user: dict = Depends(auth.require_role("reviewer", "admin"))) -> list[dict[str, Any]]:
    return providers.mail().messages(employer_id=employer_id)


# ---------------------------------------------------------------- Mock LinkedIn API (sandbox lead source)
@app.get("/mock/linkedin/profiles")
def mock_linkedin_profiles(user: dict = Depends(auth.require_role("reviewer", "admin"))) -> dict[str, Any]:
    profiles = providers.lead_source().fetch_profiles()
    return {"source": "MOCK LinkedIn (synthetic)", "count": len(profiles), "profiles": profiles}
