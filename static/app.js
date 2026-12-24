// UI shell: one page, switched by the URL hash (#audit, #mail, ...). Plain JavaScript, no build step.
// The server enforces roles on every API call; this file only decides what to show.

// roles: who sees the page in the menu (the server still checks every call). The officer sees only
// the officer page (least privilege, D47).
const STAFF_ROLES = ["reviewer", "admin"];
const PAGES = [
  { id: "leads", title: "Leads", render: renderLeads, roles: STAFF_ROLES },
  { id: "case", title: "Case: documents, form & call", render: renderCase, roles: STAFF_ROLES },
  { id: "tracker", title: "Case tracker", render: renderTracker, roles: STAFF_ROLES },
  { id: "mail", title: "Mail catcher", render: renderMail, roles: STAFF_ROLES },
  { id: "simulator", title: "Employer simulator", render: renderSimulator, roles: STAFF_ROLES },
  { id: "review", title: "Reviewer dashboard", render: renderReview, roles: STAFF_ROLES },
  { id: "officer", title: "Officer simulation", render: renderOfficer, roles: ["officer", "admin"] },
  { id: "audit", title: "Audit log", render: renderAudit, roles: STAFF_ROLES },
  { id: "demo", title: "Guided demo", render: renderDemo, roles: ["admin"] },
];

const page = document.getElementById("page");
let me = null;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const res = await fetch(path, options);
  if (res.status === 401) { location.href = "/login"; throw new Error("not logged in"); }
  if (res.status === 403) { throw new Error("Your role cannot open this page."); }
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json()).detail; } catch (e) { /* not JSON */ }
    throw new Error(typeof detail === "string" && detail ? detail : `Request failed (${res.status})`);
  }
  return res;
}

// ---------------------------------------------------------------- Provenance (who wrote what)
// Server side: app/writer.py writes every outbound email and records source/model/hashes/parts/steps;
// app/provenance.py serves them. This file only displays them.
const BADGE_CLASS = { ai: "ai", template: "tpl", fallback: "sim", inbound: "in", unknown: "tpl" };
const PART_LABEL = { ai: "AI-written", template: "Template (code)", faq: "Verified FAQ text (code)", code: "Added by code" };

function badgeHtml(made) {
  const b = (made && made.badge) || { kind: "unknown", text: "Unknown" };
  return `<span class="pill ${BADGE_CLASS[b.kind] || "tpl"}">${esc(b.text)}</span>`;
}

function partsHtml(made, body) {
  if (!made || !made.parts || !made.parts.length) { return `<pre class="mail-body">${esc(body)}</pre>`; }
  return `<div class="parts">${made.parts.map((p) => `<div class="part part-${esc(p.by)}">
      <span class="part-label">${esc(PART_LABEL[p.by] || p.by)} · ${esc(p.label)}</span>
      <pre class="part-text">${esc(p.text)}</pre></div>`).join("")}</div>`;
}

function stepsHtml(made) {
  if (!made || !made.steps || !made.steps.length) { return ""; }
  const title = made.badge && made.badge.kind === "inbound" ? "How this message was handled" : "How this reply was made";
  const rows = made.steps.map((s) => {
    const who = s.by === "AI" ? '<span class="pill ai">AI</span>' : s.by === "-" ? '<span class="muted">not run</span>'
      : s.by.includes("AI") ? `<span class="pill ai">${esc(s.by)}</span>` : `<span class="pill tpl">${esc(s.by)}</span>`;
    return `<tr><td>${esc(s.step)}</td><td>${who}</td><td>${esc(s.result)}</td></tr>`;
  }).join("");
  const hashes = made.prompt_sha256 || made.output_sha256
    ? `<p class="muted mono">model: ${esc(made.model)}<br>prompt SHA-256: ${esc(made.prompt_sha256 || "-")}<br>AI output SHA-256: ${esc(made.output_sha256 || "- (no output)")}</p>`
    : made.source ? `<p class="muted">No model was called for this message (source: ${esc(made.source)}).</p>` : "";
  return `<details class="how"><summary>${title}</summary>
    <table class="steps"><thead><tr><th>Step</th><th>Code or AI</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table>${hashes}</details>`;
}

function messageHtml(m) {
  return `${partsHtml(m.made, m.body)}${stepsHtml(m.made)}`;
}

function renderPlaceholder(p) {
  const sim = p.id === "officer" ? ' <span class="pill sim">SIMULATION</span>' : "";
  page.innerHTML = `<div class="card"><h1>${esc(p.title)}${sim}</h1>
    <p class="muted">${esc(p.text)}</p><p>Coming in milestone <strong>${esc(p.milestone)}</strong>.</p></div>`;
}

async function renderAudit() {
  page.innerHTML = `<div class="card"><h1>Audit log</h1>
    <p class="muted">Every agent step, email, decision and role action. Each entry is hash-chained to the previous one.</p>
    <div class="toolbar"><button id="verify" type="button">Verify chain</button>
    <a class="btn secondary" href="/api/audit/export.csv">Export CSV (admin)</a><span id="verify-result"></span></div>
    <table><thead><tr><th>#</th><th>Time (UTC)</th><th>Actor</th><th>Action</th><th>Case</th><th>Detail</th></tr></thead>
    <tbody id="rows"><tr><td colspan="6">Loading…</td></tr></tbody></table></div>`;
  document.getElementById("verify").onclick = async () => {
    const out = document.getElementById("verify-result");
    try {
      const r = await (await api("/api/audit/verify")).json();
      out.innerHTML = r.valid ? `<span class="pill ok">Chain valid · ${r.entries} entries</span>`
                              : `<span class="pill bad">Broken at entry #${r.broken_at_id}</span>`;
    } catch (e) { out.textContent = e.message; }
  };
  try {
    const rows = await (await api("/api/audit?limit=200")).json();
    document.getElementById("rows").innerHTML = rows.map((r) => `<tr><td>${r.id}</td><td>${esc(r.ts)}</td>
      <td>${esc(r.actor)}</td><td>${esc(r.action)}</td><td>${esc(r.case_id)}</td><td class="mono">${esc(r.detail)}</td></tr>`).join("")
      || '<tr><td colspan="6">No entries yet.</td></tr>';
  } catch (e) { document.getElementById("rows").innerHTML = `<tr><td colspan="6">${esc(e.message)}</td></tr>`; }
}

