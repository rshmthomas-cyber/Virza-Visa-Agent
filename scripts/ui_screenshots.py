"""Screenshot every page of the UI in a headless browser, walking the guided demo with one window per role.

    python -m scripts.ui_screenshots [output folder]        (default: var/screenshots)

What it does:
  1. Seeds a THROWAWAY sandbox in a temp folder and starts the app on 127.0.0.1:8765, offline (FakeLLM,
     hash embeddings, its own demo passwords). Your var/ folder, .env passwords and Gemini key are not used.
  2. Opens three browser contexts (admin, reviewer, officer), like three windows, and runs the guided
     demo for Example Corp: admin starts it, the reviewer clicks Approve and Approve form in the UI,
     admin continues, the officer records the outcome. Then the optional "Show AI extraction" branch
     (the reviewer confirms one AI-extracted fact and corrects another in the UI, then approves).
     Harbor HVAC (fictional) is taken to its documents
     so the failing checks and the form's "need you" rows are on screen too.
  3. Saves a full-page PNG of every page at each point, plus the SAMPLE passport and offer letter.

Uses Playwright with the installed Microsoft Edge (channel "msedge"), a signed browser, because this
laptop blocks unsigned executables. Playwright is a dev-only tool (requirements-dev.txt).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from cryptography.fernet import Fernet

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
PASSWORDS = {"admin": "shots-admin", "reviewer": "shots-review", "officer": "shots-officer"}


def sandbox_env(data_dir: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"VISA_DATA_DIR": data_dir, "LLM_PROVIDER": "fake", "GEMINI_API_KEY": "", "EMBEDDING_PROVIDER": "hash",
                "DOC_ENCRYPTION_KEY": Fernet.generate_key().decode(), "ANONYMIZED_TELEMETRY": "False",
                "DEMO_PASSWORD_ADMIN": PASSWORDS["admin"], "DEMO_PASSWORD_REVIEWER": PASSWORDS["reviewer"],
                "DEMO_PASSWORD_OFFICER": PASSWORDS["officer"]})
    return env


def wait_up() -> None:
    for _ in range(120):
        try:
            urllib.request.urlopen(f"{BASE}/api/health", timeout=1)
            return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError("the app did not start")


def main(out: Path) -> list[str]:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    shots: list[str] = []
    data_dir = tempfile.mkdtemp(prefix="virza-shots-")
    env = sandbox_env(data_dir)
    subprocess.run([sys.executable, "-m", "app.seed"], env=env, check=True, capture_output=True)
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT), "--log-level", "warning"],
                              env=env)
    try:
        wait_up()
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            win = {}
            for role in ("admin", "reviewer", "officer"):
                ctx = browser.new_context(viewport={"width": 1280, "height": 900})
                pg = ctx.new_page()
                pg.on("dialog", lambda d: d.accept("RESET" if "RESET" in d.message else "Checked against the document (screenshot run)"))
                pg.goto(f"{BASE}/login")
                pg.fill("#username", role)
                pg.fill("#password", PASSWORDS[role])
                pg.click("button[type=submit]")
                pg.wait_for_url(f"{BASE}/app**")
                win[role] = pg

            def shot(role: str, hash_: str, name: str, wait: str | None = None) -> None:
                pg = win[role]
                pg.goto(f"{BASE}/app#{hash_}")
                pg.reload()                                   # same hash twice would not re-render
                pg.wait_for_load_state("networkidle")
                if wait:
                    pg.wait_for_selector(wait)
                pg.wait_for_timeout(400)
                path = out / f"{len(shots) + 1:02d}-{name}.png"
                pg.screenshot(path=str(path), full_page=True)
                shots.append(path.name)

            def click(role: str, text: str) -> None:
                pg = win[role]
                pg.get_by_role("button", name=text).first.click()
                pg.wait_for_load_state("networkidle")
                pg.wait_for_timeout(600)

            api = {r: win[r].context.request for r in win}

            # Guided demo, part 1: admin starts it; it stops at the reviewer's first approval.
            shot("admin", "demo", "admin-guided-demo-before-start")
            click("admin", "Start the guided demo (resets the sandbox)")
            win["admin"].wait_for_selector("text=Your turn")
            shot("admin", "demo", "admin-guided-demo-paused-for-reviewer")
            shot("reviewer", "leads", "reviewer-leads")
            shot("reviewer", "mail", "reviewer-mail")
            shot("reviewer", "review", "reviewer-review-qualification")
            shot("admin", "review", "admin-review-read-only")
            shot("reviewer", "case/CASE-LI-001/overview", "reviewer-case-waiting-for-approval")
            win["reviewer"].goto(f"{BASE}/app#review")
            win["reviewer"].reload()
            win["reviewer"].wait_for_selector("button:has-text('Approve')")
            click("reviewer", "Approve")

            # Part 2: documents and form run; it stops at Approve form.
            shot("admin", "demo", "admin-guided-demo-after-approval")
            click("admin", "Run to the next human step")
            shot("reviewer", "case/CASE-LI-001/documents", "reviewer-case-documents-clean")
            shot("reviewer", "case/CASE-LI-001/form", "reviewer-case-form-complete")
            shot("reviewer", "review", "reviewer-review-form-signoff")
            win["reviewer"].wait_for_selector("button:has-text('Approve form')")
            click("reviewer", "Approve form")

            # Part 3: the employer books; the officer records the outcome.
            win["admin"].goto(f"{BASE}/app#demo")
            win["admin"].reload()
            win["admin"].wait_for_selector("#demo-next:not([disabled])")
            click("admin", "Run to the next human step")
            shot("admin", "demo", "admin-guided-demo-paused-for-officer")
            shot("reviewer", "case/CASE-LI-001/overview", "reviewer-case-call-booked")
            shot("officer", "officer", "officer-list")
            shot("officer", "officer/CASE-LI-001", "officer-case-read-only", wait="#outcome")
            win["officer"].select_option("select[name=outcome]", "completed")
            win["officer"].select_option("select[name=decision]", "approve")
            click("officer", "Record outcome")
            shot("officer", "officer/CASE-LI-001", "officer-case-after-outcome")
            shot("admin", "demo", "admin-guided-demo-finished")
            shot("reviewer", "tracker/CASE-LI-001", "reviewer-tracker")
            shot("reviewer", "case/CASE-LI-001/overview", "reviewer-case-closed")

            # Optional branch "Show AI extraction" (D54): a vague reply; the offline FakeLLM extracts what code
            # could not; the reviewer confirms one AI fact, corrects the other in the UI, then approves.
            win["admin"].goto(f"{BASE}/app#demo")
            win["admin"].reload()
            win["admin"].wait_for_load_state("networkidle")
            click("admin", "Show AI extraction")
            shot("admin", "demo", "admin-guided-demo-ai-branch-waiting")
            shot("reviewer", "review", "reviewer-review-ai-extracted-facts")
            rv = win["reviewer"]
            rv.locator("[data-confirm-fact=hiring_evidence]").first.click()
            rv.wait_for_load_state("networkidle")
            rv.wait_for_timeout(600)
            rv.locator("[data-correct-fact=workers]").first.click()
            rv.locator("[data-edit] [data-fact=workers]").first.fill("42")
            rv.locator("[data-edit] [data-fact=roles]").first.fill("Electrician, Registered Nurse")
            rv.get_by_role("button", name="Save edits and re-score").first.click()
            rv.wait_for_load_state("networkidle")
            rv.wait_for_timeout(600)
            path = out / f"{len(shots) + 1:02d}-reviewer-review-ai-facts-checked.png"
            rv.screenshot(path=str(path), full_page=True)
            shots.append(path.name)
            click("reviewer", "Approve")
            shot("admin", "demo", "admin-guided-demo-ai-branch-done")

            # A case with problems: Harbor HVAC (expired passport, missing photo, name mismatch).
            r = api["reviewer"]
            r.post(f"{BASE}/api/leads/LEAD-LI-009/outreach", data={})
            r.post(f"{BASE}/api/simulator/LEAD-LI-009/reply", data={"action": "script"})
            items = r.get(f"{BASE}/api/review").json()["pending"]
            item = next(i for i in items if i["case_id"] == "CASE-LI-009")
            r.post(f"{BASE}/api/review/{item['id']}/decide", data={"decision": "approve"})
            r.post(f"{BASE}/api/simulator/LEAD-LI-009/documents", data={})
            shot("reviewer", "case/CASE-LI-009/documents", "reviewer-case-documents-with-problems")
            r.post(f"{BASE}/api/simulator/LEAD-LI-009/documents?fixed=true", data={})
            shot("reviewer", "case/CASE-LI-009/form", "reviewer-case-form-all-verified")
            # Two real uploads so the form shows an amber and a red row: an offer letter titled "EMPLOYMENT
            # CONTRACT" (type not recognised, so it is held for a person and its values wait for Confirm)
            # and an offer letter with no "Position" line (that field stays blank: never guessed).
            from app import samples
            held = samples.pdf([(40, 780, 18, "F1", "EMPLOYMENT CONTRACT (SAMPLE)"), (40, 720, 11, "F1", "Employer: Harbor HVAC Services (fictional)"),
                                (40, 700, 11, "F1", "Employee name: Sample Worker Five"), (40, 680, 11, "F1", "Date of birth: 1985-07-21"),
                                (40, 660, 11, "F1", "Position: HVAC Technician"), (40, 640, 11, "F1", "Monthly salary: 0000 (sample value)")])
            letter = samples.pdf([(40, 780, 18, "F1", "OFFER OF EMPLOYMENT (SAMPLE)"), (40, 720, 11, "F1", "Employer: Harbor HVAC Services (fictional)"),
                                  (40, 700, 11, "F1", "Employee name: Sample Worker Six"), (40, 680, 11, "F1", "Date of birth: 1993-11-02")])
            for wid, kind, name, data in (("MOCK-WK-005", "offer_letter", "contract-SAMPLE.pdf", held),
                                          ("MOCK-WK-006", "offer_letter", "letter-SAMPLE.pdf", letter)):
                r.post(f"{BASE}/api/cases/CASE-LI-009/documents", multipart={
                    "worker_id": wid, "doc_type": kind, "file": {"name": name, "mimeType": "application/pdf", "buffer": data}})
            shot("reviewer", "case/CASE-LI-009/form", "reviewer-case-form-needs-you")
            shot("reviewer", "case/CASE-LI-009/documents", "reviewer-case-documents-held-for-a-person")
            shot("reviewer", "simulator", "reviewer-employer-simulator")
            shot("admin", "audit", "admin-audit-log")
            shot("reviewer", "review", "reviewer-review-decided")

            # The SAMPLE documents, as a reviewer opens them (audited).
            docs = r.get(f"{BASE}/api/cases/CASE-LI-001/documents").json()["documents"]
            for doc_type in ("passport", "offer_letter"):
                d = next(x for x in docs if x["doc_type"] == doc_type)
                pg = win["reviewer"]
                pg.goto(f"{BASE}/api/documents/{d['id']}/file")
                pg.wait_for_timeout(2500)
                path = out / f"{len(shots) + 1:02d}-sample-{doc_type.replace('_', '-')}.png"
                pg.screenshot(path=str(path))
                shots.append(path.name)
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)
    return shots


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("var") / "screenshots"
    for name in main(target):
        print(target / name)
