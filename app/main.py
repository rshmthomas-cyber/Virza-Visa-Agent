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

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (audit, auth, cases, config, conversation, db, demo_path, demo_reset, documents, facts, forms, leads,
               outreach, provenance, providers, review, scheduling, simulator, tracker, workflow)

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
    # Each entry also carries one plain-English sentence ("what") and who did it; the raw JSON stays
    # in "detail" for the Technical detail expander.
    return [{**e, **tracker.describe(e)} for e in audit.entries(case_id=case_id, limit=min(limit, 1000))]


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
DECIDERS = ("reviewer",)        # D51: approve / reject / sign off / override a check / confirm a field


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
    out = {**item, "case": row}
    if item["kind"] == "qualification" and item["status"] == "pending" and item["payload"].get("verify_facts"):
        # D54: the employer's own words beside the AI-extracted facts, so the reviewer checks the facts
        # against the source (this case's client only; staff roles only).
        out["client_said"] = [r["text"] for r in db.q("SELECT text FROM conversations WHERE case_id=? AND role='client' "
                                                      "ORDER BY id DESC LIMIT 3", (item["case_id"],))][::-1]
    return out


@app.get("/api/review")
def api_review(user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    """The reviewer queue: pending items (with their case) and recent decisions."""
    return {"pending": [_with_case(i) for i in review.pending()], "decided": [_with_case(i) for i in review.decided()],
            "can_decide": user["role"] in DECIDERS}


@app.post("/api/review/{item_id}/decide")
def api_review_decide(item_id: str, body: DecisionBody,
                      user: dict = Depends(auth.require_role(*DECIDERS))) -> dict[str, Any]:
    try:
        return review.decide(item_id, body.decision, actor=user["id"], note=body.note, facts=body.facts,
                             confirm=body.confirm)
    except review.NotAllowed as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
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


# ---------------------------------------------------------------- F8 documents + F9 form (M5)
def _case_or_404(case_id: str) -> dict[str, Any]:
    case = cases.get(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="No such case")
    return case


@app.get("/api/cases")
def api_cases(user: dict = Depends(auth.require_role(*STAFF))) -> list[dict[str, Any]]:
    """Cases for the case page selector: state, company, flags (holds) and the plain status label."""
    rows = db.q("SELECT c.id, c.state, c.flags, l.company, l.id AS lead_id, l.score, "
                "(o.email_norm IS NOT NULL) AS opted_out FROM cases c JOIN leads l ON l.id = c.lead_id "
                "LEFT JOIN opt_outs o ON o.email_norm = l.email_norm ORDER BY c.id")
    return [{**r, "opted_out": bool(r["opted_out"]), "flags": db.loads(r["flags"], []),
             "status_label": leads.status_label({**r, "opted_out": bool(r["opted_out"])})} for r in rows]


@app.get("/api/cases/{case_id}/documents")
def api_case_documents(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    """Checklist and check results. Lists carry no personal values (redacted preview only)."""
    case = _case_or_404(case_id)
    docs = []
    for d in documents.current_documents(case_id):
        values = documents.fields_of(d)
        number = (values.get("document_number") or {}).get("value")
        docs.append({k: d[k] for k in ("id", "worker_id", "doc_type", "filename", "mime", "sha256", "size_bytes",
                                       "created_at", "uploaded_by", "status", "checks", "flags")}
                    | {"preview": documents.masked(number) if number else ""})
    return {"case": {"id": case_id, "state": case["state"], "flags": case["flags"]},
            "checklist": documents.checklist(case_id), "documents": docs,
            "request_preview": documents.request_items(case_id)}


@app.post("/api/cases/{case_id}/documents")
async def api_upload_document(case_id: str, worker_id: str = Form(...), doc_type: str = Form(...),
                              file: UploadFile = File(...), user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    data = await file.read()
    try:
        return documents.ingest(case_id, worker_id, doc_type, file.filename or "upload", data,
                                file.content_type or "application/octet-stream", actor=user["id"])
    except documents.DocumentError as e:
        raise HTTPException(status_code=409 if "collected after" in str(e) else 400, detail=str(e)) from None


@app.get("/api/documents/{doc_id}/file")
def api_document_file(doc_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> Response:
    """The decrypted file, for reviewer and admin only; every view is audited."""
    try:
        data, mime, filename = documents.view_file(doc_id, user)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such document") from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    return Response(content=data, media_type=mime, headers={"Content-Disposition": f'inline; filename="{filename}"',
                                                            "Cache-Control": "no-store"})


class ResolveBody(BaseModel):
    check: str
    result: str                  # pass | fail
    note: str = ""
    document_id: str | None = None
    worker_id: str | None = None


@app.post("/api/cases/{case_id}/documents/resolve")
def api_resolve_check(case_id: str, body: ResolveBody, user: dict = Depends(auth.require_role(*DECIDERS))) -> dict[str, Any]:
    _case_or_404(case_id)
    try:
        return documents.resolve(case_id, body.check, body.result, user["id"], note=body.note,
                                 document_id=body.document_id, worker_id=body.worker_id)
    except documents.DocumentError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@app.post("/api/cases/{case_id}/documents/request")
def api_request_documents(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    return documents.send_request(case_id, actor=user["id"])


@app.post("/api/simulator/{lead_id}/documents")
def api_simulator_documents(lead_id: str, fixed: bool = False,
                            user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    try:
        return simulator.send_documents(lead_id, fixed=fixed, actor=f"simulator:{user['id']}")
    except KeyError:
        raise HTTPException(status_code=404, detail="No such lead") from None
    except documents.DocumentError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@app.get("/api/cases/{case_id}/form")
def api_form(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    try:
        return forms.view(case_id, user)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


class FieldBody(BaseModel):
    worker_id: str
    field: str
    action: str                  # confirm | correct
    value: str | None = None
    note: str = ""


@app.post("/api/cases/{case_id}/form/fields")
def api_form_field(case_id: str, body: FieldBody, user: dict = Depends(auth.require_role(*DECIDERS))) -> dict[str, Any]:
    _case_or_404(case_id)
    try:
        if body.action == "confirm":
            forms.confirm(case_id, body.worker_id, body.field, user["id"], note=body.note)
        elif body.action == "correct":
            forms.correct(case_id, body.worker_id, body.field, body.value or "", user["id"], note=body.note)
        else:
            raise forms.FormError("action is confirm or correct")
    except forms.FormError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"ok": True, "blockers": forms.blockers(case_id)}


@app.post("/api/cases/{case_id}/form/complete")
def api_form_complete(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    try:
        return forms.complete(case_id, user["id"])
    except forms.FormError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


# ---------------------------------------------------------------- F10 officer call + F11 tracking (M6)
@app.get("/api/cases/{case_id}/booking")
def api_booking(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    slots = scheduling.offered(case_id)
    call = scheduling.active_call(case_id)
    calls = [{**c, "label": scheduling.slot_label(c["slot"])}
             for c in db.q("SELECT * FROM officer_calls WHERE case_id=? ORDER BY round", (case_id,))]
    return {"gate": scheduling.gate(case_id), "slots": [{"slot": x, "label": scheduling.slot_label(x)} for x in slots],
            "timezone": scheduling.TZ_LABEL, "call": {**call, "label": scheduling.slot_label(call["slot"])} if call else None,
            "calls": calls, "open_requests": scheduling.open_requests(case_id)}


class BookBody(BaseModel):
    slot: str


@app.post("/api/cases/{case_id}/booking")
def api_book(case_id: str, body: BookBody, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    """Book the officer call on the employer's behalf. Refused (and audited) unless approved and signed off."""
    _case_or_404(case_id)
    try:
        return scheduling.book(case_id, body.slot, actor=user["id"])
    except scheduling.BookingRefused as e:
        raise HTTPException(status_code=409, detail=f"Booking refused: {e}") from None


class SlotBody(BaseModel):
    n: int = 1


@app.post("/api/simulator/{lead_id}/choose-slot")
def api_simulator_slot(lead_id: str, body: SlotBody, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    try:
        return simulator.choose_slot(lead_id, body.n, actor=f"simulator:{user['id']}")
    except KeyError:
        raise HTTPException(status_code=404, detail="No such lead") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except scheduling.BookingRefused as e:
        raise HTTPException(status_code=409, detail=f"Booking refused: {e}") from None


class NoteBody(BaseModel):
    note: str = ""


@app.post("/api/cases/{case_id}/officer-requests/{request_id}/received")
def api_officer_request_received(case_id: str, request_id: int, body: NoteBody,
                                 user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    try:
        return scheduling.mark_received(case_id, request_id, user["id"], body.note)
    except scheduling.OutcomeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# The officer (SIMULATION) has least privilege: these read-only views and the call outcome. No files,
# no document values, no other endpoint (tests walk every route).
@app.get("/api/officer/cases")
def api_officer_cases(user: dict = Depends(auth.require_role("officer", "admin"))) -> list[dict[str, Any]]:
    return scheduling.officer_cases()


@app.get("/api/officer/cases/{case_id}")
def api_officer_case(case_id: str, user: dict = Depends(auth.require_role("officer", "admin"))) -> dict[str, Any]:
    try:
        return scheduling.officer_view(case_id, user)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


class OutcomeBody(BaseModel):
    outcome: str                 # completed | needs_more_info | no_show
    decision: str | None = None  # completed: approve | reject
    request: str | None = None   # needs_more_info: what the officer needs
    note: str = ""


@app.post("/api/officer/cases/{case_id}/outcome")
def api_officer_outcome(case_id: str, body: OutcomeBody, user: dict = Depends(auth.require_role("officer"))) -> dict[str, Any]:
    _case_or_404(case_id)
    try:
        return scheduling.record_outcome(case_id, body.outcome, user["id"], note=body.note, decision=body.decision,
                                         request=body.request)
    except scheduling.OutcomeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@app.get("/api/cases/{case_id}/timeline")
def api_timeline(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> dict[str, Any]:
    _case_or_404(case_id)
    return tracker.summary(case_id)


@app.get("/api/cases/{case_id}/audit.csv")
def api_case_audit_csv(case_id: str, user: dict = Depends(auth.require_role(*STAFF))) -> PlainTextResponse:
    _case_or_404(case_id)
    audit.record(user["id"], "audit_exported", case_id=case_id, detail={"scope": "case"})
    return PlainTextResponse(tracker.export_csv(case_id), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="audit-{case_id}.csv"'})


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
    except demo_reset.Busy as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except demo_reset.ResetDisabled as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


# ---------------------------------------------------------------- Mock LinkedIn API (sandbox lead source)
@app.get("/mock/linkedin/profiles")
def mock_linkedin_profiles(user: dict = Depends(auth.require_role("reviewer", "admin"))) -> dict[str, Any]:
    profiles = providers.lead_source().fetch_profiles()
    return {"source": "MOCK LinkedIn (synthetic)", "count": len(profiles), "profiles": profiles}


# ---------------------------------------------------------------- Admin: guided demo for the video
@app.get("/api/admin/demo")
def api_demo_status(user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    return demo_path.status()


@app.post("/api/admin/demo/start")
def api_demo_start(body: ResetBody, user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    if body.confirm != "RESET":
        raise HTTPException(status_code=400, detail='Type RESET to confirm')
    try:
        return demo_path.start(user["id"])
    except demo_reset.Busy as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except demo_reset.ResetDisabled as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


@app.get("/api/admin/demo/ai")
def api_demo_ai_status(user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    return demo_path.ai_status()


@app.post("/api/admin/demo/ai/next")
def api_demo_ai_next(user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    """Optional branch "Show AI extraction" (D54): never resets anything."""
    try:
        return demo_path.ai_advance(user["id"])
    except demo_reset.Busy as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@app.post("/api/admin/demo/next")
def api_demo_next(user: dict = Depends(auth.require_role("admin"))) -> dict[str, Any]:
    try:
        return demo_path.advance(user["id"])
    except demo_reset.Busy as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