async function renderMail() {
  page.innerHTML = `<div class="card"><h1>Mail catcher</h1>
    <p class="muted">Every email the agent "sends" lands here. Nothing leaves the sandbox. Agent address: agent@example.test.
    The badge says who wrote each email; click a subject for the staff view (each part labelled AI or code) and "How this reply was made".</p>
    <table><thead><tr><th>#</th><th>Time (UTC)</th><th>Direction</th><th>Written by</th><th>From</th><th>To</th><th>Subject</th></tr></thead>
    <tbody id="rows"><tr><td colspan="7">Loading…</td></tr></tbody></table></div>`;
  try {
    const rows = await (await api("/api/mail")).json();
    document.getElementById("rows").innerHTML = rows.map((m) => `<tr><td>${m.id}</td><td>${esc(m.created_at)}</td>
      <td>${esc(m.direction)}</td><td>${badgeHtml(m.made)}</td>
      <td>${esc(m.from_addr)}</td><td>${esc(m.to_addr)}</td>
      <td><details><summary>${esc(m.subject)}</summary>${messageHtml(m)}</details></td></tr>`).join("")
      || '<tr><td colspan="7">No messages yet. Import leads and run outreach on the Leads page.</td></tr>';
  } catch (e) { document.getElementById("rows").innerHTML = `<tr><td colspan="7">${esc(e.message)}</td></tr>`; }
}

async function renderLeads() {
  page.innerHTML = `<div class="card"><h1>Leads</h1>
    <p class="muted">Mock LinkedIn profiles, de-duplicated by email and ranked by a priority score (click a score for its reasons).
    Outreach emails always disclose that they come from an AI. At most two follow-ups; an opt-out stops everything.</p>
    <div class="toolbar">
      <button id="import" type="button">1. Import leads</button>
      <button id="outreach" type="button">2. Run outreach (score ≥ 30)</button>
      <button id="followups" class="secondary" type="button">3. Run follow-ups (+3 days, demo clock)</button>
      <span id="result" class="muted"></span>
    </div>
    <table><thead><tr><th>Rank</th><th>Score</th><th>Contact</th><th>Company</th><th>Case state</th><th>Follow-ups</th><th>Actions</th></tr></thead>
    <tbody id="rows"><tr><td colspan="7">Loading…</td></tr></tbody></table></div>`;

  const show = (r) => { document.getElementById("result").textContent = Object.entries(r).map(([k, v]) => `${k}: ${v}`).join(" · "); };
  const act = async (path, body) => {
    try { show(await (await api(path, body)).json()); await loadRows(); } catch (e) { document.getElementById("result").textContent = e.message; }
  };
  document.getElementById("import").onclick = () => act("/api/leads/import", {});
  document.getElementById("outreach").onclick = () => act("/api/outreach/run", {});
  document.getElementById("followups").onclick = () => act("/api/outreach/follow-ups", { days_ahead: 3 });

  async function loadRows() {
    const tbody = document.getElementById("rows");
    try {
      const rows = await (await api("/api/leads")).json();
      tbody.innerHTML = rows.map((l) => {
        const reasons = l.score_reasons.map((c) => `<li>${c.points}/${c.max} · ${esc(c.reason)}</li>`).join("");
        const skipped = l.state === "lead_imported" && l.low_priority && !l.opted_out;
        const pill = l.opted_out ? "bad" : skipped ? "sim" : "";
        const state = pill ? `<span class="pill ${pill}">${esc(l.status_label)}</span>` : esc(l.status_label);
        const flags = (l.flags || []).map((f) => ` <span class="pill bad">${esc(f)}</span>`).join("");
        let send = "";
        if (l.state === "lead_imported" && !l.opted_out) {
          send = skipped
            ? `<button class="secondary warn" type="button" data-override="${esc(l.id)}" data-score="${l.score}">Override: send anyway</button>`
            : `<button class="secondary" type="button" data-send="${esc(l.id)}">Send outreach</button>`;
        }
        const stop = l.opted_out ? "" : `<button class="secondary" type="button" data-stop="${esc(l.id)}">Simulate "STOP" reply</button>`;
        const qualify = l.state === "conversation" && !l.opted_out
          ? `<button class="secondary" type="button" data-qualify="${esc(l.case_id || l.id.replace("LEAD", "CASE"))}" title="Score now with the facts known so far">Qualify now</button>` : "";
        const cid = esc(l.case_id || l.id.replace("LEAD", "CASE"));
        const docs = (["documents_requested", "documents_checked", "form_filled"].includes(l.state)
          ? `<a class="btn secondary" href="#case/${cid}/documents">Documents &amp; form</a>` : "")
          + (["form_approved", "call_offered", "officer_call_booked", "call_missed", "closed_approved", "closed_rejected"].includes(l.state)
          ? `<a class="btn secondary" href="#case/${cid}/overview">Officer call</a>` : "")
          + ` <a class="btn secondary" href="#tracker/${cid}">Tracker</a>`;
        return `<tr${skipped ? ' class="dim"' : ""}><td>${l.rank}</td>
          <td><details><summary><strong>${l.score}</strong></summary><ul class="reasons">${reasons}</ul></details></td>
          <td>${esc(l.full_name)}<br><span class="muted">${esc(l.email)}</span></td>
          <td>${esc(l.company)}<br><span class="muted">client ${esc(l.employer_id)}</span></td>
          <td>${state}${flags}</td><td>${l.follow_ups_sent ?? 0} / 2</td>
          <td>${send} ${qualify} ${docs} ${stop}</td></tr>`;
      }).join("") || '<tr><td colspan="7">No leads yet. Click "Import leads".</td></tr>';
      tbody.querySelectorAll("[data-send]").forEach((b) => { b.onclick = () => act(`/api/leads/${b.dataset.send}/outreach`, {}); });
      tbody.querySelectorAll("[data-override]").forEach((b) => {
        b.onclick = () => {
          const ok = confirm(`This lead is low priority (score ${b.dataset.score} < 30).\n\nSend the outreach email anyway? The override is recorded in the audit log under your name.`);
          if (ok) { act(`/api/leads/${b.dataset.override}/outreach`, { override: true }); }
        };
      });
      tbody.querySelectorAll("[data-qualify]").forEach((b) => { b.onclick = () => act(`/api/cases/${b.dataset.qualify}/qualify`, {}); });
      tbody.querySelectorAll("[data-stop]").forEach((b) => { b.onclick = () => act(`/api/leads/${b.dataset.stop}/inbound`, { body: "STOP" }); });
    } catch (e) { tbody.innerHTML = `<tr><td colspan="7">${esc(e.message)}</td></tr>`; }
  }
  await loadRows();
}

// Employer simulator: play the lead's HR contact. Every message goes through the same pipeline as a real reply.
let simLead = "";

