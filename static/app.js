// UI shell: one page, switched by the URL hash (#leads, #case/<id>/form, ...). Plain JavaScript, no build step.
// The server enforces roles on every API call; this file only decides what to show.
//
// UI clarity pass (D53), the same rules on every page:
//   colour  green = pass/verified/done · amber = needs a person · red = fail/declined · grey = information
//   who     Code = grey · AI = purple · Person = blue · Employer (simulated) = grey dashed
//   action  one filled (primary) button per card for the next action; other actions are quieter
//   text    one plain-English sentence per entry; raw JSON only under "Technical detail"

// Navigation: the case journey first, then the sandbox tools in their own group on the right.
// roles: who sees the page in the menu (the server still checks every call). The officer sees only the
// officer page (least privilege, D47); only the reviewer can decide (D51), admin reads.
const STAFF_ROLES = ["reviewer", "admin"];
const PAGES = [
  { id: "leads", title: "Leads", render: renderLeads, roles: STAFF_ROLES, group: "journey" },
  { id: "mail", title: "Mail", render: renderMail, roles: STAFF_ROLES, group: "journey" },
  { id: "review", title: "Review", render: renderReview, roles: STAFF_ROLES, group: "journey" },
  { id: "case", title: "Case", render: renderCase, roles: STAFF_ROLES, group: "journey" },
  { id: "tracker", title: "Tracker", render: renderTracker, roles: STAFF_ROLES, group: "journey" },
  { id: "simulator", title: "Employer simulator", render: renderSimulator, roles: STAFF_ROLES, group: "tools" },
  { id: "officer", title: "Officer simulation", render: renderOfficer, roles: ["officer", "admin"], group: "tools" },
  { id: "audit", title: "Audit log", render: renderAudit, roles: STAFF_ROLES, group: "tools" },
  { id: "demo", title: "Guided demo", render: renderDemo, roles: ["admin"], group: "tools" },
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
  let detail = "";
  if (!res.ok) {
    try { detail = (await res.json()).detail; } catch (e) { /* not JSON */ }
  }
  if (res.status === 403) { throw new Error(typeof detail === "string" && detail ? detail : "Your role cannot do this."); }
  if (!res.ok) { throw new Error(typeof detail === "string" && detail ? detail : `Request failed (${res.status})`); }
  return res;
}

const pill = (cls, text, title) => `<span class="pill ${cls}"${title ? ` title="${esc(title)}"` : ""}>${esc(text)}</span>`;
const tag = (text) => pill("tag", text);
const SIM = tag("SIMULATION");
const notice = (cls, html) => `<div class="notice ${cls}">${html}</div>`;
const tech = (obj, label = "Technical detail") => {
  if (obj === null || obj === undefined || obj === "" || (typeof obj === "object" && !Object.keys(obj).length)) { return ""; }
  let text = obj;
  if (typeof obj === "string") { try { text = JSON.stringify(JSON.parse(obj), null, 2); } catch (e) { text = obj; } }
  else { text = JSON.stringify(obj, null, 2); }
  return `<details class="tech"><summary>${esc(label)}</summary><pre class="json">${esc(text)}</pre></details>`;
};
const time = (ts) => esc(String(ts || "").replace("T", " ").replace(/\+00:00$/, "").slice(0, 19));
const canDecide = () => me && me.role === "reviewer";

// Who made it: Code grey, AI purple, Person blue, employer (simulated) grey dashed.
function whoPill(who) {
  const w = String(who || "");
  if (w.startsWith("AI")) { return pill("src-ai", "AI"); }
  if (w.startsWith("person")) { return pill("src-person", w.replace(/^person \(?/, "Person · ").replace(/\)$/, "")); }
  if (w.startsWith("employer")) { return pill("src-employer", "Employer (simulated)"); }
  return pill("src-code", "Code");
}

// ---------------------------------------------------------------- Provenance (who wrote what)
// Server side: app/writer.py writes every outbound email and records source/model/hashes/parts/steps;
// app/provenance.py serves them. This file only displays them.
const BADGE_CLASS = { ai: "src-ai", template: "src-code", fallback: "src-code", inbound: "src-employer", unknown: "info" };
const PART_LABEL = { ai: "AI-written", template: "Template (code)", faq: "Verified FAQ text (code)", code: "Added by code" };

function badgeHtml(made) {
  const b = (made && made.badge) || { kind: "unknown", text: "Unknown" };
  return pill(BADGE_CLASS[b.kind] || "info", b.text);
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
    const who = s.by === "-" ? '<span class="muted">not run</span>' : String(s.by).includes("AI") ? pill("src-ai", s.by) : pill("src-code", s.by);
    return `<tr><td>${esc(s.step)}</td><td>${who}</td><td>${esc(s.result)}</td></tr>`;
  }).join("");
  const hashes = made.prompt_sha256 || made.output_sha256
    ? `<p class="muted mono">model: ${esc(made.model)}<br>prompt SHA-256: ${esc(made.prompt_sha256 || "-")}<br>AI output SHA-256: ${esc(made.output_sha256 || "- (no output)")}</p>`
    : made.source ? `<p class="muted">No model was called for this message (source: ${esc(made.source)}).</p>` : "";
  return `<details class="how"><summary>${title}</summary>
    <table class="steps"><thead><tr><th>Step</th><th>Code or AI</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table>${hashes}</details>`;
}

const messageHtml = (m) => `${partsHtml(m.made, m.body)}${stepsHtml(m.made)}`;

// ---------------------------------------------------------------- Case progress (shared by Case and Tracker)
const JOURNEY = ["Contacted", "Qualified", "Approved", "Documents", "Form approved", "Call booked", "Call done"];
// state -> [steps done, who acts next, what they must do]
const PROGRESS = {
  lead_imported: [0, "The agent", "send the first outreach email (Leads page)"],
  outreach_sent: [1, "The employer", "reply with their details"],
  follow_up_1: [1, "The employer", "reply with their details"],
  follow_up_2: [1, "The employer", "reply with their details (no more follow-ups will be sent)"],
  conversation: [1, "The employer", "give the remaining facts (or a reviewer clicks Qualify now on Leads)"],
  qualification: [1, "The agent (code)", "finish scoring the case"],
  human_review: [2, "A reviewer", "approve the qualification on the Review page", "#review"],
  documents_requested: [3, "The employer", "send the documents still missing, and a reviewer must decide any check held for a person (Documents tab)", "#case/{id}/documents"],
  documents_checked: [4, "A reviewer", "check the form and mark it complete", "#case/{id}/form"],
  form_filled: [4, "A reviewer", "approve the whole form (Approve form, Review page)", "#review"],
  form_approved: [5, "The employer", "pick one of the 3 offered call slots"],
  call_offered: [5, "The employer", "pick one of the 3 offered call slots"],
  call_missed: [5, "The employer", "pick a new slot: the last call was missed"],
  officer_call_booked: [6, "The officer (SIMULATION)", "hold the call and record the outcome", "#officer/{id}"],
  closed_approved: [7, "", "Finished: the officer (SIMULATION) approved the applications."],
  closed_rejected: [7, "", "Finished: the officer (SIMULATION) did not approve the applications."],
};

function progressHtml(c) {
  const flags = c.flags || [];
  const stopped = c.state === "declined" ? [2, "Declined in code: the reasons were sent to the employer."]
    : (c.state === "outreach_stopped" || c.opted_out) ? [1, "Stopped: the employer opted out. Nothing more is sent."] : null;
  const [done, who, what, href] = PROGRESS[c.state] || [0, "", c.state, ""];
  const n = stopped ? stopped[0] - 1 : done;
  const steps = JOURNEY.map((label, i) => {
    const cls = stopped && i === n ? "stopped" : i < n ? "done" : i === n && !stopped ? "current" : "";
    return `<li class="${cls}"><span class="dot"></span>${esc(label)}</li>`;
  }).join("");
  let next;
  if (stopped) { next = `${pill("bad", c.state === "declined" ? "declined" : "stopped")} ${esc(stopped[1])}`; }
  else if (flags.includes("possible_opt_out")) {
    next = `${pill("warn", "on hold")} <span><strong>Next:</strong> a reviewer must resolve the hold (the reply may be an opt-out) on the <a href="#review">Review page</a>. No email goes out until then.</span>`;
  } else if (!who) { next = `${pill(c.state === "closed_approved" ? "ok" : "bad", "closed")} ${esc(what)} ${SIM}`; }
  else {
    const person = /reviewer|officer/i.test(who);
    const go = href ? ` <a class="btn secondary small" href="${esc(href.replace("{id}", c.id))}">Go there</a>` : "";
    next = `${pill(person ? "warn" : "info", person ? "needs a person" : "waiting")} <span><strong>Next:</strong> ${esc(who)} must ${esc(what)}.</span>${go}`;
  }
  const other = flags.filter((f) => f !== "possible_opt_out").map((f) => pill("bad", f.replace(/_/g, " "))).join(" ");
  return `<ol class="stepper" aria-label="Case progress">${steps}</ol><div class="next">${next} ${other}</div>`;
}

