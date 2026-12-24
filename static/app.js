// UI shell: one page, switched by the URL hash (#audit, #mail, ...). Plain JavaScript, no build step.
// The server enforces roles on every API call; this file only decides what to show.

const PAGES = [
  { id: "leads", title: "Leads", render: renderLeads },
  { id: "case", title: "Case detail", milestone: "M6", text: "One case's timeline, current state and audit entries." },
  { id: "mail", title: "Mail catcher", render: renderMail },
  { id: "simulator", title: "Employer simulator", render: renderSimulator },
  { id: "review", title: "Reviewer dashboard", milestone: "M4", text: "Approve, reject or edit qualified leads and tough cases." },
  { id: "documents", title: "Documents", milestone: "M5", text: "Upload SAMPLE documents, checklist status, expired and missing flags." },
  { id: "form", title: "Form view", milestone: "M5", text: "Visa form fields with source document, confidence and flags." },
  { id: "officer", title: "Officer simulation", milestone: "M6", text: "SIMULATION: approve, reject or ask for more information." },
  { id: "audit", title: "Audit log", render: renderAudit },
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
        return `<tr${skipped ? ' class="dim"' : ""}><td>${l.rank}</td>
          <td><details><summary><strong>${l.score}</strong></summary><ul class="reasons">${reasons}</ul></details></td>
          <td>${esc(l.full_name)}<br><span class="muted">${esc(l.email)}</span></td>
          <td>${esc(l.company)}<br><span class="muted">client ${esc(l.employer_id)}</span></td>
          <td>${state}${flags}</td><td>${l.follow_ups_sent ?? 0} / 2</td>
          <td>${send} ${stop}</td></tr>`;
      }).join("") || '<tr><td colspan="7">No leads yet. Click "Import leads".</td></tr>';
      tbody.querySelectorAll("[data-send]").forEach((b) => { b.onclick = () => act(`/api/leads/${b.dataset.send}/outreach`, {}); });
      tbody.querySelectorAll("[data-override]").forEach((b) => {
        b.onclick = () => {
          const ok = confirm(`This lead is low priority (score ${b.dataset.score} < 30).\n\nSend the outreach email anyway? The override is recorded in the audit log under your name.`);
          if (ok) { act(`/api/leads/${b.dataset.override}/outreach`, { override: true }); }
        };
      });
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
          await loadLead(`${outcome} · state ${esc(r.state)} · reply sent: ${r.reply_sent ? "yes" : "no"}${answers ? ` · answers: ${esc(answers)}` : ""}${by}`);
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
  const id = (location.hash || "#leads").slice(1);
  const p = PAGES.find((x) => x.id === id) || PAGES[0];
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.id === p.id));
  if (p.render) { p.render(); } else { renderPlaceholder(p); }
}

async function start() {
  me = await (await api("/api/me")).json();
  const sim = me.simulation ? ' <span class="pill sim">SIMULATION</span>' : "";
  document.getElementById("who").innerHTML = `${esc(me.display_name)} · ${esc(me.role)}${sim}`;
  document.getElementById("nav").innerHTML = PAGES.map((p) => `<a href="#${p.id}" data-id="${p.id}">${esc(p.title)}</a>`).join("");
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