async function renderSimulator() {
  page.innerHTML = `<div class="card"><h1>Employer simulator <span class="pill sim">SANDBOX TEST TOOL</span></h1>
    <p class="muted">Reply as the lead's (fictional) HR contact. Scripted replies follow the seeded behaviour: keen, doubtful or ineligible.
    The agent's answer appears in the thread and in the Mail catcher.</p>
    <div class="toolbar"><label>Lead <select id="sim-lead"><option value="">Loading…</option></select></label></div>
    <div id="sim-body"></div></div>`;
  let all = [];
  try { all = await (await api("/api/leads")).json(); } catch (e) { document.getElementById("sim-body").textContent = e.message; return; }
  const contacted = all.filter((l) => l.state !== "lead_imported" || l.opted_out);
  const select = document.getElementById("sim-lead");
  if (!contacted.length) {
    select.innerHTML = '<option value="">No contacted leads</option>';
    document.getElementById("sim-body").innerHTML = '<p>Send outreach on the Leads page first; then reply here as the employer.</p>';
    return;
  }
  if (!contacted.some((l) => l.id === simLead)) { simLead = contacted[0].id; }
  select.innerHTML = contacted.map((l) => `<option value="${esc(l.id)}"${l.id === simLead ? " selected" : ""}>${esc(l.id)} · ${esc(l.company)}</option>`).join("");
  select.onchange = () => { simLead = select.value; loadLead(); };

  async function loadLead(last) {
    const box = document.getElementById("sim-body");
    try {
      const v = await (await api(`/api/simulator/${simLead}`)).json();
      const lead = (await (await api("/api/leads")).json()).find((l) => l.id === simLead) || {};
      const flags = (lead.flags || []).map((f) => ` <span class="pill bad">${esc(f)}</span>`).join("");
      const thread = v.thread.map((m) => `<div class="msg ${m.direction}"><div class="muted">${m.direction === "inbound" ? "Employer (simulated)" : "Agent"} · ${esc(m.created_at)} · ${esc(m.subject)} ${badgeHtml(m.made)}</div>
        ${messageHtml(m)}</div>`).join("") || '<p class="muted">No messages yet.</p>';
      box.innerHTML = `<p><strong>${esc(v.company)}</strong> · ${esc(v.contact)} · behaviour <span class="pill">${esc(v.behaviour)}</span>
          · case state <strong>${esc(lead.status_label || lead.state)}</strong>${flags}<br><span class="muted">Test purpose: ${esc(v.test_purpose)}</span></p>
        ${last ? `<div class="result-box">${last}</div>` : ""}
        <div class="toolbar">
          <button type="button" id="sim-script" title="${esc(v.next_scripted_reply)}">Send next scripted reply</button>
          <button type="button" class="secondary" id="sim-guarantee">Ask for a guarantee</button>
          <button type="button" class="secondary warn" id="sim-injection">Send injection test</button>
        </div>
        <p class="muted">Next scripted reply: “${esc(v.next_scripted_reply)}”</p>
        <div class="toolbar"><select id="sim-optout">${v.opt_out_examples.map((t) => `<option>${esc(t)}</option>`).join("")}</select>
          <button type="button" class="secondary warn" id="sim-optout-send">Send this opt-out</button></div>
        <div class="toolbar"><input id="sim-text" placeholder="Custom reply as the employer…" size="60">
          <button type="button" class="secondary" id="sim-custom">Send custom reply</button></div>
        <h2>Thread</h2>${thread}`;
      const send = async (action, text) => {
        try {
          const r = await (await api(`/api/simulator/${simLead}/reply`, { action, text })).json();
          const answers = (r.answers || []).map((a) => `${a.status === "answered" ? a.faq_id : "handover"}`).join(", ");
          const outcome = r.opt_out ? '<span class="pill bad">opt-out: all outreach stopped</span>'
            : r.on_hold ? '<span class="pill sim">possible opt-out: on hold for the reviewer</span>'
            : r.injection ? '<span class="pill bad">injection ignored and flagged</span>' : '<span class="pill ok">handled</span>';
          const by = r.written_by ? ` · reply written by: ${esc(r.written_by)}` : "";
          const q = r.qualification ? ` · qualification: score ${r.qualification.score}, ${esc(r.qualification.outcome)}${r.qualification.paused_for_review ? " (waiting for the reviewer)" : ""}` : "";
          await loadLead(`${outcome} · state ${esc(r.state)} · reply sent: ${r.reply_sent ? "yes" : "no"}${answers ? ` · answers: ${esc(answers)}` : ""}${by}${q}`);
        } catch (e) { await loadLead(esc(e.message)); }
      };
      document.getElementById("sim-script").onclick = () => send("script");
      document.getElementById("sim-guarantee").onclick = () => send("guarantee");
      document.getElementById("sim-injection").onclick = () => send("injection");
      document.getElementById("sim-optout-send").onclick = () => send("opt_out", document.getElementById("sim-optout").value);
      document.getElementById("sim-custom").onclick = () => send("custom", document.getElementById("sim-text").value);
    } catch (e) { box.textContent = e.message; }
  }
  await loadLead();
}

// Reviewer dashboard (F7): every decision here is made by a person and audited. Qualification items are
// paused LangGraph approvals (app/workflow.py); deciding one resumes the saved workflow, even after a restart.
const KIND_TITLE = { qualification: "Qualification", form_approval: "Form sign-off (before anything goes to the officer)",
  possible_opt_out: "Possible opt-out (on hold)",
  handover: "Handover: question the agent could not answer", tough_case: "Tough case" };
const DECISION_LABEL = { approve: "Approve", send_back: "Send the form back for changes", reject: "Reject", edit: "Edit facts and re-score",
  confirm_facts: "Confirm AI-extracted fact is correct (rule then decides)", resume: "Resume (not an opt-out)",
  confirm_opt_out: "Confirm opt-out", resolve: "Mark handled" };
const FACT_FIELDS = [["destination_country", "Destination (code)"], ["registration_number", "Registration number"],
  ["roles", "Roles (comma separated)"], ["workers", "Workers"], ["hiring_evidence", "Hiring evidence"],
  ["start_date", "Start date (YYYY-MM-DD)"], ["prior_visa_refusal", "Prior visa refusal"]];

// Where each fact came from (app/facts.py). AI-extracted facts are marked so the reviewer verifies them.
const SOURCE_LABEL = { AI: "AI-extracted", code: "Read by code", reviewer: "Reviewer-edited" };

function sourceTag(src) {
  if (!src) { return '<span class="muted">not provided</span>'; }
  const label = SOURCE_LABEL[src.source] || src.source;
  if (src.source === "AI") {
    return `<span class="pill ai" title="Extracted by ${esc(src.model || "the model")}; not confirmed by code">${label} · confidence ${esc(src.confidence)}</span>
      <span class="pill sim">verify</span>`;
  }
  const extra = src.source === "reviewer" ? ` · ${esc(src.by)}` : "";
  return `<span class="pill tpl" title="${esc(src.evidence || "")}">${label}${extra}</span>`;
}