// ---------------------------------------------------------------- Audit log (sandbox tool)
async function renderAudit() {
  page.innerHTML = `<div class="card"><h1>Audit log</h1>
    <p class="lead">Every agent step, email, decision and role action, one sentence each. Each entry is hash-chained to the
    previous one, so a changed or deleted entry is detected.</p>
    <div class="toolbar top"><button id="verify" type="button">Check the hash chain</button>
      ${me.role === "admin" ? '<a class="btn link" href="/api/audit/export.csv">Export CSV</a>' : ""}<span id="verify-result"></span>
      <input id="audit-filter" placeholder="Filter: a case id, a person, or words such as opt-out or approve" style="margin-left:auto"></div>
    <table><thead><tr><th>#</th><th>Time (UTC)</th><th>Who</th><th>What happened</th><th>Case</th></tr></thead>
    <tbody id="rows"><tr><td colspan="5">Loading…</td></tr></tbody></table></div>`;
  document.getElementById("verify").onclick = async () => {
    const out = document.getElementById("verify-result");
    try {
      const r = await (await api("/api/audit/verify")).json();
      out.innerHTML = r.valid ? pill("ok", `Chain intact · ${r.entries} entries`) : pill("bad", `Broken at entry #${r.broken_at_id}`);
    } catch (e) { out.textContent = e.message; }
  };
  try {
    const rows = await (await api("/api/audit?limit=200")).json();
    document.getElementById("rows").innerHTML = rows.map((r) => `<tr><td class="mono">${r.id}</td><td class="nowrap mono">${time(r.ts)}</td>
      <td>${whoPill(r.who)}<div class="muted mono">${esc(r.actor)}</div></td>
      <td>${esc(r.what)}${tech({ action: r.action, detail: r.detail ? (() => { try { return JSON.parse(r.detail); } catch (e) { return r.detail; } })() : null, hash: r.hash })}</td>
      <td>${r.case_id ? `<a href="#case/${esc(r.case_id)}/overview">${esc(r.case_id)}</a>` : ""}</td></tr>`).join("")
      || '<tr><td colspan="5">No entries yet.</td></tr>';
    document.getElementById("audit-filter").oninput = (ev) => {
      const q = ev.target.value.trim().toLowerCase();
      document.querySelectorAll("#rows tr").forEach((tr) => { tr.hidden = q && !tr.textContent.toLowerCase().includes(q); });
    };
  } catch (e) { document.getElementById("rows").innerHTML = `<tr><td colspan="5">${esc(e.message)}</td></tr>`; }
}

// ---------------------------------------------------------------- Mail catcher
async function renderMail() {
  page.innerHTML = `<div class="card"><h1>Mail</h1>
    <p class="lead">Every email the agent "sends" lands here; nothing leaves the sandbox. The badge says who wrote it.
    Open a subject to see each part labelled and how the reply was made.</p>
    <table><thead><tr><th>Time (UTC)</th><th>Direction</th><th>Written by</th><th>To / from</th><th>Subject</th></tr></thead>
    <tbody id="rows"><tr><td colspan="5">Loading…</td></tr></tbody></table></div>`;
  try {
    const rows = await (await api("/api/mail")).json();
    document.getElementById("rows").innerHTML = rows.map((m) => `<tr><td class="nowrap mono">${time(m.created_at)}</td>
      <td>${m.direction === "inbound" ? "from employer" : "to employer"}</td><td>${badgeHtml(m.made)}</td>
      <td>${esc(m.direction === "inbound" ? m.from_addr : m.to_addr)}</td>
      <td><details><summary>${esc(m.subject)}</summary>${messageHtml(m)}</details></td></tr>`).join("")
      || '<tr><td colspan="5">No messages yet. Import leads and run outreach on the Leads page.</td></tr>';
  } catch (e) { document.getElementById("rows").innerHTML = `<tr><td colspan="5">${esc(e.message)}</td></tr>`; }
}

// ---------------------------------------------------------------- Leads
const CLOSED_OK = ["closed_approved"];
const PERSON_STATES = ["human_review", "documents_checked", "form_filled", "officer_call_booked"];

function leadStatePill(l) {
  if (l.opted_out) { return pill("bad", l.status_label); }
  if (l.state === "declined" || l.state === "closed_rejected") { return pill("bad", l.status_label); }
  if (CLOSED_OK.includes(l.state)) { return pill("ok", l.status_label); }
  if ((l.flags || []).includes("possible_opt_out") || PERSON_STATES.includes(l.state)) { return pill("warn", l.status_label); }
  return pill("info", l.status_label);
}

function resultSentence(path, r) {
  if (path.endsWith("/import")) { return `Imported ${r.imported ?? 0} leads${r.duplicates ? ` (${r.duplicates} duplicate skipped)` : ""}.`; }
  if (path.endsWith("/outreach/run")) { return `First emails sent: ${r.sent ?? r.queued ?? 0}${r.skipped_low_score ? ` · ${r.skipped_low_score} low-priority lead(s) skipped` : ""}${r.blocked ? ` · ${r.blocked} blocked (opt-out or hold)` : ""}.`; }
  if (path.endsWith("/follow-ups")) { return r.queued ? `Follow-ups sent: ${r.sent ?? r.queued}.` : "No follow-ups due (a reply came, or two were already sent)."; }
  if (path.endsWith("/qualify")) { return r.score !== undefined ? `Scored ${r.score}/100 (${r.outcome}).` : "Qualification run."; }
  if (path.endsWith("/inbound")) { return r.opt_out ? "Simulated STOP: all outreach to this employer stopped." : "Simulated reply handled."; }
  if (path.endsWith("/outreach")) { return r.queued ? "Outreach email sent." : "Not sent: already contacted, opted out or on hold."; }
  return "Done.";
}

async function renderLeads() {
  page.innerHTML = `<div class="card"><h1>Leads</h1>
    <p class="lead">Mock LinkedIn profiles, de-duplicated and ranked by a priority score (click a score for its reasons).
    Every outreach email says it was written by an AI. At most two follow-ups; an opt-out stops everything.</p>
    <div class="toolbar top" id="lead-actions"></div><div id="result" class="result muted"></div>
    <table><thead><tr><th>Rank</th><th>Score</th><th>Company · contact</th><th>Status</th><th>Follow-ups</th><th></th></tr></thead>
    <tbody id="rows"><tr><td colspan="6">Loading…</td></tr></tbody></table></div>`;

  const say = (t) => { document.getElementById("result").textContent = t; };
  const act = async (path, body) => {
    try { say(resultSentence(path, await (await api(path, body)).json())); await loadRows(); } catch (e) { say(e.message); }
  };

  async function loadRows() {
    const tbody = document.getElementById("rows");
    let rows;
    try { rows = await (await api("/api/leads")).json(); } catch (e) { tbody.innerHTML = `<tr><td colspan="6">${esc(e.message)}</td></tr>`; return; }
    const waiting = rows.some((l) => l.state === "lead_imported" && !l.low_priority && !l.opted_out);
    // One primary action: the next thing to do on this page.
    document.getElementById("lead-actions").innerHTML = !rows.length
      ? '<button id="import" type="button">Import leads</button>'
      : `<button id="outreach" type="button" class="${waiting ? "" : "secondary"}">Run outreach (score ≥ 30)</button>
         <button id="followups" class="secondary" type="button" title="Sends follow-ups as if 3 days had passed">Run follow-ups (+3 days)</button>
         <button id="import" class="link" type="button">Import again</button>`;
    document.getElementById("import").onclick = () => act("/api/leads/import", {});
    const o = document.getElementById("outreach"); if (o) { o.onclick = () => act("/api/outreach/run", {}); }
    const f = document.getElementById("followups"); if (f) { f.onclick = () => act("/api/outreach/follow-ups", { days_ahead: 3 }); }

    tbody.innerHTML = rows.map((l) => {
      const reasons = l.score_reasons.map((c) => `<li>${c.points}/${c.max} · ${esc(c.reason)}</li>`).join("");
      const skipped = l.state === "lead_imported" && l.low_priority && !l.opted_out;
      const cid = esc(l.case_id || l.id.replace("LEAD", "CASE"));
      let main = "";
      if (l.state === "lead_imported" && !l.opted_out && !skipped) {
        main = `<button class="secondary small" type="button" data-send="${esc(l.id)}">Send outreach</button>`;
      } else if (l.state === "conversation" && !l.opted_out) {
        main = `<button class="secondary small" type="button" data-qualify="${cid}" title="Score now with the facts known so far">Qualify now</button>`;
      } else if (l.state !== "lead_imported") {
        main = `<a class="btn secondary small" href="#case/${cid}/overview">Open case</a>`;
      }
      const more = [
        skipped ? `<button class="link" type="button" data-override="${esc(l.id)}" data-score="${l.score}">Send anyway (override)</button>` : "",
        l.state !== "lead_imported" ? `<a class="btn link" href="#tracker/${cid}">Tracker</a>` : "",
        l.opted_out ? "" : `<button class="link danger" type="button" data-stop="${esc(l.id)}" title="Sandbox: the employer replies STOP">Simulate STOP</button>`,
      ].filter(Boolean).join("");
      return `<tr${skipped ? ' class="dim"' : ""}><td>${l.rank}</td>
        <td><details><summary><strong>${l.score}</strong></summary><ul class="reasons">${reasons}</ul></details></td>
        <td><strong>${esc(l.company)}</strong><br><span class="muted">${esc(l.full_name)} · ${esc(l.email)}</span></td>
        <td>${leadStatePill(l)}${(l.flags || []).filter((x) => x !== "possible_opt_out").map((x) => ` ${pill("bad", x.replace(/_/g, " "))}`).join("")}</td>
        <td>${l.follow_ups_sent ?? 0} / 2</td>
        <td>${main} ${more ? `<details><summary class="muted">More</summary>${more}</details>` : ""}</td></tr>`;
    }).join("") || '<tr><td colspan="6">No leads yet. Click "Import leads".</td></tr>';
    tbody.querySelectorAll("[data-send]").forEach((b) => { b.onclick = () => act(`/api/leads/${b.dataset.send}/outreach`, {}); });
    tbody.querySelectorAll("[data-override]").forEach((b) => {
      b.onclick = () => {
        const ok = confirm(`This lead is low priority (score ${b.dataset.score} < 30).\n\nSend the outreach email anyway? The override is recorded in the audit log under your name.`);
        if (ok) { act(`/api/leads/${b.dataset.override}/outreach`, { override: true }); }
      };
    });
    tbody.querySelectorAll("[data-qualify]").forEach((b) => { b.onclick = () => act(`/api/cases/${b.dataset.qualify}/qualify`, {}); });
    tbody.querySelectorAll("[data-stop]").forEach((b) => { b.onclick = () => act(`/api/leads/${b.dataset.stop}/inbound`, { body: "STOP" }); });
  }
  await loadRows();
}

