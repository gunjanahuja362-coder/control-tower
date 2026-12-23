"use strict";
// Demo Day live page: 8 panels, updates itself every few seconds (no refresh button).
let L = null, S = null, lastState = 0;
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const link = (u, t) => /^https?:\/\//.test(u || "") ? `<a href="${esc(u)}" target="_blank" rel="noreferrer noopener">${esc(t || u)}</a>` : esc(t || u);
const badge = (text, kind = "") => `<span class="badge ${kind}">${esc(text)}</span>`;
const ist = iso => iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) + " IST" : "";
const LABEL = { interested: "ok", confirms_time: "ok", counter_proposes: "ok", needs_more_info: "warn", maybe: "warn", out_of_office: "", not_interested: "bad", hostile: "bad" };

function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.className = "show" + (bad ? " err" : "");
  clearTimeout(t.timer); t.timer = setTimeout(() => t.className = "", 6000);
}
async function api(path, body) {
  const res = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  if (res.status === 401) { location.href = "/login"; throw new Error("Sign in first."); }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.status);
  return data;
}

const panel = (n, title, sub, body) => `<section class="card"><h2>${n}. ${esc(title)}</h2>${sub ? `<p class="small muted" style="margin-top:-6px">${sub}</p>` : ""}${body}</section>`;

function companies() {
  const fit = (S?.leads || []).filter(l => l.icp && l.icp.fit && !l.excluded);
  if (!fit.length) return `<p class="muted">No ICP-fit company yet. Run discovery on <a href="/leads">Leads</a>.</p>`;
  return fit.map(l => {
    const why = (l.evidence_map || []).filter(q => q.evidence).map(q => `<li>${esc(q.question)} <b>${esc(q.answer)}</b>: “${esc(q.evidence.slice(0, 140))}” ${q.url && q.url.startsWith("http") ? link(q.url, "source") : ""}</li>`).join("");
    const c = l.contact;
    return `<div style="border-top:1px solid var(--line);padding:8px 0">
      <div class="row"><b>${esc(l.company)}</b><span class="muted small">${esc(l.domain)}</span>${badge(l.score + "/100", l.band === "qualify" ? "ok" : "warn")}${badge("Demo only", "warn")}</div>
      ${l.funding ? `<div class="small">Funding: ${esc(l.funding.stage || l.stage || "round not named")} · ${esc(l.funding.amount || "")} · ${link(l.funding.url, "news source")}</div>` : ""}
      <ul class="small" style="margin:4px 0 4px 18px;padding:0">${why}</ul>
      <div class="small">${c ? `Contact: <b>${esc(c.name)}</b>, ${esc(c.title)} · ${esc(c.email || "no published email")}` : "Contact: none found (human triage)"}</div></div>`;
  }).join("");
}