function qualificationHtml(p) {
  const outcomePill = p.outcome === "qualified" ? "ok" : p.outcome === "declined" ? "bad" : "sim";
  const checks = (p.checks || []).map((c) => `<tr><td>${esc(c.check.replace(/_/g, " "))}</td><td>${c.points}/${c.max}</td>
      <td><span class="pill ${c.result === "pass" ? "ok" : c.result === "fail" ? "bad" : "tpl"}">${esc(c.result)}</span></td><td>${esc(c.reason)}</td></tr>`).join("");
  const facts = FACT_FIELDS.map(([k, label]) => {
    const v = (p.facts || {})[k];
    return `<tr><td>${esc(label)}</td><td>${esc(Array.isArray(v) ? v.join(", ") : v ?? "")}</td><td>${sourceTag((p.sources || {})[k])}</td></tr>`;
  }).join("");
  const verify = (p.verify_facts || []).length ? `<p class="pill sim">Verify before the rule decides: ${esc(p.verify_facts.join(", "))}
      (AI-extracted). Check it against the employer's emails, then confirm it or correct it below. You cannot approve past a hard rule.</p>` : "";
  return `${verify}<p><strong>Score ${p.score}/100</strong> · <span class="pill ${outcomePill}">${esc(p.outcome)}</span>
      · decided by <strong>${esc(p.decided_by)}</strong> (code: app/qualification.py)</p>
    <ul class="reasons">${(p.reasons || []).slice(0, 1 + (p.escalations || []).length).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
    <table class="steps"><thead><tr><th>Check</th><th>Points</th><th>Result</th><th>Reason</th></tr></thead><tbody>${checks}</tbody></table>
    <h3>Facts used</h3>
    <table class="steps"><thead><tr><th>Fact</th><th>Value</th><th>Source</th></tr></thead><tbody>${facts}</tbody></table>
    ${Object.values(p.sources || {}).some((s) => s && s.source === "AI")
      ? '<p class="muted">Facts marked <strong>AI-extracted</strong> were filled in by the model, not read by code: check them against the employer\'s emails before approving.</p>' : ""}`;
}

function editFormHtml(item) {
  const f = item.payload.facts || {};
  return `<details class="how"><summary>Edit facts (re-scored by the same code; does not approve)</summary><div class="edit-grid">
    ${FACT_FIELDS.map(([k, label]) => {
      const v = Array.isArray(f[k]) ? f[k].join(", ") : f[k] ?? "";
      if (k === "prior_visa_refusal") {
        return `<label>${esc(label)} <input type="checkbox" data-fact="${k}" ${f[k] ? "checked" : ""}></label>`;
      }
      if (k === "hiring_evidence") {
        return `<label>${esc(label)} <select data-fact="${k}">${["", "offer_letter", "approved_headcount"].map((o) =>
          `<option value="${o}" ${o === (f[k] || "") ? "selected" : ""}>${o || "(none)"}</option>`).join("")}</select></label>`;
      }
      return `<label>${esc(label)} <input data-fact="${k}" value="${esc(v)}"></label>`;
    }).join("")}</div>
    <button type="button" class="secondary" data-decide="edit" data-item="${esc(item.id)}">Save edits and re-score</button>
    <p class="muted">Re-scored by the same code. This does not approve: a declined result is declined; otherwise a new review item appears for you to approve.</p></details>`;
}

async function renderReview() {
  page.innerHTML = `<div class="card"><h1>Reviewer dashboard</h1>
    <p class="muted">Qualification is decided in code; a person approves before any visa work starts. Approvals are paused
    LangGraph workflows and survive a restart. Every decision is recorded in the audit log under your name.</p>
    <div id="review-result" class="muted"></div><div id="pending">Loading…</div></div>
    <div class="card"><h2>Recent decisions</h2><div id="decided"></div></div>`;
  let data;
  try { data = await (await api("/api/review")).json(); } catch (e) { document.getElementById("pending").textContent = e.message; return; }
  const box = document.getElementById("pending");
  box.innerHTML = data.pending.map((item) => {
    const c = item.case || {};
    const body = item.kind === "qualification" ? qualificationHtml(item.payload)
      : item.kind === "form_approval" ? `<p>Round ${esc(item.payload.round)} · ${esc(item.payload.workers)} worker(s) ·
          ${esc(item.payload.fields)} fields: ${esc(item.payload.auto_verified_fields)} verified by code at high confidence,
          ${esc(item.payload.reviewed_fields)} confirmed or corrected by a reviewer.</p>
          <p>Open the <a href="#case/${esc(item.case_id)}/form">form</a> and check it. <strong>Approve form</strong> signs the whole form off
          under your name; only then are officer-call slots offered.</p>`
      : `<pre class="mail-body">${esc(JSON.stringify(item.payload, null, 2))}</pre>`;
    const buttons = item.decisions.filter((d) => d !== "edit").map((d) =>
      `<button type="button" class="${d === "reject" || d === "confirm_opt_out" || d === "send_back" ? "secondary warn" : ""}" data-decide="${d}" data-item="${esc(item.id)}">${esc(item.kind === "form_approval" && d === "approve" ? "Approve form" : (DECISION_LABEL[d] || d))}</button>`).join(" ");
    return `<div class="review-item" data-id="${esc(item.id)}">
      <h2>${esc(item.id)} · ${esc(KIND_TITLE[item.kind] || item.kind)}</h2>
      <p>${esc(c.company)} · ${esc(c.full_name)} · case <strong>${esc(item.case_id)}</strong> (${esc(c.state)}) · queued ${esc(item.created_at)}</p>
      ${body}
      <div class="toolbar"><input data-note size="50" placeholder="Note for the audit log (not sent to the employer)"> ${buttons}</div>
      ${item.decisions.includes("edit") ? editFormHtml(item) : ""}</div>`;
  }).join("") || "<p>Nothing waiting for review.</p>";
  document.getElementById("decided").innerHTML = data.decided.length ? `<table><thead><tr><th>Item</th><th>Kind</th><th>Case</th>
    <th>Decision</th><th>By</th><th>When</th><th>Note</th></tr></thead><tbody>${data.decided.map((i) => `<tr><td>${esc(i.id)}</td>
    <td>${esc(i.kind)}</td><td>${esc(i.case_id)}</td><td>${esc(i.decision)}</td><td>${esc(i.decided_by)}</td><td>${esc(i.decided_at)}</td>
    <td>${esc(i.decision_note)}</td></tr>`).join("")}</tbody></table>` : '<p class="muted">No decisions yet.</p>';

  box.querySelectorAll("[data-decide]").forEach((b) => {
    b.onclick = async () => {
      const wrap = b.closest(".review-item");
      const body = { decision: b.dataset.decide, note: wrap.querySelector("[data-note]").value };
      if (body.decision === "edit") {
        body.facts = {};
        wrap.querySelectorAll("[data-fact]").forEach((el) => {
          body.facts[el.dataset.fact] = el.type === "checkbox" ? el.checked : el.value;
        });
      }
      if ((body.decision === "reject" || body.decision === "confirm_opt_out") &&
          !confirm(`${DECISION_LABEL[body.decision]} for ${b.dataset.item}? The employer is emailed (or outreach stops).`)) { return; }
      try {
        const r = await (await api(`/api/review/${b.dataset.item}/decide`, body)).json();
        await renderReview();
        const next = r.new_item_id ? ` · re-scored ${esc(r.score)} (${esc(r.outcome)}): new item ${esc(r.new_item_id)} waits for approval` : "";
        document.getElementById("review-result").innerHTML = `<span class="pill ok">${esc(r.item_id)}: ${esc(r.decision)} → case state ${esc(r.state)}${next}</span>`;
      } catch (e) { document.getElementById("review-result").textContent = e.message; }
    };
  });
}

