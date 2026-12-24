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
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (audit, auth, cases, config, conversation, db, demo_reset, facts, leads, outreach, provenance,
               providers, review, simulator, workflow)

log = logging.getLogger("visa_agent")

PUBLIC_API_ROUTES = {"/api/auth/login", "/api/health"}
ANY_ROLE = ("reviewer", "officer", "admin")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.conn()                                     # create tables if needed
    log.info("Providers: %s", providers.describe())
    yield


app = FastAPI(title="Virza - Governed Visa Processing Agent (SANDBOX)", lifespan=lifespan)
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
    """Every message, with who wrote it and how it was handled (app/provenance.py)."""
    return provenance.annotate(providers.mail().messages(employer_id=employer_id))


# ---------------------------------------------------------------- F1 lead intake
STAFF = ("reviewer", "admin")


@app.post("/api/leads/import")
def api_import_leads(user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    return leads.import_leads(actor=user["id"])


@app.get("/api/leads")
def api_leads(user: dict = Depends(auth.require_role(*STAFF))) -> list[dict[str, Any]]:
    return leads.ranked_leads()


# ---------------------------------------------------------------- F2 outreach
class OutreachBody(BaseModel):
    min_score: int = outreach.OUTREACH_MIN_SCORE


class FollowUpBody(BaseModel):
    days_ahead: int = 0          # demo clock: run follow-ups as if this many days had passed


class InboundBody(BaseModel):
    body: str
    subject: str = "Re: work-visa support"


@app.post("/api/outreach/run")
def api_run_outreach(body: OutreachBody | None = None,
                     user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    return outreach.run_outreach(min_score=(body or OutreachBody()).min_score, actor=user["id"])


@app.post("/api/outreach/follow-ups")
def api_follow_ups(body: FollowUpBody | None = None,
                   user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    days = max(0, min((body or FollowUpBody()).days_ahead, 60))
    now = datetime.now(timezone.utc) + timedelta(days=days)
    return outreach.run_follow_ups(now=now, actor=user["id"])


class StartOutreachBody(BaseModel):
    override: bool = False       # required (and audited) for a low-priority lead


@app.post("/api/leads/{lead_id}/outreach")
def api_start_outreach(lead_id: str, body: StartOutreachBody | None = None,
                       user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    if leads.get(lead_id) is None:
        raise HTTPException(status_code=404, detail="No such lead")
    try:
        return outreach.start_outreach(lead_id, actor=user["id"], override=(body or StartOutreachBody()).override)
    except outreach.LowPriorityLead as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@app.post("/api/leads/{lead_id}/inbound")
def api_inbound(lead_id: str, body: InboundBody, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    """Record a reply from the lead (used by the Leads page now and the employer simulator in M3)."""
    if leads.get(lead_id) is None:
        raise HTTPException(status_code=404, detail="No such lead")
    return conversation.handle_inbound(lead_id, body.body, subject=body.subject, actor=user["id"])


# ---------------------------------------------------------------- Employer simulator (sandbox test tool)
class SimulatorBody(BaseModel):
    action: str = "script"       # script | opt_out | injection | guarantee | custom
    text: str | None = None


@app.get("/api/simulator/{lead_id}")
def api_simulator_view(lead_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    try:
        return simulator.describe(lead_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such lead") from None


@app.post("/api/simulator/{lead_id}/reply")
def api_simulator_reply(lead_id: str, body: SimulatorBody,
                        user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    try:
        return simulator.reply(lead_id, action=body.action, text=body.text, actor=f"simulator:{user['id']}")
    except KeyError:
        raise HTTPException(status_code=404, detail="No such lead") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# ---------------------------------------------------------------- F6 qualification + F7 reviewer dashboard
class DecisionBody(BaseModel):
    decision: str                       # approve | reject | edit | confirm_facts | resume | confirm_opt_out | resolve
    note: str = ""
    facts: dict[str, Any] | None = None
    confirm: list[str] | None = None    # confirm_facts: which AI-extracted facts the reviewer checked


def _with_case(item: dict[str, Any]) -> dict[str, Any]:
    row = db.q1("SELECT c.state, c.flags, l.company, l.full_name, l.email_norm, l.id AS lead_id FROM cases c "
                "JOIN leads l ON l.id = c.lead_id WHERE c.id=?", (item["case_id"],)) or {}
    return {**item, "case": row}


@app.get("/api/review")
def api_review(user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    """The reviewer queue: pending items (with their case) and recent decisions."""
    return {"pending": [_with_case(i) for i in review.pending()], "decided": [_with_case(i) for i in review.decided()]}


@app.post("/api/review/{item_id}/decide")
def api_review_decide(item_id: str, body: DecisionBody,
                      user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    try:
        return review.decide(item_id, body.decision, actor=user["id"], note=body.note, facts=body.facts,
                             confirm=body.confirm)
    except review.ReviewError as e:
        raise HTTPException(status_code=409 if "already decided" in str(e) else 400, detail=str(e)) from None


@app.post("/api/cases/{case_id}/qualify")
def api_qualify(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    """Qualify now with the facts known so far (unknown facts score 0, "not provided")."""
    if cases.get(case_id) is None:
        raise HTTPException(status_code=404, detail="No such case")
    found, sources = facts.from_case(case_id, providers.llm())
    try:
        return workflow.start(case_id, found, sources, actor=user["id"])
    except workflow.NotReady as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@app.get("/api/cases/{case_id}/qualification")
def api_qualification(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> list[dict[str, Any]]:
    rows = db.q("SELECT * FROM qualifications WHERE case_id=? ORDER BY id", (case_id,))
    for r in rows:
        for k in ("checks", "reasons", "facts"):
            r[k] = db.loads(r[k], None)
    return rows


# ---------------------------------------------------------------- Admin: reset demo data
class ResetBody(BaseModel):
    confirm: str                 # must be exactly "RESET"


@app.get("/api/admin/demo-reset")
def api_demo_reset_status(user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    return {"enabled": demo_reset.enabled(), "confirm_word": demo_reset.CONFIRM_WORD}


@app.post("/api/admin/demo-reset")
def api_demo_reset(body: ResetBody, user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    if body.confirm != demo_reset.CONFIRM_WORD:
        raise HTTPException(status_code=400, detail=f'Type {demo_reset.CONFIRM_WORD} to confirm')
    try:
        return demo_reset.reset_demo(actor=user["id"])
    except demo_reset.ResetDisabled as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


# ---------------------------------------------------------------- Mock LinkedIn API (sandbox lead source)
@app.get("/mock/linkedin/profiles")
def mock_linkedin_profiles(user: dict = Depends(auth.require_role("reviewer", "admin"))) -> dict[str, Any]:
    profiles = providers.lead_source().fetch_profiles()
    return {"source": "MOCK LinkedIn (synthetic)", "count": len(profiles), "profiles": profiles}