function discovery() {
  const R = L.run || {}, on = !!R.running, n = R.batch_size || 10;
  const box = (v, t, k = "") => `<div><div class="big ${k}">${v ?? "–"}</div><div class="small muted">${t}</div></div>`;
  const filled = (R.current || []).length;
  const spent = (L.costs?.runs || []).find(r => r.run === R.run_id);
  const dots = (R.current || []).map(c => `<span class="badge ${c.state === "ICP-fit" ? "ok" : c.state === "waiting" ? "" : c.state === "rejected" || c.state === "drop" || c.state === "failed" ? "bad" : "warn"}" title="${esc(c.state)}">${esc(c.company)}${c.state !== "waiting" ? " · " + esc(c.state) : ""}</span>`).join(" ");
  const meter = `<div style="display:flex;gap:4px;margin:8px 0">${Array.from({ length: n }, (_, i) => `<div style="flex:1;height:10px;border-radius:3px;background:${i < (R.current || []).filter(c => c.state !== "waiting").length ? "var(--accent,#1f5c4a)" : i < Math.max(filled, 0) ? "#b9cfc6" : "#e6e2d8"}"></div>`).join("")}</div>`;
  return `<div class="row" style="justify-content:space-between;align-items:center">
      <div class="small">${on ? "<b>Running now</b> · " : R.finished ? "Last run " + ist(R.finished) + " · " : ""}${esc(R.step || "Not run since the server started.")}</div>
      <button class="btn primary" id="run-discovery" ${on ? "disabled" : ""}>${on ? "Running…" : "Run discovery now"}</button></div>
    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(120px,1fr));margin-top:10px">
      ${box(R.found, R.older ? `unread funding stories (${R.older} from older pages)` : "new funding stories")}${box(R.passed, "passed Rubric 1")}
      ${box(R.shortlisted != null ? `${R.shortlisted}` : null, `shortlisted (batches of ${n})`)}
      ${box(R.done != null ? `${R.done}/${R.total || 0}` : null, "researched")}
      ${box(R.icp_fit != null ? `${R.icp_fit}/${R.target || 5}` : null, "ICP-fit (target)", R.icp_fit ? "ok" : "")}
      ${box(R.run_id ? "$" + (spent ? spent.usd : 0).toFixed(4) : null, "this run's cost")}</div>
    ${R.current?.length ? meter + `<div class="small" style="line-height:2">${dots}</div>` : ""}
    <p class="small muted">Feeds → Rubric 1 → shortlist of ${n} (newest funding first) → each company's own site → Evidence Map → Rubric 2 + 3. Nothing is sent.</p>`;
}

function money(v) { return v == null ? "–" : v > 0 && v < 1 ? "$" + v.toFixed(4) : "$" + v.toFixed(2); }

function costPanel() {
  const C = L.costs;
  if (!C || !C.total_calls) return `<p class="muted">No paid call recorded yet. Every Claude call (drafts, reply reading, second reader) and every Hunter lookup is metered from the API's own token counts.</p>`;
  const runs = C.runs.slice(0, 6).map(r => `<tr><td>${esc(r.label)}<div class="small muted">${ist(r.last)}</div></td><td>${r.calls}</td>
      <td class="small">${Object.entries(r.by_kind).map(([k, v]) => `${esc(k)}: ${v.calls} · ${money(v.usd)}`).join("<br>")}</td><td><b>${money(r.usd)}</b></td></tr>`).join("");
  const calls = C.calls.slice(0, 10).map(c => `<tr><td class="small">${ist(c.at)}</td><td class="small">${esc(c.kind)}${c.note ? " · " + esc(c.note) : ""}</td>
      <td class="small">${esc(c.model)}</td><td class="small">${c.model === "hunter.io" ? "1 lookup" : `${c.in} in / ${c.out} out`}</td><td class="small">${money(c.usd)}</td></tr>`).join("");
  return `<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(120px,1fr))">
      <div><div class="big">${money(C.total_usd)}</div><div class="small muted">total, ${C.total_calls} paid calls</div></div>
      <div><div class="big">${money(C.avg_claude_usd)}</div><div class="small muted">average Claude call</div></div>
      <div><div class="big">${money(C.runs[0].usd)}</div><div class="small muted">latest: ${esc(C.runs[0].label)}</div></div></div>
    <h3 class="small" style="margin:12px 0 4px">Per run</h3>
    <table class="small"><tr><th>Run</th><th>Calls</th><th>By call type</th><th>Cost</th></tr>${runs}</table>
    <h3 class="small" style="margin:12px 0 4px">Last API calls</h3>
    <table class="small"><tr><th>When</th><th>Call</th><th>Model</th><th>Tokens</th><th>Cost</th></tr>${calls}</table>
    <p class="small muted">Prices (USD per million tokens, Claude pricing page, 23 Dec 2026): Sonnet 5.5 $2 in / $10 out; Haiku 5.5 $0.10 / $0.50. Hunter: ${C.hunter_usd ? money(C.hunter_usd) + " a lookup" : "plan credits, $0 on the free plan"}. Scraping public pages, Gmail and Calendar have no per-call price.</p>`;
}

function review() {
  const d = S?.drafts || [];
  return `<p><span class="big">${d.length}</span> <span class="muted">first emails waiting for a human</span></p>
    ${d.map(x => `<div class="small">• ${esc(x.lead?.company)}: “${esc(x.subject)}” ${x.violations?.length ? badge("blocked: " + x.violations.length + " rule", "bad") : ""}</div>`).join("")}
    <p><a href="/review">Open Review and send →</a></p>
    <p class="small muted">First emails always need a click. After that the agent answers replies on its own, only to ${esc(L.test_inbox)}.</p>`;
}

function counters() {
  const c = L.counters, box = (n, t, k = "") => `<div><div class="big ${k}">${n ?? "–"}</div><div class="small muted">${t}</div></div>`;
  return `<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(110px,1fr))">
    ${box(c.emails_sent, "emails sent")}${box(c.replies, "replies received")}${box(c.meetings, "meetings booked")}
    ${box(c.avg_reply_seconds != null ? c.avg_reply_seconds + "s" : null, "agent reply time")}${box(c.needs_human, "waiting for a human")}</div>`;
}

function conversations() {
  if (!L.threads.length) return `<p class="muted">No conversation yet: approve a first email in Review.</p>`;
  return L.threads.map(t => `<details ${t.needs_human ? "open" : ""} style="border-top:1px solid var(--line);padding:8px 0">
    <summary><b>${esc(t.company)}</b> ${badge(t.status, t.status === "booked" ? "ok" : t.status === "open" ? "" : "warn")}
      ${badge(t.state.reply_status)} ${badge("meeting: " + t.state.meeting_status)} ${t.needs_human ? badge("human: " + t.needs_human, "warn") : ""}</summary>
    ${t.messages.map(m => `<div class="small" style="margin:6px 0;padding:6px 8px;border-radius:6px;background:${m.dir === "in" ? "var(--warnbg)" : "var(--okbg)"}">
      <b>${m.dir === "in" ? "Prospect" + (m.simulated ? " (typed on this page)" : "") : m.auto ? "Agent (auto)" : "First email (human approved)"}</b> · ${ist(m.at)}${m.purpose ? " · " + esc(m.purpose) : ""}
      <div class="text">${esc(m.body)}</div></div>`).join("")}
    ${t.needs_human ? `<button class="resolve small" data-id="${esc(t.id)}">Mark handled by a human</button>` : ""}
    ${t.status === "open" ? `<form class="sim row" data-id="${esc(t.id)}" style="margin-top:6px"><input name="text" class="wide" placeholder="Rehearsal only: type a reply as the prospect (real replies come from ${esc(L.test_inbox)})"><button>Feed reply</button></form>` : ""}
  </details>`).join("");
}

function readings() {
  if (!L.readings.length) return `<p class="muted">No reply read yet.</p>`;
  return `<table><tr><th>Company</th><th>Label</th><th>Reason</th><th>Exact words</th><th>2nd reader</th></tr>${L.readings.slice(0, 20).map(r => `<tr>
    <td>${esc(r.company)}<div class="small muted">${ist(r.at)}</div></td><td>${badge(r.label, LABEL[r.label])}</td><td class="small">${esc(r.reason)}</td>
    <td class="small">“${esc(r.quote)}”</td><td class="small">${r.second ? badge(r.second, r.agree ? "ok" : "bad") + `<div class="muted">${esc(r.second_by)}</div>` : ""}</td></tr>`).join("")}</table>`;
}

function actions() {
  if (!L.actions.length) return `<p class="muted">Nothing yet.</p>`;
  return `<table>${L.actions.slice(0, 40).map(a => `<tr><td class="small muted" style="white-space:nowrap">${ist(a.at)}</td><td class="small"><b>${esc(a.company)}</b></td>
    <td class="small">${a.action === "stay silent" ? badge("deliberately did not reply", "warn") : badge(a.action, /fail|abort|escalate/.test(a.detail) ? "bad" : "")} ${esc(a.detail)}</td></tr>`).join("")}</table>`;
}

function meetings() {
  if (!L.meetings.length) return `<p class="muted">No meeting booked yet.</p>`;
  return `<table><tr><th>Who</th><th>When (IST)</th><th>Invite</th></tr>${L.meetings.map(m => `<tr><td><b>${esc(m.company)}</b><div class="small">${esc(m.contact || "")}</div></td>
    <td>${esc(m.when)}</td><td>${m.invite_sent ? badge("sent to " + L.test_inbox, "ok") : badge("not sent", "bad")}${m.event?.link ? "<br>" + link(m.event.link, "calendar") : ""}${m.event?.meet ? " · " + link(m.event.meet, "Meet") : ""}</td></tr>`).join("")}</table>
    ${L.crm.length ? `<p class="small muted">CRM (${L.hubspot ? "HubSpot" : "local record: HUBSPOT_TOKEN not set"}): ${L.crm.map(c => esc(c.company)).join(", ")}</p>` : ""}`;
}

function chart(points) {
  if (!points.length) return `<p class="muted">The graph starts with the first reply: a second model reads every reply on its own, and this line is how often it disagrees with the agent's label (lower is better).</p>`;
  const W = 520, H = 150, P = 28, n = Math.max(points.length, 2);
  const x = i => P + (W - 2 * P) * (i / (n - 1)), y = v => H - P - (H - 2 * P) * v / 100;
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.pct).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px" role="img" aria-label="Disagreement ${last.pct}% after ${last.n} replies">
    ${[0, 50, 100].map(v => `<line x1="${P}" x2="${W - P}" y1="${y(v)}" y2="${y(v)}" stroke="#dfdbd1"/><text x="4" y="${y(v) + 4}" font-size="10" fill="#656d68">${v}%</text>`).join("")}
    <path d="${path}" fill="none" stroke="#1f5c4a" stroke-width="2"/>
    ${points.map((p, i) => `<circle cx="${x(i)}" cy="${y(p.pct)}" r="3" fill="#1f5c4a"><title>after ${p.n} replies: ${p.pct}%</title></circle>`).join("")}</svg>
    <p class="small">Now <b>${last.pct}%</b> after ${last.n} replies.</p>`;
}

function learning(G) {
  const pts = (G && G.points) || [];
  if (!pts.length) return `<p class="muted">Starts with the first reviewed draft: each point is how much a human changed one draft (approved 0, edited = % of text changed, rejected 100). Lower over time = the drafts are learning from earlier edits.</p>`;
  const W = 520, H = 170, P = 30, n = pts.length, bw = Math.min(28, (W - 2 * P) / n * 0.6);
  const x = i => P + (W - 2 * P) * ((i + 0.5) / n), y = v => H - P - (H - 2 * P) * v / 100;
  const col = { approved: "#1f5c4a", edited: "#a86a12", rejected: "#a33a2f" };
  const bars = pts.map((p, i) => `<rect x="${(x(i) - bw / 2).toFixed(1)}" y="${y(Math.max(p.score, 2)).toFixed(1)}" width="${bw.toFixed(1)}" height="${(y(0) - y(Math.max(p.score, 2))).toFixed(1)}" fill="${col[p.decision] || "#888"}" opacity="0.8"><title>Draft ${p.n} · ${esc(p.company)} · ${p.decision} · ${p.score}% changed · learned from ${p.learned_from} past edit(s)</title></rect>`
    + (p.learned_from ? `<text x="${x(i).toFixed(1)}" y="${H - 8}" font-size="9" text-anchor="middle" fill="#656d68">+${p.learned_from}</text>` : "")).join("");
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.rolling).toFixed(1)}`).join(" ");
  const last = pts[n - 1], t = G.trend;
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px" role="img" aria-label="Human changes per draft; rolling average ${last.rolling}%">
    ${[0, 50, 100].map(v => `<line x1="${P}" x2="${W - P}" y1="${y(v)}" y2="${y(v)}" stroke="#dfdbd1"/><text x="2" y="${y(v) + 4}" font-size="10" fill="#656d68">${v}%</text>`).join("")}
    <line x1="${P}" x2="${W - P}" y1="${y(G.threshold)}" y2="${y(G.threshold)}" stroke="#a33a2f" stroke-dasharray="4 4" opacity="0.6"/><text x="${W - P - 2}" y="${y(G.threshold) - 3}" font-size="9" text-anchor="end" fill="#a33a2f">flag above ${G.threshold}%</text>
    ${bars}<path d="${line}" fill="none" stroke="#1d1f1e" stroke-width="2"/></svg>
    <p class="small">Bars: one per reviewed draft (green approved, amber edited, red rejected); line: average of the last ${G.window}; “+k”: the draft was written with k earlier human edits retrieved into it.
    Now <b>${last.rolling}%</b> after ${n} draft${n === 1 ? "" : "s"}. ${t ? `First ${G.min_n}: <b>${t.first}%</b> → last ${G.min_n}: <b>${t.last}%</b> (${t.change <= 0 ? "down" : "up"} ${Math.abs(t.change)} points).` : `A trend needs ${2 * G.min_n} reviewed drafts; not claimed yet.`}</p>`;
}