// ---------------------------------------------------------------- M5: case page (Overview · Documents · Form)
// URL: #case/<case id>/<tab>. Values are decrypted by the server for reviewer/admin only, and every
// view is audited there. Document text is never shown here; files open through /api/documents/<id>/file.
const DOC_STATUS = { received: "ok", failed: "bad", needs_human: "sim", missing: "tpl" };
const CHECK_PILL = { pass: "ok", fail: "bad", needs_human: "sim" };
const FIELD_PILL = { verified: "ok", confirmed: "ok", corrected: "ai", needs_review: "sim", needs_info: "bad" };
const FIELD_LABEL = { verified: "verified", confirmed: "confirmed by reviewer", corrected: "corrected by reviewer",
  needs_review: "needs review", needs_info: "needs info (blank)" };
const DOC_LABEL = { passport: "Passport", offer_letter: "Offer letter", qualifications: "Qualifications", photo: "Photo" };

function caseRoute() {
  const [, caseId, tab] = (location.hash || "").slice(1).split("/");
  return { caseId: caseId || "", tab: tab || "documents" };
}

async function renderCase() {
  const { caseId, tab } = caseRoute();
  page.innerHTML = `<div class="card"><h1>Case: documents &amp; form <span class="pill sim">SAMPLE / SYNTHETIC</span></h1>
    <div class="toolbar"><label>Case <select id="case-pick"><option value="">Choose a case…</option></select></label>
    <span id="case-tabs"></span></div><div id="case-msg" class="muted"></div></div><div id="case-body"></div>`;
  let list;
  try { list = await (await api("/api/cases")).json(); } catch (e) { document.getElementById("case-msg").textContent = e.message; return; }
  const pick = document.getElementById("case-pick");
  pick.innerHTML += list.map((c) => `<option value="${esc(c.id)}" ${c.id === caseId ? "selected" : ""}>${esc(c.id)} · ${esc(c.company)} · ${esc(c.state)}</option>`).join("");
  pick.onchange = () => { location.hash = `#case/${pick.value}/${tab}`; };
  if (!caseId) { document.getElementById("case-body").innerHTML = '<div class="card muted">Pick a case. Documents are collected after a reviewer approves the qualification.</div>'; return; }
  document.getElementById("case-tabs").innerHTML = ["overview", "documents", "form"].map((t) =>
    `<a class="tab ${t === tab ? "active" : ""}" href="#case/${esc(caseId)}/${t}">${t[0].toUpperCase() + t.slice(1)}</a>`).join(" ");
  const c = list.find((x) => x.id === caseId) || {};
  try {
    if (tab === "form") { await renderFormTab(caseId); }
    else if (tab === "overview") { await renderOverviewTab(c); }
    else { await renderDocumentsTab(caseId, c); }
  } catch (e) { document.getElementById("case-body").innerHTML = `<div class="card">${esc(e.message)}</div>`; }
}

