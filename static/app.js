// UI shell: one page, switched by the URL hash (#audit, #mail, ...). Plain JavaScript, no build step.
// The server enforces roles on every API call; this file only decides what to show.

const PAGES = [
  { id: "leads", title: "Leads", milestone: "M2", text: "Imported mock LinkedIn leads, de-duplicated, scored and ranked." },
  { id: "case", title: "Case detail", milestone: "M6", text: "One case's timeline, current state and audit entries." },
  { id: "mail", title: "Mail catcher", render: renderMail },
  { id: "simulator", title: "Employer simulator", milestone: "M3", text: "Reply as a keen, doubtful or ineligible employer; opt out; send an injection test." },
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

async function api(path) {
  const res = await fetch(path);
  if (res.status === 401) { location.href = "/login"; throw new Error("not logged in"); }
  if (res.status === 403) { throw new Error("Your role cannot open this page."); }
  if (!res.ok) { throw new Error(`Request failed (${res.status})`); }
  return res;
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
    <p class="muted">Every email the agent "sends" lands here. Nothing leaves the sandbox. Agent address: agent@example.test</p>
    <table><thead><tr><th>#</th><th>Time (UTC)</th><th>Direction</th><th>From</th><th>To</th><th>Subject</th></tr></thead>
    <tbody id="rows"><tr><td colspan="6">Loading…</td></tr></tbody></table></div>`;
  try {
    const rows = await (await api("/api/mail")).json();
    document.getElementById("rows").innerHTML = rows.map((m) => `<tr><td>${m.id}</td><td>${esc(m.created_at)}</td>
      <td>${esc(m.direction)}</td><td>${esc(m.from_addr)}</td><td>${esc(m.to_addr)}</td><td>${esc(m.subject)}</td></tr>`).join("")
      || '<tr><td colspan="6">No messages yet. Outreach starts in M2.</td></tr>';
  } catch (e) { document.getElementById("rows").innerHTML = `<tr><td colspan="6">${esc(e.message)}</td></tr>`; }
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
  document.getElementById("logout").onclick = async () => {
    await fetch("/api/auth/logout", { method: "POST" });
    location.href = "/login";
  };
  window.addEventListener("hashchange", route);
  route();
}

start().catch(() => {});