function render() {
  if (document.activeElement && document.activeElement.matches("#view input, #view textarea")) return;
  const g = L.google;
  $("#env").innerHTML = `${g.connected ? badge("Gmail: " + (g.email || "connected"), "ok") : badge("Gmail not connected", "bad")}
    ${g.calendar ? badge("Calendar", "ok") : badge("Calendar off", "warn")} ${badge(L.hubspot ? "HubSpot" : "CRM: local", L.hubspot ? "ok" : "warn")}
    ${L.store?.store === "neon" ? badge("Neon DB", "ok") : badge("DB resets on deploy", "warn")}
    ${L.owner ? `<button id="share-link">Open on another laptop</button>` : ""}
    ${L.user ? `<a class="small" href="/logout">${L.owner ? "Sign out" : "Leave"}</a>` : ""}`;
  $("#view").innerHTML = `<h1>Live</h1>
    <p class="sub">Updates every few seconds. Lab mode: every email goes to ${esc(L.test_inbox)}, with the company named in the body.
    ${L.poll.last_poll ? "Inbox checked " + ist(L.poll.last_poll) + "." : g.read ? "" : "Sign in with Google to let the agent read replies."}
    ${L.poll.error ? `<span style="color:var(--bad)">Inbox check failed: ${esc(L.poll.error)}</span>` : ""}</p>
    ${L.store?.fallback ? `<div class="banner bad">${esc(L.store.fallback)}</div>` : ""}
    ${!g.connected ? `<div class="banner warn">Gmail is not connected. <a href="/auth/start">Sign in with Google</a> as the sender and allow Gmail and Calendar.</div>` : ""}
    ${panel(0, "Discovery run", "The shortlist fills live: 10 companies at a time, each one marked as it is researched.", discovery())}
    <div class="cols" style="grid-template-columns:1fr 1.3fr">
      <div>${panel(1, "ICP-fit companies", "Reasons, sources and contact for each company. Demo only: nobody here is emailed.", companies())}
           ${panel(2, "Review and send", "", review())}
           ${panel(3, "Counters", "", counters())}
           ${panel(7, "Meetings", "", meetings())}
           <section class="card"><h2 class="small">Reply readers disagree</h2><p class="small muted" style="margin-top:-6px">A second model labels every reply on its own; how often it differs from the agent.</p>${chart(L.disagreement)}</section></div>
      <div>${panel(4, "Conversations", "", conversations())}
           ${panel(5, "Agent's reading", "Label, reason and the exact words that decided it.", readings())}
           ${panel(8, "Disagreement score", "How much the human changed each draft: the learning graph.", learning(L.learning))}
           ${panel(9, "Cost", "Per run and per API call, from each response's own token counts.", costPanel())}
           ${panel(6, "Action log", "Every tool call, retry, hand-off, and every time the agent chose not to reply.", actions())}</div>
    </div>`;
}