async function renderOverviewTab(c) {
  const b = await (await api(`/api/cases/${c.id}/booking`)).json();
  const call = b.call;
  const slots = b.slots.map((x, n) => `<li>${esc(x.label)} ${b.gate.length ? "" : `<button type="button" class="secondary" data-book="${esc(x.slot)}">Book this slot</button>`}</li>`).join("");
  const requests = b.open_requests.map((r) => `<li>${esc(r.request)} <span class="muted">(asked by ${esc(r.requested_by)})</span>
      <button type="button" class="secondary" data-received="${r.id}">Record as received</button></li>`).join("");
  document.getElementById("case-body").innerHTML = `<div class="card"><h2>${esc(c.company)}</h2>
    <p>Case <strong>${esc(c.id)}</strong> · state <span class="pill tpl">${esc(c.state)}</span> · lead ${esc(c.lead_id)}
      · <a href="#tracker/${esc(c.id)}">open the tracker</a></p></div>
    <div class="card"><h2>Officer call <span class="pill sim">SIMULATION</span></h2>
      ${call ? `<p><span class="pill ok">booked</span> ${esc(call.id)} · ${esc(call.slot)} · <a href="${esc(call.link)}">${esc(call.link)}</a> (sandbox placeholder)</p>` : ""}
      ${b.gate.length && !call ? `<p>Booking is not possible yet:</p><ul>${b.gate.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
      ${slots ? `<p>Offered slots (${esc(b.timezone)}):</p><ol>${slots}</ol>
        <button type="button" class="secondary" id="sim-slot">Simulate: employer picks slot 1</button>` : ""}
      ${requests ? `<h3>The officer asked for</h3><ul>${requests}</ul>` : ""}</div>`;
  const msg = (t) => { document.getElementById("case-msg").textContent = t; };
  const run = async (fn) => { try { await fn(); await renderCase(); } catch (e) { msg(e.message); } };
  document.querySelectorAll("[data-book]").forEach((x) => { x.onclick = () => run(() => api(`/api/cases/${c.id}/booking`, { slot: x.dataset.book })); });
  const sim = document.getElementById("sim-slot");
  if (sim) { sim.onclick = () => run(() => api(`/api/simulator/${c.lead_id}/choose-slot`, { n: 1 })); }
  document.querySelectorAll("[data-received]").forEach((x) => {
    x.onclick = () => { const note = prompt("What was received? (required, audited)"); if (note) { run(() => api(`/api/cases/${c.id}/officer-requests/${x.dataset.received}/received`, { note })); } };
  });
}

function checksHtml(doc) {
  return doc.checks.map((ch) => {
    const res = ch.resolved || ch.result;
    const resolved = ch.resolved ? ` <span class="muted">(resolved by ${esc(ch.resolved_by)}: ${esc(ch.note)})</span>` : "";
    const actions = ch.result === "needs_human" && !ch.resolved
      ? ` <button type="button" class="secondary" data-resolve="pass" data-check="${esc(ch.check)}" data-doc="${esc(doc.id)}">Accept</button>
         <button type="button" class="secondary warn" data-resolve="fail" data-check="${esc(ch.check)}" data-doc="${esc(doc.id)}">Reject</button>` : "";
    return `<li><span class="pill ${CHECK_PILL[res]}">${esc(res.replace("_", " "))}</span> <strong>${esc(ch.check.replace(/_/g, " "))}</strong>: ${esc(ch.reason)}${resolved}${actions}</li>`;
  }).join("");
}

async function renderDocumentsTab(caseId, c) {
  const data = await (await api(`/api/cases/${caseId}/documents`)).json();
  const cl = data.checklist;
  const types = Object.keys(DOC_LABEL);
  const rows = cl.workers.map((w) => {
    const cells = w.items.map((i) => `<td><span class="pill ${DOC_STATUS[i.status]}">${esc(i.status.replace("_", " "))}</span></td>`).join("");
    const cons = w.consistency;
    const cr = cons ? (cons.resolved || cons.result) : null;
    const consCell = cons ? `<span class="pill ${CHECK_PILL[cr]}">${esc(cr.replace("_", " "))}</span>
        <div class="muted">${esc(cons.reason)}</div>${cons.result === "needs_human" && !cons.resolved
          ? `<button type="button" class="secondary" data-resolve="pass" data-check="consistency" data-worker="${esc(w.worker_id)}">Accept</button>
             <button type="button" class="secondary warn" data-resolve="fail" data-check="consistency" data-worker="${esc(w.worker_id)}">Reject</button>` : ""}`
      : '<span class="muted">waiting for documents</span>';
    return `<tr><td>${esc(w.worker)}<div class="muted mono">${esc(w.worker_id)}</div></td>${cells}<td>${consCell}</td></tr>`;
  }).join("");
  const docs = data.documents.map((d) => `<div class="review-item"><h3>${esc(d.id)} · ${esc(DOC_LABEL[d.doc_type])} · ${esc(d.worker_id)}
      <span class="pill ${CHECK_PILL[d.status]}">${esc(d.status.replace("_", " "))}</span></h3>
      <p class="muted">${esc(d.filename)} · ${esc(d.mime)} · ${esc(d.size_bytes)} bytes · SHA-256 <span class="mono">${esc((d.sha256 || "").slice(0, 16))}…</span>
      · stored encrypted${d.preview ? ` · passport no. ${esc(d.preview)}` : ""} · from ${esc(d.uploaded_by)}</p>
      <ul class="reasons">${checksHtml(d)}</ul>
      <a class="btn secondary" href="/api/documents/${esc(d.id)}/file" target="_blank" rel="noopener" title="Decrypts the file; the view is recorded in the audit log">View file (audited)</a></div>`).join("")
    || '<p class="muted">No documents yet.</p>';
  const lead = c.lead_id || "";
  document.getElementById("case-body").innerHTML = `
    <div class="card"><h2>Checklist</h2>
      <p>${cl.complete ? '<span class="pill ok">complete: every document passed</span>' : `<span class="pill sim">${cl.problems.length} open item(s)</span>`}
      · case state <strong>${esc(data.case.state)}</strong>${data.case.flags.length ? ` · flags: ${esc(data.case.flags.join(", "))}` : ""}</p>
      <table><thead><tr><th>Worker</th>${types.map((t) => `<th>${DOC_LABEL[t]}</th>`).join("")}<th>Name / date of birth match</th></tr></thead><tbody>${rows}</tbody></table>
      <div class="toolbar">
        <button type="button" class="secondary" id="sim-docs" title="The fictional employer sends its workers' SAMPLE documents">Simulate: employer sends documents</button>
        <button type="button" class="secondary" id="sim-fixed" title="Renewed passport, missing photo, corrected offer letter">Simulate: employer sends corrections</button>
      </div></div>
    <div class="card"><h2>Request email</h2>
      ${data.request_preview.length ? `<p>These items would be requested (written by the checks in code):</p><ul>${data.request_preview.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        <button type="button" id="send-request">Send request email</button> <span class="muted">Goes through the outbox: opt-outs and holds are checked first.</span>`
        : '<p class="muted">Nothing to request.</p>'}</div>
    <div class="card"><h2>Upload a document</h2>
      <form id="upload" class="toolbar"><select name="worker_id">${cl.workers.map((w) => `<option value="${esc(w.worker_id)}">${esc(w.worker)}</option>`).join("")}</select>
      <select name="doc_type">${types.map((t) => `<option value="${t}">${DOC_LABEL[t]}</option>`).join("")}</select>
      <input type="file" name="file" required> <button type="submit">Upload</button></form>
      <p class="muted">Encrypted before it is stored. Its text is screened for instructions before anything reads it.</p></div>
    <div class="card"><h2>Documents and checks</h2>${docs}</div>`;
  const msg = (t) => { document.getElementById("case-msg").textContent = t; };
  const run = async (fn) => { try { await fn(); await renderCase(); } catch (e) { msg(e.message); } };
  document.getElementById("sim-docs").onclick = () => run(() => api(`/api/simulator/${lead}/documents`, {}));
  document.getElementById("sim-fixed").onclick = () => run(() => api(`/api/simulator/${lead}/documents?fixed=true`, {}));
  const send = document.getElementById("send-request");
  if (send) { send.onclick = () => run(async () => { const r = await (await api(`/api/cases/${caseId}/documents/request`, {})).json(); msg(r.sent ? "Request email sent (see Mail catcher)." : `Not sent: ${r.reason || "blocked (opt-out or hold)"}`); }); }
  document.getElementById("upload").onsubmit = (ev) => {
    ev.preventDefault();
    run(async () => {
      const res = await fetch(`/api/cases/${caseId}/documents`, { method: "POST", body: new FormData(ev.target) });
      if (!res.ok) { throw new Error((await res.json()).detail || `Upload failed (${res.status})`); }
    });
  };
  document.querySelectorAll("[data-resolve]").forEach((b) => {
    b.onclick = () => {
      const note = prompt(`${b.dataset.resolve === "pass" ? "Accept" : "Reject"} this check. Note for the audit log (required):`);
      if (!note) { return; }
      run(() => api(`/api/cases/${caseId}/documents/resolve`, { check: b.dataset.check, result: b.dataset.resolve, note,
        document_id: b.dataset.doc || null, worker_id: b.dataset.worker || null }));
    };
  });
}

async function renderFormTab(caseId) {
  const form = await (await api(`/api/cases/${caseId}/form`)).json();
  const byWorker = {};
  form.fields.forEach((f) => { (byWorker[f.worker_id] = byWorker[f.worker_id] || []).push(f); });
  const blocks = Object.values(byWorker).map((fields) => `<div class="card"><h2>${esc(fields[0].worker)} <span class="muted mono">${esc(fields[0].worker_id)}</span></h2>
    <table><thead><tr><th>Field</th><th>Value</th><th>Status</th><th>Source</th><th>Confidence</th><th></th></tr></thead><tbody>
    ${fields.map((f) => `<tr><td>${esc(f.label)}${f.required ? " *" : ""}</td>
      <td>${f.value === null ? '<span class="muted">(blank: never guessed)</span>' : esc(f.value)}</td>
      <td><span class="pill ${FIELD_PILL[f.status] || "tpl"}">${esc(FIELD_LABEL[f.status] || f.status)}</span>${f.why ? `<div class="muted">${esc(f.why)}</div>` : ""}</td>
      <td class="muted">${esc(f.source || "")}</td>
      <td>${f.confidence === null ? "" : `<span class="pill ${f.confidence >= 0.8 ? "tpl" : "sim"}">${esc(f.confidence)}</span>`}</td>
      <td>${f.value !== null && !["confirmed", "corrected"].includes(f.status) ? `<button type="button" class="secondary" data-field="${esc(f.field)}" data-worker="${esc(f.worker_id)}" data-act="confirm">Confirm</button>` : ""}
        <button type="button" class="secondary" data-field="${esc(f.field)}" data-worker="${esc(f.worker_id)}" data-act="correct">Correct</button></td></tr>`).join("")}
    </tbody></table></div>`).join("");
  document.getElementById("case-body").innerHTML = `<div class="card"><h2>${esc(form.title)}</h2>
      <p class="muted">Filled only from checked documents and verified case facts. A blank field is never guessed: it is
      asked for. Low-confidence and AI-extracted values wait for your confirmation. * = required.</p>
      ${form.blockers.length ? `<p><span class="pill sim">${form.blockers.length} field(s) block completion</span></p>
        <ul>${form.blockers.slice(0, 12).map((b) => `<li>${esc(b)}</li>`).join("")}${form.blockers.length > 12 ? "<li>…</li>" : ""}</ul>`
        : '<p><span class="pill ok">every required field is filled and verified or confirmed</span></p>'}
      <button type="button" id="form-complete" ${form.blockers.length || form.state !== "documents_checked" ? "disabled" : ""}>Mark form complete</button>
      <span class="muted">case state ${esc(form.state)}</span>
      ${form.state === "form_filled" ? '<p><span class="pill sim">waiting for the whole-form sign-off</span> on the <a href="#review">Review page</a> (Approve form). Nothing goes to the officer before that.</p>' : ""}</div>${blocks || '<div class="card muted">No form yet.</div>'}`;
  const msg = (t) => { document.getElementById("case-msg").textContent = t; };
  document.getElementById("form-complete").onclick = async () => {
    try { await api(`/api/cases/${caseId}/form/complete`, {}); await renderCase(); } catch (e) { msg(e.message); }
  };
  document.querySelectorAll("[data-act]").forEach((b) => {
    b.onclick = async () => {
      const body = { worker_id: b.dataset.worker, field: b.dataset.field, action: b.dataset.act, note: "" };
      if (body.action === "correct") {
        body.value = prompt("Correct value (as shown on the document):");
        if (!body.value) { return; }
        body.note = prompt("Where does this value come from? (required, recorded in the audit log)") || "";
        if (!body.note) { return; }
      }
      try { await api(`/api/cases/${caseId}/form/fields`, body); await renderCase(); } catch (e) { msg(e.message); }
    };
  });
}

// ---------------------------------------------------------------- M6: officer (SIMULATION), tracker, guided demo
async function renderOfficer() {
  const [, caseId] = (location.hash || "").slice(1).split("/");
  page.innerHTML = `<div class="card"><h1>Officer simulation <span class="pill sim">SIMULATION</span></h1>
    <p class="muted">MOCK-VO-001 "Test Officer" (fictional). Read-only: the approved case summary and the signed-off form.
    No document files. Record the outcome of the call below.</p><div id="off-list">Loading…</div><div id="off-msg" class="muted"></div></div>
    <div id="off-case"></div>`;
  let list;
  try { list = await (await api("/api/officer/cases")).json(); } catch (e) { document.getElementById("off-list").textContent = e.message; return; }
  document.getElementById("off-list").innerHTML = list.length ? `<ul>${list.map((c) => `<li><a href="#officer/${esc(c.id)}">${esc(c.id)}</a> · ${esc(c.company)} · ${esc(c.state)}</li>`).join("")}</ul>`
    : "<p>No signed-off cases yet.</p>";
  if (!caseId) { return; }
  let v;
  try { v = await (await api(`/api/officer/cases/${caseId}`)).json(); } catch (e) { document.getElementById("off-msg").textContent = e.message; return; }
  const call = v.calls.find((x) => x.status === "booked");
  const rows = v.form.map((f) => `<tr><td>${esc(f.worker)}</td><td>${esc(f.label)}</td><td>${esc(f.value ?? "")}</td><td class="muted">${esc(f.source || "")}</td></tr>`).join("");
  document.getElementById("off-case").innerHTML = `<div class="card"><h2>${esc(v.company)} · ${esc(v.case_id)}</h2>
      <p>State <strong>${esc(v.state)}</strong> · qualification ${esc(v.qualification?.score)}/100 (${esc(v.qualification?.outcome)}),
      approved by ${esc(v.qualification_approval?.by)} · form signed off by <strong>${esc(v.form_signoff?.by ?? "not yet")}</strong> ${esc(v.form_signoff?.at ?? "")}</p>
      ${v.calls.map((x) => `<p>Call ${esc(x.id)} · ${esc(x.label)} · ${esc(x.status)}${x.decision ? ` (${esc(x.decision)})` : ""} · <a href="${esc(x.link)}">${esc(x.link)}</a></p>`).join("")}
      ${call ? `<h3>Record the outcome of the call</h3><form id="outcome" class="toolbar">
        <select name="outcome"><option value="completed">Completed</option><option value="needs_more_info">Needs more information</option><option value="no_show">No-show</option></select>
        <select name="decision"><option value="">(decision, for completed)</option><option value="approve">Approve (SIMULATION)</option><option value="reject">Reject (SIMULATION)</option></select>
        <input name="request" size="40" placeholder="What is needed (for more information)">
        <input name="note" size="30" placeholder="Note (audit log)"> <button type="submit">Record</button></form>` : ""}</div>
    <div class="card"><h2>Signed-off form (read-only)</h2><table><thead><tr><th>Worker</th><th>Field</th><th>Value</th><th>Source</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  const form = document.getElementById("outcome");
  if (form) {
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const f = Object.fromEntries(new FormData(form));
      try { await api(`/api/officer/cases/${caseId}/outcome`, { outcome: f.outcome, decision: f.decision || null, request: f.request || null, note: f.note });
        await renderOfficer(); } catch (e) { document.getElementById("off-msg").textContent = e.message; }
    };
  }
}