// ---------------------------------------------------------------- Employer simulator (sandbox tool)
let simLead = "";

async function renderSimulator() {
  page.innerHTML = `<div class="card"><h1>Employer simulator ${tag("SANDBOX TOOL")}</h1>
    <p class="lead">Reply as a lead's (fictional) HR contact. Every message goes through the same pipeline as a real reply;
    the agent's answer appears in the thread and in Mail.</p>
    <div class="toolbar top"><label>Lead <select id="sim-lead"><option value="">Loading…</option></select></label></div>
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
  select.innerHTML = contacted.map((l) => `<option value="${esc(l.id)}"${l.id === simLead ? " selected" : ""}>${esc(l.company)} (${esc(l.id)})</option>`).join("");
  select.onchange = () => { simLead = select.value; loadLead(); };

  async function loadLead(last) {
    const box = document.getElementById("sim-body");
    try {
      const v = await (await api(`/api/simulator/${simLead}`)).json();
      const lead = (await (await api("/api/leads")).json()).find((l) => l.id === simLead) || {};
      // One line per message; only the latest is open (the full parts stay one click away).
      const thread = v.thread.map((m, i) => `<details class="msg ${m.direction}"${i === v.thread.length - 1 ? " open" : ""}>
        <summary>${m.direction === "inbound" ? "<strong>Employer (simulated)</strong>" : "<strong>Agent</strong>"} · <span class="muted">${time(m.created_at)}</span> · ${esc(m.subject)} ${badgeHtml(m.made)}</summary>
        ${messageHtml(m)}</details>`).join("") || '<p class="muted">No messages yet.</p>';
      box.innerHTML = `<p><strong>${esc(v.company)}</strong> · ${esc(v.contact)} · behaviour ${pill("info", v.behaviour)} · ${leadStatePill(lead)}</p>
        <p class="muted">Test purpose: ${esc(v.test_purpose)}</p>
        ${last ? `<div class="result-box">${last}</div>` : ""}
        <div class="toolbar top"><button type="button" id="sim-script">Send next scripted reply</button>
          <span class="muted">“${esc(v.next_scripted_reply)}”</span></div>
        <details><summary>Other test messages (guarantee, injection, opt-out, custom)</summary>
          <div class="toolbar"><button type="button" class="secondary" id="sim-guarantee">Ask for a guarantee</button>
            <button type="button" class="secondary" id="sim-injection">Send injection test</button></div>
          <div class="toolbar"><select id="sim-optout">${v.opt_out_examples.map((t) => `<option>${esc(t)}</option>`).join("")}</select>
            <button type="button" class="secondary" id="sim-optout-send">Send this opt-out</button></div>
          <div class="toolbar"><input id="sim-text" placeholder="Custom reply as the employer…">
            <button type="button" class="secondary" id="sim-custom">Send custom reply</button></div></details>
        <h2 style="margin-top:16px">Thread</h2>${thread}`;
      const send = async (action, text) => {
        try {
          const r = await (await api(`/api/simulator/${simLead}/reply`, { action, text })).json();
          const outcome = r.opt_out ? pill("bad", "opt-out: all outreach stopped")
            : r.on_hold ? pill("warn", "possible opt-out: on hold for the reviewer")
            : r.injection ? pill("bad", "instructions ignored and flagged") : pill("ok", "handled");
          const q = r.qualification ? ` Qualification: ${r.qualification.score}/100, ${esc(r.qualification.outcome)}${r.qualification.paused_for_review ? " (waiting for the reviewer)" : ""}.` : "";
          await loadLead(`${outcome} ${r.reply_sent ? "The agent replied." : "No reply was sent."}${q}`);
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

// ---------------------------------------------------------------- Review (F7)
// Every decision here is made by a person (reviewer role only, D51) and audited. Qualification and form
// sign-off items are paused LangGraph runs; deciding one resumes the saved run, even after a restart.
const KIND_TITLE = { qualification: "Approve the qualification", form_approval: "Sign off the whole form",
  possible_opt_out: "Possible opt-out (on hold)", handover: "Question for a person", tough_case: "Tough case" };
const DECISION_LABEL = { approve: "Approve", send_back: "Send the form back", reject: "Reject", edit: "Edit facts and re-score",
  confirm_facts: "Confirm all amber facts", resume: "Not an opt-out: resume", confirm_opt_out: "Confirm opt-out", resolve: "Mark handled" };
const PRIMARY_DECISION = { qualification: "approve", form_approval: "approve", possible_opt_out: "resume", handover: "resolve", tough_case: "resolve" };
const FACT_FIELDS = [["destination_country", "Destination (code)"], ["registration_number", "Registration number"],
  ["roles", "Roles (comma separated)"], ["workers", "Workers"], ["hiring_evidence", "Hiring evidence"],
  ["start_date", "Start date (YYYY-MM-DD)"], ["prior_visa_refusal", "Prior visa refusal"]];

// Where each fact came from (app/facts.py). AI-extracted facts are marked so the reviewer verifies them.
const SOURCE_LABEL = { AI: "AI-extracted", code: "Read by code", reviewer: "Reviewer-edited", reviewer_confirmed: "Confirmed by reviewer" };

function sourceTag(src) {
  if (!src) { return '<span class="muted">not provided</span>'; }
  const label = SOURCE_LABEL[src.source] || src.source;
  if (src.source === "AI") {
    return `<span class="pill src-ai" title="Extracted by ${esc(src.model || "the model")}; not confirmed by code">${label} · ${esc(src.confidence)}</span>
      <span class="pill sim">verify</span>`;
  }
  if (src.source === "reviewer" || src.source === "reviewer_confirmed") {
    return pill("src-person", `${label} · ${src.by}`, src.was === "AI" ? "Was AI-extracted; checked by a person" : "");
  }
  return pill("src-code", label, src.evidence || "");
}

function qualificationHtml(p, item) {
  const verify = p.verify_facts || [];
  const act = item && canDecide() && item.status === "pending";
  const outcomePill = p.outcome === "qualified" ? "ok" : p.outcome === "declined" ? "bad" : "warn";
  const checks = (p.checks || []).map((c) => `<tr><td>${esc(c.check.replace(/_/g, " "))}</td><td>${c.points}/${c.max}</td>
      <td>${pill(c.result === "pass" ? "ok" : c.result === "fail" ? "bad" : "info", c.result)}</td><td>${esc(c.reason)}</td></tr>`).join("");
  const facts = FACT_FIELDS.map(([k, label]) => {
    const v = (p.facts || {})[k];
    const src = (p.sources || {})[k];
    const todo = verify.includes(k);
    // D54: amber rows are AI-extracted facts the reviewer must Confirm or Correct before Approve is offered.
    const btns = !act ? "" : todo && v != null
      ? `<button type="button" class="small" data-confirm-fact="${k}" data-item="${esc(item.id)}">Confirm</button>
         <button type="button" class="link" data-correct-fact="${k}">Correct</button>`
      : `<button type="button" class="link" data-correct-fact="${k}">Correct</button>`;
    return `<tr class="${todo ? "need" : ""}"><td>${esc(label)}</td><td>${esc(Array.isArray(v) ? v.join(", ") : v ?? "")}</td><td>${sourceTag(src)}</td>${act ? `<td class="nowrap">${btns}</td>` : ""}</tr>`;
  }).join("");
  const nAi = verify.length;
  const counts = nAi ? `<p class="counts">${pill("warn", `${nAi} AI-extracted fact${nAi === 1 ? "" : "s"} to confirm or correct`)}
      <span class="muted">Approve appears once every amber fact is confirmed or corrected.</span></p>` : "";
  const said = item && (item.client_said || []).length ? `<details class="tech" open><summary>What the employer wrote (check the facts against this)</summary>
      ${item.client_said.map((t) => `<blockquote class="said">${esc(t)}</blockquote>`).join("")}</details>` : "";
  return `<p>${pill(outcomePill, `${p.outcome} · ${p.score}/100`)} <span class="muted">decided by ${esc(p.decided_by)} in code (app/qualification.py)</span></p>
    ${(p.reasons || []).length ? `<ul class="reasons">${p.reasons.slice(0, 1 + (p.escalations || []).length).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
    <h3>Facts used</h3>${counts}
    <table class="steps"><thead><tr><th>Fact</th><th>Value</th><th>Source</th>${act ? "<th></th>" : ""}</tr></thead><tbody>${facts}</tbody></table>${said}
    <details><summary class="muted">Score breakdown</summary>
      <table class="steps"><thead><tr><th>Check</th><th>Points</th><th>Result</th><th>Reason</th></tr></thead><tbody>${checks}</tbody></table></details>`;
}

function editFormHtml(item) {
  const f = item.payload.facts || {};
  return `<details class="how" data-edit><summary>Correct facts (re-scored by the same code; never approves)</summary><div class="edit-grid">
    ${FACT_FIELDS.map(([k, label]) => {
      const v = Array.isArray(f[k]) ? f[k].join(", ") : f[k] ?? "";
      if (k === "prior_visa_refusal") {
        return `<label>${esc(label)} <input type="checkbox" data-fact="${k}" data-was="${f[k] ? "true" : "false"}" ${f[k] ? "checked" : ""}></label>`;
      }
      if (k === "hiring_evidence") {
        return `<label>${esc(label)} <select data-fact="${k}" data-was="${esc(f[k] || "")}">${["", "offer_letter", "approved_headcount"].map((o) =>
          `<option value="${o}" ${o === (f[k] || "") ? "selected" : ""}>${o || "(none)"}</option>`).join("")}</select></label>`;
      }
      return `<label>${esc(label)} <input data-fact="${k}" data-was="${esc(v)}" value="${esc(v)}"></label>`;
    }).join("")}</div>
    <button type="button" class="secondary" data-decide="edit" data-item="${esc(item.id)}">Save edits and re-score</button>
    <p class="muted">A declined result is declined; anything else comes back as a new item to approve.</p></details>`;
}

async function renderReview() {
  const readOnly = !canDecide();
  page.innerHTML = `<div class="card"><h1>Review</h1>
    <p class="lead">The agent decides nothing that matters on its own: qualification is scored in code and a person approves
    before visa work starts, and again before the form goes to the officer. Every decision is audited under your name.</p>
    ${readOnly ? notice("info", `<strong>Read-only.</strong> You are signed in as ${esc(me.role)}. Only the <strong>reviewer</strong> role can approve, reject or sign off; sign in as reviewer to act.`) : ""}
    <div id="review-result" class="result"></div><div id="pending">Loading…</div></div>
    <div class="card"><h2>Recent decisions</h2><div id="decided"></div></div>`;
  let data;
  try { data = await (await api("/api/review")).json(); } catch (e) { document.getElementById("pending").textContent = e.message; return; }
  const box = document.getElementById("pending");
  box.innerHTML = data.pending.map((item) => {
    const c = item.case || {};
    const body = item.kind === "qualification" ? qualificationHtml(item.payload, item)
      : item.kind === "form_approval" ? `<p>${pill("ok", `${item.payload.auto_verified_fields} verified by code`)} ${pill("src-person", `${item.payload.reviewed_fields} confirmed or corrected by a reviewer`)}</p>
          <p><a href="#case/${esc(item.case_id)}/form">Open the form</a> and check it. <strong>Approve form</strong> signs it off under your name; only then are officer-call slots offered.</p>`
      : (item.payload.questions || []).length ? `<ul class="reasons">${item.payload.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : "";
    const primary = PRIMARY_DECISION[item.kind] && item.decisions.includes(PRIMARY_DECISION[item.kind]) ? PRIMARY_DECISION[item.kind]
      : item.decisions.includes("confirm_facts") ? "confirm_facts" : item.decisions.find((d) => d !== "edit");
    const buttons = readOnly ? "" : item.decisions.filter((d) => d !== "edit").map((d) => {
      const label = item.kind === "form_approval" && d === "approve" ? "Approve form" : (DECISION_LABEL[d] || d);
      const cls = d === primary ? "" : ["reject", "confirm_opt_out", "send_back"].includes(d) ? "secondary danger" : "secondary";
      return `<button type="button" class="${cls}" data-decide="${d}" data-item="${esc(item.id)}">${esc(label)}</button>`;
    }).sort((a, b) => (a.includes('class=""') ? -1 : b.includes('class=""') ? 1 : 0)).join(" ");
    return `<div class="item warn" data-id="${esc(item.id)}">
      <h2>${esc(KIND_TITLE[item.kind] || item.kind)} · ${esc(c.company)}</h2>
      <p class="meta">${esc(item.id)} · case <a href="#case/${esc(item.case_id)}/overview">${esc(item.case_id)}</a> · queued ${time(item.created_at)}</p>
      <p class="sentence">${esc(item.summary)}</p>
      ${body}
      ${readOnly ? "" : `<div class="toolbar">${buttons}<input data-note placeholder="Note for the audit log (optional, not sent to the employer)"></div>
      ${item.decisions.includes("edit") ? editFormHtml(item) : ""}`}
      ${tech(item.payload)}</div>`;
  }).join("") || '<p class="muted">Nothing waiting for review.</p>';
  document.getElementById("decided").innerHTML = data.decided.length ? `<table><thead><tr><th>When</th><th>What</th><th>Decision</th><th>By</th><th>Note</th></tr></thead>
    <tbody>${data.decided.map((i) => `<tr><td class="mono">${time(i.decided_at)}</td><td>${esc(KIND_TITLE[i.kind] || i.kind)} · <a href="#case/${esc(i.case_id)}/overview">${esc(i.case_id)}</a></td>
    <td>${pill(["approved", "edited"].includes(i.status) ? "ok" : i.status === "rejected" ? "bad" : "info", DECISION_LABEL[i.decision] || i.decision)}</td>
    <td>${pill("src-person", i.decided_by)}</td><td>${esc(i.decision_note)}</td></tr>`).join("")}</tbody></table>` : '<p class="muted">No decisions yet.</p>';

  box.querySelectorAll("[data-correct-fact]").forEach((b) => {
    b.onclick = () => {
      const ed = b.closest(".item").querySelector("[data-edit]");
      if (!ed) { return; }
      ed.open = true;
      const input = ed.querySelector(`[data-fact="${b.dataset.correctFact}"]`);
      if (input) { input.focus(); input.scrollIntoView({ block: "center" }); }
    };
  });
  box.querySelectorAll("[data-decide], [data-confirm-fact]").forEach((b) => {
    b.onclick = async () => {
      const wrap = b.closest(".item");
      const body = { decision: b.dataset.decide, note: wrap.querySelector("[data-note]").value };
      if (body.decision === "edit") {
        // Only the fields the reviewer changed: an unchanged field keeps its source (code or AI), D54.
        body.facts = {};
        wrap.querySelectorAll("[data-fact]").forEach((el) => {
          const v = el.type === "checkbox" ? el.checked : el.value;
          if (String(v) !== el.dataset.was) { body.facts[el.dataset.fact] = v; }
        });
        if (!Object.keys(body.facts).length) { document.getElementById("review-result").innerHTML = notice("warn", "Nothing changed: edit a value first."); return; }
      }
      if (b.dataset.confirmFact) { body.decision = "confirm_facts"; body.confirm = [b.dataset.confirmFact]; }
      if ((body.decision === "reject" || body.decision === "confirm_opt_out") &&
          !confirm(`${DECISION_LABEL[body.decision]} for ${b.dataset.item}? The employer is emailed (or outreach stops).`)) { return; }
      try {
        const r = await (await api(`/api/review/${b.dataset.item}/decide`, body)).json();
        await renderReview();
        const next = r.new_item_id ? ` Re-scored ${esc(r.score)}/100 (${esc(r.outcome)}): a new item waits for approval.` : "";
        document.getElementById("review-result").innerHTML = notice("ok", `${esc(DECISION_LABEL[r.decision] || r.decision)}: done. The case is now ${esc(String(r.state).replace(/_/g, " "))}.${next}`);
      } catch (e) { document.getElementById("review-result").innerHTML = notice("bad", esc(e.message)); }
    };
  });
}

// ---------------------------------------------------------------- Case page (Overview · Documents · Form)
// URL: #case/<case id>/<tab>. Values are decrypted by the server for reviewer/admin only, and every
// view is audited there. Document text is never shown here; files open through /api/documents/<id>/file.
const CHECK_PILL = { pass: "ok", fail: "bad", needs_human: "warn" };
const CHECK_WORD = { pass: "pass", fail: "fail", needs_human: "needs a person" };
const DOC_STATUS = { received: ["ok", "received"], failed: ["bad", "failed"], needs_human: ["warn", "needs a person"], missing: ["bad", "missing"] };
const DOC_LABEL = { passport: "Passport", offer_letter: "Offer letter", qualifications: "Qualifications", photo: "Photo" };

function caseRoute() {
  const [, caseId, tab] = (location.hash || "").slice(1).split("/");
  return { caseId: caseId || "", tab: tab || "overview" };
}

async function renderCase() {
  const { caseId, tab } = caseRoute();
  page.innerHTML = `<div class="card"><div class="toolbar top"><h1 style="margin:0">Case</h1>
    <label><select id="case-pick"><option value="">Choose a case…</option></select></label>${tag("SAMPLE / SYNTHETIC")}</div>
    <div id="case-head"></div><div id="case-msg" class="result"></div></div><div id="case-body"></div>`;
  let list;
  try { list = await (await api("/api/cases")).json(); } catch (e) { document.getElementById("case-msg").textContent = e.message; return; }
  const pick = document.getElementById("case-pick");
  pick.innerHTML += list.map((c) => `<option value="${esc(c.id)}" ${c.id === caseId ? "selected" : ""}>${esc(c.company)} · ${esc(c.id)}</option>`).join("");
  pick.onchange = () => { location.hash = `#case/${pick.value}/${tab}`; };
  if (!caseId) { document.getElementById("case-body").innerHTML = '<div class="card muted">Pick a case. Each case shows where it is, who acts next, its documents, its form and the officer call.</div>'; return; }
  const c = list.find((x) => x.id === caseId) || { id: caseId, state: "", flags: [] };
  document.getElementById("case-head").innerHTML = `<h2 style="margin:8px 0 0">${esc(c.company)}</h2>${progressHtml(c)}
    <div class="tabs" role="navigation" aria-label="Case sections">${["overview", "documents", "form"].map((t) =>
      `<a class="${t === tab ? "active" : ""}" href="#case/${esc(caseId)}/${t}">${t[0].toUpperCase() + t.slice(1)}</a>`).join("")}
      <a href="#tracker/${esc(caseId)}">Tracker</a></div>`;
  try {
    if (tab === "form") { await renderFormTab(caseId); }
    else if (tab === "documents") { await renderDocumentsTab(caseId, c); }
    else { await renderOverviewTab(c); }
  } catch (e) { document.getElementById("case-body").innerHTML = `<div class="card">${esc(e.message)}</div>`; }
}

async function renderOverviewTab(c) {
  const b = await (await api(`/api/cases/${c.id}/booking`)).json();
  const call = b.call;
  const canBook = !b.gate.length && !call && b.slots.length;
  const slots = b.slots.map((x, n) => `<li>${esc(x.label)} ${canBook ? `<button type="button" class="secondary small" data-book="${esc(x.slot)}">Book</button>` : ""}</li>`).join("");
  const requests = b.open_requests.map((r) => `<li>${pill("warn", "open")} ${esc(r.request)} <span class="muted">(asked by ${esc(r.requested_by)})</span>
      ${canDecide() ? `<button type="button" class="secondary small" data-received="${r.id}">Record as received</button>` : ""}</li>`).join("");
  let callHtml;
  if (call) {
    callHtml = `<p>${pill("ok", "booked")} <strong>${esc(call.label || call.slot)}</strong> · ${esc(call.id)}</p>
      <p class="muted">Video link (sandbox placeholder, not a real meeting): <a href="${esc(call.link)}">${esc(call.link)}</a></p>`;
  } else if ((b.calls || []).length && !b.slots.length) {
    callHtml = b.calls.map((x) => `<p>${pill(x.status === "completed" ? (x.decision === "approve" ? "ok" : "bad") : x.status === "no_show" ? "bad" : "info",
      String(x.status).replace(/_/g, " "))} ${esc(x.label)}${x.decision ? ` · officer's decision (SIMULATION): ${esc(x.decision)}` : ""}${x.outcome_note ? ` · ${esc(x.outcome_note)}` : ""}</p>`).join("");
  } else if (b.gate.length) {
    const near = ["form_filled", "form_approved"].includes(c.state);
    callHtml = near ? `<p class="muted">The call can be booked once these are done:</p><ul class="reasons">${b.gate.filter((g) => !/^the case is/.test(g)).map((g) => `<li>${esc(g)}</li>`).join("")}</ul>`
      : '<p class="muted">Comes last: the call can be booked only after the qualification is approved and a reviewer has signed off the whole form.</p>';
  } else {
    callHtml = `<p>Offered slots (${esc(b.timezone)}). The employer picks one; booking twice returns the same call.</p><ol>${slots}</ol>
      <div class="toolbar"><button type="button" id="sim-slot">Simulate: employer picks slot 1</button></div>`;
  }
  document.getElementById("case-body").innerHTML = `<div class="card"><h2>Officer call ${SIM}</h2>${callHtml}
      ${requests ? `<h3>The officer asked for</h3><ul class="checks">${requests}</ul>` : ""}</div>`;
  const msg = (t) => { document.getElementById("case-msg").innerHTML = notice("bad", esc(t)); };
  const run = async (fn) => { try { await fn(); await renderCase(); } catch (e) { msg(e.message); } };
  document.querySelectorAll("[data-book]").forEach((x) => { x.onclick = () => run(() => api(`/api/cases/${c.id}/booking`, { slot: x.dataset.book })); });
  const sim = document.getElementById("sim-slot");
  if (sim) { sim.onclick = () => run(() => api(`/api/simulator/${c.lead_id}/choose-slot`, { n: 1 })); }
  document.querySelectorAll("[data-received]").forEach((x) => {
    x.onclick = () => { const note = prompt("What was received? (required, audited)"); if (note) { run(() => api(`/api/cases/${c.id}/officer-requests/${x.dataset.received}/received`, { note })); } };
  });
}

function checksHtml(doc) {
  const open = doc.checks.filter((ch) => (ch.resolved || ch.result) !== "pass");
  const passed = doc.checks.length - open.length;
  const item = (ch) => {
    const res = ch.resolved || ch.result;
    const resolved = ch.resolved ? ` <span class="muted">(decided by ${esc(ch.resolved_by)}: ${esc(ch.note)})</span>` : "";
    const actions = ch.result === "needs_human" && !ch.resolved && canDecide()
      ? ` <button type="button" class="secondary small" data-resolve="pass" data-check="${esc(ch.check)}" data-doc="${esc(doc.id)}">Accept</button>
         <button type="button" class="link danger" data-resolve="fail" data-check="${esc(ch.check)}" data-doc="${esc(doc.id)}">Reject</button>` : "";
    return `<li>${pill(CHECK_PILL[res], CHECK_WORD[res] || res)} <strong>${esc(ch.check.replace(/_/g, " "))}</strong>: ${esc(ch.reason)}${resolved}${actions}</li>`;
  };
  return `${open.length ? `<ul class="checks">${open.map(item).join("")}</ul>` : ""}
    ${passed ? `<details><summary class="muted">${pill("ok", `${passed} check(s) passed`)}</summary><ul class="checks">${doc.checks.filter((ch) => !open.includes(ch)).map(item).join("")}</ul></details>` : ""}`;
}

async function renderDocumentsTab(caseId, c) {
  const data = await (await api(`/api/cases/${caseId}/documents`)).json();
  const cl = data.checklist;
  const types = Object.keys(DOC_LABEL);
  const rows = cl.workers.map((w) => {
    const cells = w.items.map((i) => { const [cls, word] = DOC_STATUS[i.status] || ["info", i.status]; return `<td>${pill(cls, word)}</td>`; }).join("");
    const cons = w.consistency;
    const cr = cons ? (cons.resolved || cons.result) : null;
    const consCell = cons ? `${pill(CHECK_PILL[cr], CHECK_WORD[cr] || cr)}${cr !== "pass" ? `<div class="muted">${esc(cons.reason)}</div>` : ""}${cons.result === "needs_human" && !cons.resolved && canDecide()
          ? `<button type="button" class="secondary small" data-resolve="pass" data-check="consistency" data-worker="${esc(w.worker_id)}">Accept</button>
             <button type="button" class="link danger" data-resolve="fail" data-check="consistency" data-worker="${esc(w.worker_id)}">Reject</button>` : ""}`
      : '<span class="muted">waiting</span>';
    return `<tr><td>${esc(w.worker)}</td>${cells}<td>${consCell}</td></tr>`;
  }).join("");
  const workerName = (id) => cl.workers.find((w) => w.worker_id === id)?.worker || id;
  const viewLink = (d) => `<a href="/api/documents/${esc(d.id)}/file" target="_blank" rel="noopener" title="Decrypts the file; the view is recorded in the audit log">View file (audited)</a>`;
  const attention = data.documents.filter((d) => d.status !== "pass");
  const passed = data.documents.filter((d) => d.status === "pass");
  const docs = attention.map((d) => `<div class="item ${d.status === "fail" ? "bad" : "warn"}">
      <h3 style="margin-top:0">${esc(DOC_LABEL[d.doc_type])} · ${esc(workerName(d.worker_id))} ${pill(CHECK_PILL[d.status] || "info", CHECK_WORD[d.status] || d.status)}</h3>
      ${checksHtml(d)}
      <p class="muted" style="margin:6px 0 0">${esc(d.filename)} · stored encrypted · ${viewLink(d)}</p>
      ${tech({ id: d.id, mime: d.mime, size_bytes: d.size_bytes, sha256: d.sha256, uploaded_by: d.uploaded_by })}</div>`).join("")
    + (passed.length ? `<details${attention.length ? "" : " open"}><summary>${pill("ok", `${passed.length} document(s) passed every check`)}</summary>
      <table><tbody>${passed.map((d) => `<tr><td>${esc(DOC_LABEL[d.doc_type])}</td><td>${esc(workerName(d.worker_id))}</td>
        <td class="muted">${d.checks.length} checks passed</td><td>${viewLink(d)}</td></tr>`).join("")}</tbody></table></details>` : "")
    || '<p class="muted">No documents yet.</p>';
  const lead = c.lead_id || "";
  const canRequest = data.request_preview.length > 0;
  document.getElementById("case-body").innerHTML = `
    <div class="card"><h2>Checklist ${cl.complete ? pill("ok", "complete") : pill("warn", `${cl.problems.length} open item(s)`)}</h2>
      <table><thead><tr><th>Worker</th>${types.map((t) => `<th>${DOC_LABEL[t]}</th>`).join("")}<th>Names and dates match</th></tr></thead><tbody>${rows}</tbody></table>
      ${canRequest ? `<h3>What the request email will ask for</h3><ul class="reasons">${data.request_preview.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        <div class="toolbar"><button type="button" id="send-request">Send request email</button>
        <span class="muted">Goes through the outbox: opt-outs and holds are checked first.</span></div>` : ""}
      <details style="margin-top:12px"><summary class="muted">Sandbox tools: simulate the employer</summary><div class="toolbar">
        <button type="button" class="secondary" id="sim-docs" title="The fictional employer sends its workers' SAMPLE documents">Employer sends documents</button>
        <button type="button" class="secondary" id="sim-fixed" title="Renewed passport, missing photo, corrected offer letter">Employer sends corrections</button></div></details></div>
    <div class="card"><h2>Documents and checks</h2>${docs}</div>
    <div class="card"><h2>Upload a document</h2>
      <form id="upload" class="toolbar top"><select name="worker_id">${cl.workers.map((w) => `<option value="${esc(w.worker_id)}">${esc(w.worker)}</option>`).join("")}</select>
      <select name="doc_type">${types.map((t) => `<option value="${t}">${DOC_LABEL[t]}</option>`).join("")}</select>
      <input type="file" name="file" required> <button type="submit" class="secondary">Upload</button></form>
      <p class="muted">Encrypted before it is stored. Its text is screened for instructions before anything reads it.</p></div>`;
  const msg = (t, cls = "bad") => { document.getElementById("case-msg").innerHTML = notice(cls, esc(t)); };
  const run = async (fn) => { try { await fn(); await renderCase(); } catch (e) { msg(e.message); } };
  document.getElementById("sim-docs").onclick = () => run(() => api(`/api/simulator/${lead}/documents`, {}));
  document.getElementById("sim-fixed").onclick = () => run(() => api(`/api/simulator/${lead}/documents?fixed=true`, {}));
  const send = document.getElementById("send-request");
  if (send) {
    send.onclick = async () => {
      try { const r = await (await api(`/api/cases/${caseId}/documents/request`, {})).json(); await renderCase();
        msg(r.sent ? "Request email sent (see Mail)." : `Not sent: ${r.reason || "blocked (opt-out or hold)"}`, r.sent ? "ok" : "warn"); } catch (e) { msg(e.message); }
    };
  }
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

// Form fields: verified (code, high confidence) / confirmed / corrected = green; needs_review = amber
// (low-confidence or AI-extracted: Confirm shown only here); needs_info = red (blank, never guessed).
const FIELD_GROUP = { verified: "ok", confirmed: "ok", corrected: "ok", needs_review: "need", needs_info: "missing" };
const FIELD_WORD = { verified: "verified", confirmed: "confirmed", corrected: "corrected", needs_review: "needs you", needs_info: "missing" };

async function renderFormTab(caseId) {
  const form = await (await api(`/api/cases/${caseId}/form`)).json();
  const editable = canDecide() && form.state === "documents_checked";
  const n = { ok: 0, need: 0, missing: 0 };
  form.fields.forEach((f) => { n[FIELD_GROUP[f.status] || "need"] += 1; });
  const byWorker = {};
  form.fields.forEach((f) => { (byWorker[f.worker_id] = byWorker[f.worker_id] || []).push(f); });
  const blocks = Object.values(byWorker).map((fields) => {
    const need = fields.filter((f) => FIELD_GROUP[f.status] === "need").length;
    const miss = fields.filter((f) => FIELD_GROUP[f.status] === "missing").length;
    const head = need || miss ? `${need ? pill("warn", `${need} need you`) : ""} ${miss ? pill("bad", `${miss} missing`) : ""}`
      : pill("ok", `all ${fields.length} fields verified`);
    return `<div class="card"><details${need || miss ? " open" : ""}><summary><h2 style="display:inline">${esc(fields[0].worker)}</h2> ${head}</summary>
    <table><thead><tr><th>Field</th><th>Value</th><th>Status</th><th>Source</th><th></th></tr></thead><tbody>
    ${fields.map((f) => {
      const g = FIELD_GROUP[f.status] || "need";
      const act = !editable ? "" : g === "need"
        ? `<button type="button" class="small" data-field="${esc(f.field)}" data-worker="${esc(f.worker_id)}" data-act="confirm">Confirm</button>
           <button type="button" class="link" data-field="${esc(f.field)}" data-worker="${esc(f.worker_id)}" data-act="correct">Correct</button>`
        : `<button type="button" class="link" data-field="${esc(f.field)}" data-worker="${esc(f.worker_id)}" data-act="correct">${g === "missing" ? "Fill in" : "Correct"}</button>`;
      const conf = f.confidence === null || f.confidence === undefined ? "" : ` · confidence ${esc(f.confidence)}`;
      return `<tr class="${g === "need" ? "need" : g === "missing" ? "missing" : ""}"><td>${esc(f.label)}${f.required ? " *" : ""}</td>
        <td>${f.value === null ? '<span class="muted">blank (never guessed)</span>' : esc(f.value)}</td>
        <td>${pill(g === "ok" ? "ok" : g === "need" ? "warn" : "bad", FIELD_WORD[f.status] || f.status)}${f.why && g !== "ok" ? `<div class="muted">${esc(f.why)}</div>` : ""}</td>
        <td class="muted">${esc(f.source || "")}${conf}</td><td>${act}</td></tr>`;
    }).join("")}
    </tbody></table></details></div>`;
  }).join("");
  const cnt = (k, word) => `<span class="count ${n[k] ? (k === "ok" ? "ok" : k === "need" ? "warn" : "bad") : "zero"}">${n[k]} ${word}</span>`;
  let status;
  if (form.state === "form_filled") { status = notice("warn", `Complete and locked. <strong>Next:</strong> a reviewer must approve the whole form on the <a href="#review">Review page</a>. Nothing goes to the officer before that.`); }
  else if (["form_approved", "call_offered", "officer_call_booked", "call_missed", "closed_approved", "closed_rejected"].includes(form.state)) { status = notice("ok", "Signed off by a reviewer. The form is locked."); }
  else if (form.state !== "documents_checked") { status = notice("info", "The form is filled once every document has passed its checks."); }
  else if (form.blockers.length) { status = notice("warn", `Not ready to complete: ${form.blockers.length} required field(s) are still missing or waiting for your Confirm.`); }
  else { status = ""; }
  document.getElementById("case-body").innerHTML = `<div class="card"><h2>${esc(form.title)}</h2>
      <div class="counts">${cnt("ok", "verified")}${cnt("need", "need you")}${cnt("missing", "missing")}</div>
      <p class="muted">Filled only from checked documents and verified facts. A blank is never guessed. Amber rows (low confidence or AI-extracted) need your Confirm. * = required.</p>
      ${status}
      ${form.state === "documents_checked" && canDecide() ? `<div class="toolbar"><button type="button" id="form-complete" ${form.blockers.length ? "disabled" : ""}>Mark form complete</button></div>` : ""}
      ${form.blockers.length && form.state === "documents_checked" ? `<details><summary class="muted">What blocks completion</summary><ul class="reasons">${form.blockers.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></details>` : ""}</div>
    ${blocks || '<div class="card muted">No form yet.</div>'}`;
  const msg = (t) => { document.getElementById("case-msg").innerHTML = notice("bad", esc(t)); };
  const done = document.getElementById("form-complete");
  if (done) { done.onclick = async () => { try { await api(`/api/cases/${caseId}/form/complete`, {}); await renderCase(); } catch (e) { msg(e.message); } }; }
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

// ---------------------------------------------------------------- Officer simulation (sandbox tool)
async function renderOfficer() {
  const [, caseId] = (location.hash || "").slice(1).split("/");
  page.innerHTML = `<div class="card"><h1>Officer simulation ${SIM}</h1>
    <p class="lead">MOCK-VO-001 "Test Officer" (fictional). Read-only: the approved case summary and the signed-off form,
    never the document files. Record the outcome of the call below.</p>
    <div id="off-list">Loading…</div><div id="off-msg" class="result"></div></div><div id="off-case"></div>`;
  let list;
  try { list = await (await api("/api/officer/cases")).json(); } catch (e) { document.getElementById("off-list").textContent = e.message; return; }
  document.getElementById("off-list").innerHTML = list.length
    ? `<table><thead><tr><th>Case</th><th>Company</th><th>Status</th></tr></thead><tbody>${list.map((c) => `<tr><td><a href="#officer/${esc(c.id)}">${esc(c.id)}</a></td>
        <td>${esc(c.company)}</td><td>${pill(c.state === "officer_call_booked" ? "warn" : c.state === "closed_approved" ? "ok" : c.state === "closed_rejected" ? "bad" : "info", String(c.state).replace(/_/g, " "))}</td></tr>`).join("")}</tbody></table>`
    : '<p class="muted">No signed-off cases yet.</p>';
  if (!caseId) { return; }
  let v;
  try { v = await (await api(`/api/officer/cases/${caseId}`)).json(); } catch (e) { document.getElementById("off-msg").innerHTML = notice("bad", esc(e.message)); return; }
  const call = v.calls.find((x) => x.status === "booked");
  const rows = v.form.map((f, i) => `<tr><td>${i && v.form[i - 1].worker === f.worker ? "" : `<strong>${esc(f.worker)}</strong>`}</td><td>${esc(f.label)}</td><td>${esc(f.value ?? "")}</td><td class="muted">${esc(f.source || "")}</td></tr>`).join("");
  document.getElementById("off-case").innerHTML = `<div class="card"><h2>${esc(v.company)}</h2>
      <p>${pill("ok", `qualified ${v.qualification?.score ?? ""}/100`)} approved by ${pill("src-person", v.qualification_approval?.by ?? "-")}
      · form signed off by ${pill("src-person", v.form_signoff?.by ?? "not yet")}</p>
      ${v.calls.map((x) => `<p>${pill(x.status === "booked" ? "warn" : x.status === "completed" ? "ok" : "info", x.status.replace(/_/g, " "))} Call ${esc(x.label)}${x.decision ? ` · decision: ${esc(x.decision)}` : ""}
        <span class="muted">· <a href="${esc(x.link)}">${esc(x.link)}</a> (sandbox placeholder)</span></p>`).join("")}
      ${call ? `<h3>Record the outcome of the call</h3>
        <p class="muted">The call never decides by itself and the email to the employer never promises approval.</p>
        <form id="outcome">
          <div class="toolbar top"><label>Outcome <select name="outcome"><option value="completed">Completed</option><option value="needs_more_info">Needs more information</option><option value="no_show">No-show</option></select></label>
          <label>Decision <select name="decision"><option value="">(for completed)</option><option value="approve">Approve (SIMULATION)</option><option value="reject">Reject (SIMULATION)</option></select></label></div>
          <div class="toolbar top"><input name="request" placeholder="What is needed (for more information)"><input name="note" placeholder="Note (audit log)"></div>
          <button type="submit">Record outcome</button></form>` : ""}</div>
    <div class="card"><h2>Signed-off form (read-only)</h2><table><thead><tr><th>Worker</th><th>Field</th><th>Value</th><th>Source</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  const form = document.getElementById("outcome");
  if (form) {
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const f = Object.fromEntries(new FormData(form));
      try { await api(`/api/officer/cases/${caseId}/outcome`, { outcome: f.outcome, decision: f.decision || null, request: f.request || null, note: f.note });
        await renderOfficer(); } catch (e) { document.getElementById("off-msg").innerHTML = notice("bad", esc(e.message)); }
    };
  }
}

// ---------------------------------------------------------------- Tracker (F11)
async function renderTracker() {
  const [, caseId] = (location.hash || "").slice(1).split("/");
  page.innerHTML = `<div class="card"><h1>Tracker</h1>
    <p class="lead">One timeline per case, built only from the hash-chained audit log: when, who, what happened, and where the evidence is.</p>
    <div class="toolbar top"><label><select id="trk-pick"><option value="">Choose a case…</option></select></label>
      <button type="button" id="trk-verify" class="secondary">Check the hash chain</button>
      ${caseId ? `<a class="btn link" href="/api/cases/${esc(caseId)}/audit.csv">Export this case (CSV)</a>` : ""}<span id="trk-verify-result"></span></div></div>
    <div id="trk-body"></div>`;
  document.getElementById("trk-verify").onclick = async () => {
    const out = document.getElementById("trk-verify-result");
    try { const r = await (await api("/api/audit/verify")).json();
      out.innerHTML = r.valid ? pill("ok", `chain intact: ${r.entries} entries`) : pill("bad", `broken at entry ${r.broken_at_id}`);
    } catch (e) { out.textContent = e.message; }
  };
  let list;
  try { list = await (await api("/api/cases")).json(); } catch (e) { document.getElementById("trk-body").textContent = e.message; return; }
  const pick = document.getElementById("trk-pick");
  pick.innerHTML += list.map((c) => `<option value="${esc(c.id)}" ${c.id === caseId ? "selected" : ""}>${esc(c.company)} · ${esc(c.id)}</option>`).join("");
  pick.onchange = () => { location.hash = `#tracker/${pick.value}`; };
  if (!caseId) { return; }
  const t = await (await api(`/api/cases/${caseId}/timeline`)).json();
  const c = list.find((x) => x.id === caseId) || { state: t.state, flags: [] };
  document.getElementById("trk-body").innerHTML = `<div class="card"><h2>${esc(t.company)} <a class="btn link" href="#case/${esc(caseId)}/overview">open the case</a></h2>
    ${progressHtml(c)}
    <p class="muted" style="margin-top:12px">${whoPill("code")} ${t.by_who.code} steps · ${whoPill("AI")} ${t.by_who.AI} · ${whoPill("person")} ${t.by_who.person} · ${whoPill("employer")} ${t.by_who.employer}</p>
    <div class="toolbar top"><label class="muted"><input type="checkbox" id="trk-all" style="width:auto"> Show every audit entry
      (${t.steps.length}; by default the ${t.steps.filter((s) => s.key).length} key steps, without views and "queued" duplicates)</label></div>
    <table><thead><tr><th>Time (UTC)</th><th>Phase</th><th>Who</th><th>What happened</th><th>Evidence</th></tr></thead><tbody id="trk-rows"></tbody></table></div>`;
  const rows = (all) => t.steps.filter((s) => all || s.key).map((s) => `<tr><td class="nowrap mono">${time(s.time)}</td><td>${esc(s.phase)}</td>
      <td>${whoPill(s.who)}</td><td>${esc(s.what)}</td>
      <td class="nowrap"><a href="${esc(s.evidence)}">open</a> <span class="muted mono" title="audit entry #${s.id}, hash ${esc(s.hash)}">#${s.id}</span></td></tr>`).join("");
  document.getElementById("trk-rows").innerHTML = rows(false);
  document.getElementById("trk-all").onchange = (ev) => { document.getElementById("trk-rows").innerHTML = rows(ev.target.checked); };
}

// ---------------------------------------------------------------- Guided demo (admin, sandbox tool)
async function renderDemo() {
  page.innerHTML = `<div class="card"><h1>Guided demo ${tag("SANDBOX TOOL")}</h1>
    <p class="lead">Example Corp from discovery to the officer call, for the video. <strong>Start</strong> resets the sandbox and runs
    the automatic steps; the demo stops at every human step and says which role must act.</p>
    <div id="demo-tip"></div>
    <div class="toolbar top"><button type="button" id="demo-next">Run to the next human step</button>
      <button type="button" class="secondary" id="demo-start">Start again (resets the sandbox)</button></div>
    <div id="demo-msg" class="result"></div><div id="demo-steps">Loading…</div></div>
    <div class="card"><h2>Optional: Show AI extraction ${pill("src-ai", "AI")}</h2>
      <p class="muted">A second lead, Sample Desert Contracting, replies in vague words. Code reads only some facts; the AI extracts
      the rest (offline: a fixed scripted extraction). The reviewer then confirms or corrects the amber AI facts before approving.
      Nothing is reset.</p>
      <div class="toolbar"><button type="button" class="secondary" id="ai-next">Show AI extraction</button></div>
      <div id="ai-msg" class="result"></div><div id="ai-steps"></div></div>`;
  const next = document.getElementById("demo-next");
  const startBtn = document.getElementById("demo-start");
  const show = (st) => {
    document.getElementById("demo-tip").innerHTML = notice("info", `<strong>Tip:</strong> ${esc(st.tip)}`);
    const w = st.waiting_for;
    const turn = w ? notice("warn", `<strong>Your turn (${esc(w.role)}).</strong> ${esc(w.action)}. <a href="${esc(w.where)}">Go there</a>, then come back here and click <em>Run to the next human step</em>.`) : "";
    document.getElementById("demo-steps").innerHTML = `${st.finished ? notice("ok", "Finished: the whole journey ran, with every human step done by a person.") : turn}
      <ol class="demo-steps">${st.steps.map((s) => {
        const cur = s.id === st.current;
        const state = s.done ? pill("ok", "done") : cur ? pill(s.human ? "warn" : "info", s.human ? `${s.role} must act` : "next") : pill("info", "to do");
        const by = s.human ? pill("src-person", s.role || "person") : pill(String(s.by).includes("AI") ? "src-ai" : String(s.by).includes("employer") ? "src-employer" : "src-code", s.by);
        return `<li class="${s.done ? "done" : cur ? "current" : ""}">${state} ${by} <span>${esc(s.what)}</span></li>`;
      }).join("")}</ol>
      <p class="muted">Case ${esc(st.case_id)} · ${esc(String(st.state ?? "not started").replace(/_/g, " "))} · <a href="${esc(st.tracker)}">open the tracker</a></p>`;
    if (!st.state) { next.textContent = "Start the guided demo (resets the sandbox)"; next.dataset.start = "1"; startBtn.hidden = true; }
    else { next.textContent = "Run to the next human step"; delete next.dataset.start; startBtn.hidden = false; next.disabled = !!st.finished; }
  };
  const msg = (cls, t) => { document.getElementById("demo-msg").innerHTML = t ? notice(cls, esc(t)) : ""; };
  const busy = (on) => { next.disabled = on; startBtn.disabled = on; if (on) { msg("info", "Running… (one step at a time; please wait)"); } };
  const after = (st) => {
    show(st);
    if (st.error) { msg("bad", st.error); }
    else if (st.ran && st.ran.length) { msg("ok", `Ran: ${st.ran.join(", ")}.`); }
    else if (st.waiting_for) { msg("warn", `Waiting for the ${st.waiting_for.role}: do the highlighted step first.`); }
    else { msg("", ""); }
  };
  const doStart = async () => {
    if (prompt("This resets all demo data. Type RESET to start.") !== "RESET") { return; }
    busy(true);
    try { after(await (await api("/api/admin/demo/start", { confirm: "RESET" })).json()); } catch (e) { msg("bad", e.message); } finally { busy(false); }
    try { aiShow(await (await api("/api/admin/demo/ai")).json()); } catch (e) { /* the branch box keeps its last state */ }
  };
  try { show(await (await api("/api/admin/demo")).json()); } catch (e) { msg("bad", e.message); }
  // Optional branch (D54): its own small list of steps; the reviewer's step happens on the Review page.
  const aiBtn = document.getElementById("ai-next");
  const aiShow = (st, ran) => {
    const w = st.waiting_for;
    const head = st.finished ? notice("ok", "Done: the reviewer checked the AI-extracted facts and approved.")
      : st.off_path ? notice("bad", `The branch stopped (case ${esc(String(st.state).replace(/_/g, " "))}). Open the tracker to see why.`)
      : w ? notice("warn", `<strong>Your turn (${esc(w.role)}).</strong> ${esc(w.action)}. <a href="${esc(w.where)}">Go there</a>.`) : "";
    document.getElementById("ai-steps").innerHTML = `${head}<ol class="demo-steps">${st.steps.map((s) => {
      const cur = s.id === st.current;
      const state = s.done ? pill("ok", "done") : cur ? pill(s.human ? "warn" : "info", s.human ? `${s.role} must act` : "next") : pill("info", "to do");
      const by = s.human ? pill("src-person", s.role) : pill(String(s.by).includes("AI") ? "src-ai" : String(s.by).includes("employer") ? "src-employer" : "src-code", s.by);
      return `<li class="${s.done ? "done" : cur ? "current" : ""}">${state} ${by} <span>${esc(s.what)}</span></li>`;
    }).join("")}</ol><p class="muted">Case ${esc(st.case_id)} · ${esc(String(st.state ?? "not imported yet").replace(/_/g, " "))} · <a href="${esc(st.tracker)}">open the tracker</a></p>`;
    aiBtn.disabled = !!st.finished || !!st.waiting_for || !!st.off_path;
    aiBtn.textContent = st.state && aiStarted(st) ? "Continue AI extraction" : "Show AI extraction";
    const m = document.getElementById("ai-msg");
    m.innerHTML = st.error ? notice("bad", esc(st.error)) : ran && ran.length ? notice("ok", `Ran: ${esc(ran.join(", "))}.`) : "";
  };
  const aiStarted = (st) => st.steps.some((s) => s.done && s.id !== "ai_import");
  try { aiShow(await (await api("/api/admin/demo/ai")).json()); } catch (e) { document.getElementById("ai-msg").innerHTML = notice("bad", esc(e.message)); }
  aiBtn.onclick = async () => {
    aiBtn.disabled = true;
    document.getElementById("ai-msg").innerHTML = notice("info", "Running… (please wait)");
    try { const st = await (await api("/api/admin/demo/ai/next", {})).json(); aiShow(st, st.ran); }
    catch (e) { document.getElementById("ai-msg").innerHTML = notice("bad", esc(e.message)); aiBtn.disabled = false; }
  };
  startBtn.onclick = doStart;
  next.onclick = async () => {
    if (next.dataset.start) { await doStart(); return; }
    busy(true);
    try { after(await (await api("/api/admin/demo/next", {})).json()); } catch (e) { msg("bad", e.message); } finally { busy(false); }
  };
}

// ---------------------------------------------------------------- Shell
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
  p.render();
}

async function start() {
  me = await (await api("/api/me")).json();
  document.getElementById("who").innerHTML = `${esc(me.display_name)} · ${esc(me.role)}${me.simulation && !/SIMULATION/.test(me.display_name) ? ` ${SIM}` : ""}`;
  const mine = PAGES.filter((p) => !p.roles || p.roles.includes(me.role));
  const link = (p) => `<a href="#${p.id}" data-id="${p.id}">${esc(p.title)}</a>`;
  const journey = mine.filter((p) => p.group === "journey");
  const tools = mine.filter((p) => p.group === "tools");
  document.getElementById("nav").innerHTML = (journey.length ? `<div class="group journey">${journey.map(link).join("")}</div>` : "")
    + (tools.length ? `<div class="group tools"><span class="group-label">Sandbox tools</span>${tools.map(link).join("")}</div>` : "");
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