async function tick() {
  try {
    L = await api("/api/live");
    if (!S || Date.now() - lastState > (L.run?.running ? 4000 : 15000)) { S = await api("/api/state"); lastState = Date.now(); }
    render();
  } catch (e) { if (!L) $("#view").textContent = "Could not load: " + e.message; }
  setTimeout(tick, 4000);
}

document.addEventListener("submit", async e => {
  const f = e.target.closest("form.sim"); if (!f) return;
  e.preventDefault();
  const text = f.text.value.trim(); if (!text) return;
  f.querySelector("button").disabled = true;
  try { const r = await api("/api/simulate-reply", { thread: f.dataset.id, text }); f.text.value = ""; f.text.blur(); toast("Agent read it as: " + r.reading.label); L = await api("/api/live"); render(); }
  catch (err) { toast(err.message, true); f.querySelector("button").disabled = false; }
});
// pointerdown, not click: the page redraws every 4 s, and a redraw between press and release loses a click
document.addEventListener("pointerdown", async e => {
  if (e.target.closest("#run-discovery") && !e.target.disabled) {
    e.target.disabled = true;
    try { await api("/api/discover", {}); toast("Discovery started: watch the shortlist fill."); L = await api("/api/live"); render(); }
    catch (err) { toast(err.message, true); e.target.disabled = false; }
  }
});
document.addEventListener("click", async e => {
  const b = e.target.closest("button.resolve"); if (!b) return;
  try { await api("/api/resolve", { thread: b.dataset.id }); L = await api("/api/live"); render(); } catch (err) { toast(err.message, true); }
});
// Private no-password link. The dialog lives outside #view, so the 4 s redraw never touches it.
document.addEventListener("pointerdown", e => {
  if (!e.target.closest("#share-link")) return;
  let d = $("#share-dialog");
  if (!d) { d = document.createElement("dialog"); d.id = "share-dialog"; d.style.cssText = "max-width:520px;border:1px solid var(--line);border-radius:10px;padding:20px"; document.body.append(d); }
  d.innerHTML = `<h2>Open on another laptop</h2>
    <p>Makes a private link that opens this app with no password. It works for 7 days.</p>
    <p class="small muted">Anyone who has the link can use the app as you: see the leads, approve emails (they go only to ${esc(L.test_inbox)}) and start runs. Making a new link stops the old one.</p>
    <p><input id="share-url" readonly placeholder="Your link appears here" style="width:100%"></p>
    <p class="row"><button class="primary" data-share="new">Make the link</button><button data-share="copy" disabled>Copy</button>
    ${L.link_on ? `<button class="danger" data-share="off">Switch off the current link</button>` : ""}<button data-share="close">Close</button></p>`;
  setTimeout(() => d.open || d.showModal(), 0);
});
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-share]"); if (!b) return;
  const d = $("#share-dialog"), act = b.dataset.share, url = $("#share-url");
  try {
    if (act === "close") d.close();
    if (act === "new") { b.disabled = true; url.value = (await api("/api/share", {})).url; url.select(); d.querySelector('[data-share="copy"]').disabled = false; b.disabled = false; b.textContent = "Make a new link"; }
    if (act === "copy") { url.select(); await navigator.clipboard.writeText(url.value); b.textContent = "Copied"; }
    if (act === "off") { await api("/api/share", { off: true }); d.close(); toast("The link is switched off."); }
  } catch (err) { b.disabled = false; d.close(); toast(err.message, true); }
});
tick();