const WHO_PILL = { code: "tpl", AI: "ai", person: "ok", employer: "sim" };

async function renderTracker() {
  const [, caseId] = (location.hash || "").slice(1).split("/");
  page.innerHTML = `<div class="card"><h1>Case tracker</h1>
    <p class="muted">One timeline per case, built only from the hash-chained audit log: when, who (code / AI / person / employer),
    what happened, and where the evidence is.</p>
    <div class="toolbar"><label>Case <select id="trk-pick"><option value="">Choose a case…</option></select></label>
      <button type="button" id="trk-verify" class="secondary">Check the hash chain</button>
      ${caseId ? `<a class="btn secondary" href="/api/cases/${esc(caseId)}/audit.csv">Export this case (CSV)</a>` : ""}
      <a class="btn secondary" href="/api/audit/export.csv">Export full log (CSV, admin)</a><span id="trk-verify-result"></span></div></div>
    <div id="trk-body"></div>`;
  document.getElementById("trk-verify").onclick = async () => {
    const out = document.getElementById("trk-verify-result");
    try { const r = await (await api("/api/audit/verify")).json();
      out.innerHTML = r.valid ? ` <span class="pill ok">chain intact: ${r.entries} entries</span>` : ` <span class="pill bad">broken at entry ${r.broken_at_id}</span>`;
    } catch (e) { out.textContent = e.message; }
  };
  let list;
  try { list = await (await api("/api/cases")).json(); } catch (e) { document.getElementById("trk-body").textContent = e.message; return; }
  const pick = document.getElementById("trk-pick");
  pick.innerHTML += list.map((c) => `<option value="${esc(c.id)}" ${c.id === caseId ? "selected" : ""}>${esc(c.id)} · ${esc(c.company)} · ${esc(c.state)}</option>`).join("");
  pick.onchange = () => { location.hash = `#tracker/${pick.value}`; };
  if (!caseId) { return; }
  const t = await (await api(`/api/cases/${caseId}/timeline`)).json();
  document.getElementById("trk-body").innerHTML = `<div class="card"><h2>${esc(t.company)} · ${esc(caseId)} · <span class="pill tpl">${esc(t.state)}</span></h2>
    <p>Reached: ${t.phases_reached.map((p) => `<span class="pill ok">${esc(p)}</span>`).join(" → ")}</p>
    <p class="muted">Steps by code ${t.by_who.code} · AI ${t.by_who.AI} · person ${t.by_who.person} · employer ${t.by_who.employer}</p>
    <table><thead><tr><th>#</th><th>Time (UTC)</th><th>Phase</th><th>Who</th><th>What happened</th><th>Evidence</th></tr></thead><tbody>
    ${t.steps.map((s) => `<tr><td class="mono">${s.id}</td><td class="mono">${esc(s.time)}</td><td>${esc(s.phase)}</td>
      <td><span class="pill ${WHO_PILL[s.who.split(" ")[0]] || "tpl"}">${esc(s.who)}</span><div class="muted mono">${esc(s.actor)}</div></td>
      <td>${esc(s.what)}</td><td><a href="${esc(s.evidence)}">open</a> <span class="muted mono">#${esc(s.hash)}</span></td></tr>`).join("")}
    </tbody></table></div>`;
}

async function renderDemo() {
  page.innerHTML = `<div class="card"><h1>Guided demo: Example Corp, discovery to officer call</h1>
    <p class="muted">For recording the video. <strong>Start</strong> resets the sandbox (like Reset demo data) and runs the
    automatic steps. It stops at every human step: you click Approve yourself (Review page), then log in as
    <strong>officer</strong> to record the call. <strong>Run to the next human step</strong> continues after each one.</p>
    <div class="toolbar"><button type="button" id="demo-start">Start guided demo (reset)</button>
      <button type="button" class="secondary" id="demo-next">Run to the next human step</button></div>
    <div id="demo-msg" class="muted"></div><div id="demo-steps">Loading…</div></div>`;
  const show = (st) => {
    document.getElementById("demo-steps").innerHTML = `<ol>${st.steps.map((s) => `<li>
      <span class="pill ${s.done ? "ok" : s.id === st.current ? "sim" : "tpl"}">${s.done ? "done" : s.id === st.current ? (s.human ? "your turn" : "next") : "to do"}</span>
      <span class="pill ${s.human ? "ok" : "tpl"}">${esc(s.by)}</span> ${esc(s.what)}
      ${s.human && s.id === st.current && s.where ? ` → <a href="${esc(s.where)}">go there</a>` : ""}</li>`).join("")}</ol>
      <p>Case ${esc(st.case_id)} · state <strong>${esc(st.state ?? "not started")}</strong>${st.finished ? ' · <span class="pill ok">finished</span>' : ""}
      · <a href="${esc(st.tracker)}">open the tracker</a></p>`;
  };
  const msg = (t) => { document.getElementById("demo-msg").textContent = t; };
  try { show(await (await api("/api/admin/demo")).json()); } catch (e) { msg(e.message); }
  document.getElementById("demo-start").onclick = async () => {
    if (prompt("This resets all demo data. Type RESET to start.") !== "RESET") { return; }
    try { const st = await (await api("/api/admin/demo/start", { confirm: "RESET" })).json(); show(st); msg(`Ran: ${st.ran.join(", ") || "nothing"}`); } catch (e) { msg(e.message); }
  };
  document.getElementById("demo-next").onclick = async () => {
    try { const st = await (await api("/api/admin/demo/next", {})).json(); show(st);
      msg(st.ran.length ? `Ran: ${st.ran.join(", ")}` : "Waiting for a person: do the highlighted step first."); } catch (e) { msg(e.message); }
  };
}

async function resetDemo() {
  const word = prompt(
    "Reset demo data?\n\nThis deletes all leads, cases, emails, opt-outs and client memory, then reseeds the sandbox.\n" +
    "The current audit log is archived to a CSV file first, and the reset is recorded in the new log.\n" +
    "Demo users and your sign-in are kept.\n\nType RESET to confirm:");
  if (word === null) { return; }
  try {
    const r = await (await api("/api/admin/demo-reset", { confirm: word.trim() })).json();
    alert(`Demo data reset.\nOld audit log archived as ${r.archived_audit_to} (chain was ${r.previous_chain.valid ? "valid" : "BROKEN"}).`);
    location.hash = "#leads";
    route();
  } catch (e) {
    alert(word.trim() === "RESET" ? `Reset failed: ${e.message}` : "Not reset: you must type RESET exactly.");
  }
}

function route() {
  const id = (location.hash || "#leads").slice(1).split("/")[0];
  const mine = PAGES.filter((x) => !x.roles || x.roles.includes(me.role));
  const p = mine.find((x) => x.id === id) || mine[0];
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.id === p.id));
  if (p.render) { p.render(); } else { renderPlaceholder(p); }
}

async function start() {
  me = await (await api("/api/me")).json();
  const sim = me.simulation ? ' <span class="pill sim">SIMULATION</span>' : "";
  document.getElementById("who").innerHTML = `${esc(me.display_name)} · ${esc(me.role)}${sim}`;
  document.getElementById("nav").innerHTML = PAGES.filter((p) => !p.roles || p.roles.includes(me.role)).map((p) => `<a href="#${p.id}" data-id="${p.id}">${esc(p.title)}</a>`).join("");
  if (me.role === "admin") {
    const reset = document.getElementById("reset");
    reset.hidden = false;
    reset.onclick = resetDemo;
  }
  document.getElementById("logout").onclick = async () => {
    await fetch("/api/auth/logout", { method: "POST" });
    location.href = "/login";
  };
  window.addEventListener("hashchange", route);
  route();
}

start().catch(() => {});
