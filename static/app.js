"use strict";
let S, current = 0, editing = false, reviewed = 0, busy = false;
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const link = u => /^https?:\/\//.test(u || "") ? `<a href="${esc(u)}" target="_blank" rel="noreferrer noopener">${esc(u)}</a>` : esc(u);
const badge = (text, kind = "") => `<span class="badge ${kind}">${esc(text)}</span>`;
const BAND = { qualify: ["Qualify 70+", "ok"], review: ["Flag for review", "warn"], drop: ["Drop", "bad"], scrape_failed: ["Scrape failed", "bad"] };

function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.className = "show" + (bad ? " err" : "");
  clearTimeout(t.timer); t.timer = setTimeout(() => t.className = "", 6000);
}
async function api(path, body) {
  const res = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.status);
  return data;
}
let polling = false;
async function load() {
  S = await api("/api/state"); render();
  if (S.run?.running && !polling) poll();
}
async function poll() { // while a discovery run is in progress; never re-render under the user's typing
  polling = true;
  await new Promise(r => setTimeout(r, 3000));
  try { S = await api("/api/state"); } catch { polling = false; return; }
  const onLeads = route() === "/leads";
  if (onLeads && !document.activeElement?.matches("input, textarea")) render();
  if (S.run.running) return poll();
  polling = false; if (onLeads) render();
  toast(S.run.error ? "Discovery stopped: " + S.run.error : `Discovery finished: ${S.run.done} companies researched.`, !!S.run.error);
}

function diff(a, b) { // word-level LCS
  const x = a.match(/\S+|\s+/g) || [], y = b.match(/\S+|\s+/g) || [];
  if (x.length * y.length > 4e6) return esc(b);
  const m = Array.from({ length: x.length + 1 }, () => new Uint16Array(y.length + 1));
  const same = (i, j) => x[i] === y[j];
  for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--)
    m[i][j] = same(i, j) ? m[i + 1][j + 1] + 1 : Math.max(m[i + 1][j], m[i][j + 1]);
  let i = 0, j = 0, out = "", del = "", ins = "";
  const flush = () => { if (del) out += `<del>${esc(del)}</del> `; if (ins) out += `<ins>${esc(ins)}</ins>`; del = ins = ""; };
  while (i < x.length || j < y.length) {
    if (i < x.length && j < y.length && same(i, j)) {
      // a lone space between two changes stays inside the change
      if ((del || ins) && /^ +$/.test(x[i])) { del += x[i]; ins += y[j]; } else { flush(); out += esc(x[i]); }
      i++; j++;
    }
    else if (j < y.length && (i >= x.length || m[i][j + 1] >= m[i + 1][j])) ins += y[j++];
    else del += x[i++];
  }
  flush();
  return out;
}

// ---------- leads ----------
// A company that research disqualified under Rubric 1 (certified, wrong stage) is a rejection, not a score.
const gated = l => l.certified || (l.flags || []).some(f => f.includes("outside Series A") || f.startsWith("Not B2B SaaS"));
const ANSWER = { yes: "ok", no: "ok", possibly: "warn", unanswered: "warn" };
function evidenceMap(l) {
  if (!l.evidence_map) return "";
  const fit = l.icp && l.icp.fit;
  return `<div class="small"><b>Evidence Map</b> ${fit ? badge("ICP-fit: contacts and draft unlocked", "ok") : l.band === "drop" || l.band === "scrape_failed" ? "" : badge("not ICP-fit yet: a human answers first", "warn")}
    <table><tr><th>Question</th><th>Answer</th><th>Evidence</th><th>Then</th></tr>${l.evidence_map.map(q => `<tr><td>${esc(q.question)}</td>
      <td>${badge(q.answer, q.then === "disqualified" ? "bad" : ANSWER[q.answer])}</td>
      <td>${q.evidence ? `“${esc(q.evidence)}”` : `<span class="muted">none found</span>`}${q.url && q.url.startsWith("http") ? "<br>" + link(q.url) : q.url ? ` <span class="muted">(${esc(q.url)})</span>` : ""}</td>
      <td class="muted">${esc(q.then)}</td></tr>`).join("")}</table></div>`;
}
function leads() {
  const excluded = S.leads.filter(l => l.excluded);
  const scored = S.leads.filter(l => !l.excluded && !gated(l) && l.band !== "scrape_failed");
  // 1. ICP-fit: B2B SaaS confirmed, no certification found, score 40+. These get Hunter and a draft.
  // 2. Possibly certified (trust centre or bare badge): Sprinto wants companies WITHOUT a certificate,
  //    so these wait for a human to open the trust page. 3. Everything else (manual review, dropped).
  const fit = scored.filter(l => l.icp && l.icp.fit);
  const maybe = scored.filter(l => !fit.includes(l) && l.cert_badge && l.band !== "drop");
  const rest = scored.filter(l => !fit.includes(l) && !maybe.includes(l));
  const section = (title, note, rows, empty) => `<h2>${title} <span class="muted small">(${rows.length}) ${note}</span></h2>
    ${rows.length ? rows.map(leadCard).join("") : `<div class="card muted">${empty}</div>`}`;
  return `<h1>Lead discovery</h1><p class="sub">Rubric 1 shortlists companies from funding news in batches of ${S.shortlist_size} until ${S.icp_target} are ICP-fit (at most ${S.max_research} researched a run) → research reads each company's public site and job board → Rubric 2 scores it and Rubric 3 picks the contact. Every company ends <b>scored</b> or <b>rejected, with the reason</b>.</p>
  ${S.has_demo ? `<div class="banner warn">Rows marked “demo” are invented sample data. <button data-act="clear-demo">Remove demo data</button></div>` : ""}
  ${runPanel()}
  ${section("ICP-fit companies", `target ${S.icp_target} per run: B2B SaaS confirmed, no certification found, score 40+. Contacts via site + Hunter.io, then a draft.`,
    fit, scored.length ? "None yet in this run. See the sections below for why each company fell short." : "No scored leads yet. Run discovery above.")}
  ${maybe.length ? section("Possibly certified: check before outreach", "a trust centre or certification badge was found. Open it: drop the company if it holds SOC 2 / ISO 27001. No Hunter lookup or draft until then.", maybe, "") : ""}
  ${rest.length ? `<details class="card"><summary><b>Other scored companies</b> <span class="muted small">(${rest.length}): manual review (B2B not confirmed) or under 40 (drop)</span></summary>${rest.map(leadCard).join("")}</details>` : ""}
  ${waitingPanel()}
  ${rejectedPanel()}
  <div class="banner bad"><b>Existing-customer guardrail.</b> ${S.exclusions.length} excluded companies or domains (public Sprinto case studies plus your additions). Excluded companies are never researched, drafted or sent to; the server checks again at send time.
  ${excluded.length ? "<br>Blocked in this queue: " + excluded.map(l => esc(l.company)).join(", ") : ""}</div>
  <form class="card row" id="scrape">
    <b>Research one company by hand</b>
    <input name="domain" placeholder="company.com" required>
    <input name="segment" placeholder="Segment (e.g. Fintech)">
    <input name="headcount" placeholder="Headcount, if known" inputmode="numeric" size="16">
    <button class="primary">Research live</button>
    <span class="muted small">Public pages only, obeys robots.txt, homepage + up to 4 pages. About 10 to 30 seconds.</span>
  </form>`;
}
function runPanel() {
  const d = S.discovered, n = s => d.filter(r => r.status === s).length, run = S.run || {};
  const step = (label, count, kind = "") => `<div class="card small" style="flex:1;min-width:120px;margin:0"><div class="big">${count}</div>${badge(label, kind)}</div>`;
  return `<section class="card"><div class="row"><b>Daily discovery run</b>
    <button class="primary" data-act="discover" ${run.running ? "disabled" : ""}>${run.running ? "Running…" : "Run discovery now"}</button>
    <span class="muted small">${run.running ? esc(run.step)
      : run.finished ? `Last run finished ${esc(new Date(run.finished).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))}: ${esc(run.step || "")}${run.done != null ? ` (${run.done} researched)` : ""}.${run.error ? " " + esc(run.error) : ""}`
      : `Reads ${S.feeds.length} public funding feeds (robots.txt obeyed). Takes a few minutes; nothing is sent.`}</span>
    <a href="/api/daily-record.csv" download="daily-record.csv" style="margin-left:auto" class="small">Download daily record (CSV)</a></div>
    <p class="small muted" style="margin:6px 0 0">${S.schedule.at ? `Scheduled: weekdays at ${esc(S.schedule.at)} while this app is open · next ${esc((S.schedule.next || "").replace("T", " "))}${S.schedule.last ? " · last " + esc(S.schedule.last.replace("T", " ")) : ""}` : "No in-app schedule (DAILY_RUN_AT=off)."}
      · Contacts: site pages${S.hunter ? ` + Hunter.io (ICP-fit leads only, max ${S.hunter_per_run} per run${run.hunter_left != null ? `, ${S.hunter_per_run - run.hunter_left} used ${run.running ? "so far" : "last run"}` : ""})` :" only (set HUNTER_API_KEY to add Hunter.io)"}</p>
    <div class="row" style="margin-top:10px;align-items:stretch">
      ${step("funding stories", d.length)}${step("rejected", n("rejected"), "bad")}${step("needs website", n("needs_website"), "warn")}
      ${step("shortlisted, waiting", n("shortlisted"))}${step("scored", n("scored"))}${step(`ICP-fit (target ${S.icp_target})`, d.filter(r => r.icp_fit).length, "ok")}${n("failed") ? step("site unreadable", n("failed"), "bad") : ""}</div></section>`;
}
function storyCell(r) {
  return `<td><b>${esc(r.company)}</b><br><span class="small muted">${esc(r.stage || "round not named")} · ${esc(r.amount)}${r.published ? " · " + esc(r.published.slice(0, 10)) : ""}</span></td>
    <td class="small">${esc(r.headline)}<br>${link(r.url)}</td>`;
}
function waitingPanel() {
  const rows = S.discovered.filter(r => ["shortlisted", "needs_website", "failed"].includes(r.status));
  if (!rows.length) return "";
  return `<section class="card"><h2>Passed Rubric 1, not scored yet <span class="muted small">(${rows.length})</span></h2>
    <p class="small muted">Shortlisted ones are researched on the next run (${S.shortlist_size} per run, newest funding first). For “needs website”, check and enter the company's own site, then Research.</p>
    <div class="scroll"><table><tr><th>Company</th><th>Funding news</th><th>Why it passed / what is missing</th><th>Website</th></tr>
    ${rows.map(r => `<tr>${storyCell(r)}<td class="small">${badge(r.status.replace("_", " "), r.status === "shortlisted" ? "ok" : "warn")}<br>${esc(r.rubric1 || "")}<br><span class="muted">${esc(r.note)}</span></td>
      <td><form class="row research" data-id="${esc(r.id)}"><input name="domain" value="${esc(r.domain || "")}" placeholder="company.com (verify)" required size="16">
        <button>Research</button></form>${r.domain_evidence ? `<span class="small muted">${esc(r.domain_evidence)}</span>` : ""}</td></tr>`).join("")}</table></div></section>`;
}
function rejectedPanel() {
  const rows = S.discovered.filter(r => r.status === "rejected");
  const byHand = S.leads.filter(l => gated(l) && !S.discovered.some(r => r.domain === l.domain));
  if (!rows.length && !byHand.length) return "";
  return `<details class="card"><summary><b>Rejected</b> <span class="muted small">(${rows.length + byHand.length}): each with the rubric and reason</span></summary>
    <div class="scroll"><table><tr><th>Company</th><th>Funding news</th><th>Reason</th></tr>
    ${rows.map(r => `<tr>${storyCell(r)}<td class="small">${esc(r.note)}</td></tr>`).join("")}
    ${byHand.map(l => `<tr><td><b>${esc(l.company)}</b><br><span class="small muted">${esc(l.domain)}</span></td><td class="small muted">researched by hand</td>
      <td class="small">${esc(l.flags[0])}${l.certified ? ` “${esc(l.certified.quote.slice(0, 120))}”` : ""}</td></tr>`).join("")}</table></div></details>`;
}
function leadCard(l) {
  const [label, kind] = BAND[l.band], c = l.contact, t = l.telemetry;
  return `<article class="card">
  <div class="row"><h2 style="margin:0">${esc(l.company)}</h2><span class="muted">${esc(l.domain)}</span>
    ${l.excluded ? badge("EXCLUDED: " + l.excluded.reason, "bad") : badge(label, kind)}
    ${badge(l.stage || "stage unknown")}${l.source === "demo_fixture" ? badge("demo") : badge(l.source === "funding_news" ? "funding news" : "live scrape", "ok")}
    ${l.draft_status ? badge("draft: " + l.draft_status) : ""}
    <span class="big" style="margin-left:auto">${l.score}<span class="small muted">/100</span></span></div>
  <p>${c ? `<b>${esc(c.name)}</b>, ${esc(c.title)} · ${esc(c.email || "no published email")}` : "<b>No decision-maker contact.</b>"}
    ${l.early_rule ? badge("<50 people: CTO/Founder rule", "warn") : ""}</p>
  ${l.funding ? `<p class="small"><b>Rubric 1 passed:</b> ${esc(l.funding.stage || l.stage || "round not named")} · ${esc(l.funding.amount)}${l.funding.published ? " · " + esc(l.funding.published.slice(0, 10)) : ""} · “${esc(l.funding.headline)}” ${link(l.funding.url)}</p>` : ""}
  ${l.jobs ? `<p class="small muted">Job board read: ${l.jobs.roles} open roles · ${link(l.jobs.board)}</p>` : ""}
  ${evidenceMap(l)}
  ${(l.flags || []).map(f => `<div class="banner warn">${esc(f)}</div>`).join("")}
  ${l.certified ? `<blockquote>${esc(l.certified.quote)}<br>${link(l.certified.url)}</blockquote>` : ""}
  <details><summary>Score breakdown, evidence and telemetry</summary>
    <div class="scroll"><table><tr><th>Signal</th><th>Points</th><th>Evidence</th></tr>${l.breakdown.map(r => `<tr><td>${esc(r.label)}</td><td>${r.points}/${r.max}<div class="bar"><i style="width:${100 * r.points / r.max}%"></i></div></td>
      <td>${r.evidence ? `“${esc(r.evidence.quote)}”<br><span class="small">${link(r.evidence.url)}</span>` : `<span class="muted">none found</span>`}</td></tr>`).join("")}</table></div>
    <p class="small muted">Extra pages fetched: <b>${t.extra_fetches}/${t.cap}</b>. ${esc(t.stopped)}${t.hunter ? "<br>" + esc(t.hunter) : ""}<br>Read: ${t.pages.map(link).join(", ") || "nothing"}</p>
    ${t.failures.map(f => `<div class="small" style="color:var(--bad)">${esc(f.reason)}: ${link(f.url)}</div>`).join("")}
  </details>
  ${!l.excluded && !["drop", "scrape_failed"].includes(l.band) && !l.draft_status ? `<details><summary>${c ? "Change" : "Add"} contact (human triage)</summary>
    <form class="row contact" data-id="${esc(l.id)}"><input name="name" placeholder="Full name" required><input name="title" placeholder="Title (CTO, Founder…)" required><input name="email" type="email" placeholder="Verified email (optional)"><input name="source" type="url" placeholder="Public page naming them (if no email)"><button>Save and draft</button></form></details>` : ""}
  </article>`;
}

// ---------- review ----------
const env = () => S.mail_mode === "gmail_lab" ? badge("Gmail OAuth → test inbox " + S.test_inbox, "ok") : badge("Dry run: saved to outbox/, nothing leaves", "warn");
function review() {
  const d = S.drafts[current = Math.min(current, Math.max(S.drafts.length - 1, 0))];
  const head = `<h1>Human gate</h1><p class="sub">Nothing sends without your explicit yes. ${S.drafts.length} waiting.</p>
  <div class="card row"><b>Delivery</b> ${env()} <span class="muted small">Outward mail: Gmail OAuth only, never to the prospect in lab mode. Resend is only for internal queue alerts.</span><button data-act="alert" style="margin-left:auto">Email me a queue alert</button></div>
  ${reviewed >= S.fatigue_at * .6 ? `<div class="banner warn">${reviewed} reviews this sitting. Attention drops around ${S.fatigue_at}; take a break.</div>` : ""}`;
  if (!d) return head + `<div class="card">Queue is empty. <a href="/leads">Research a company</a> to create a draft.</div>`;
  const l = d.lead, r = d.retrieved;
  return head + `<div class="row" style="margin-bottom:12px">${S.drafts.map((x, i) => `<button data-pick="${i}" class="${i === current ? "primary" : ""}">${esc(x.lead.company)}</button>`).join("")}</div>
  <div class="cols">
  <section class="card"><h2>Evidence &amp; trigger</h2><p>${badge(d.trigger.replace("_", " "))} ${badge(l.stage || "stage unknown")} ${badge(l.score + "/100", BAND[l.band][1])}</p>
    <p><b>${esc(l.contact.name)}</b>, ${esc(l.contact.title)}<br><span class="muted">${esc(l.contact.email || "no published email")}</span></p>
    ${l.breakdown.filter(x => x.evidence).map(x => `<div class="small"><b>${esc(x.label)}</b><blockquote>${esc(x.evidence.quote)}<br>${link(x.evidence.url)}</blockquote></div>`).join("")}</section>
  <section class="card"><h2>Email</h2>
    ${d.status !== "pending" ? `<div class="banner bad">Send status unknown. Check the test inbox. This draft is locked and will not be retried.</div>` : ""}
    ${d.review_mode ? `<p>${badge(d.review_mode.mode === "light" ? "light review" : "full review", d.review_mode.mode === "light" ? "ok" : "warn")} <span class="small muted">${esc(d.review_mode.why)} Sending still needs your explicit yes.</span></p>` : ""}
    ${d.violations.map(v => `<div class="banner bad">${esc(v)}</div>`).join("")}
    ${d.note ? `<p class="small muted">${esc(d.note)}</p>` : ""}
    <details><summary>Raw AI draft (${esc(d.model)})</summary><div class="text card"><b>${esc(d.subject)}</b>\n\n${esc(d.body)}</div></details>
    <p><input id="subject" class="wide" value="${esc(d.subject)}" readonly aria-label="Subject"></p>
    <textarea id="body" readonly aria-label="Body">${esc(d.body)}</textarea>
    <div id="capture" hidden><p class="small muted">Your changes</p><div id="diff" class="text card"></div>
      <div class="row">${["hook", "body", "cta", "company context"].map(t => `<label><input type="checkbox" name="tag" value="${t}"> ${t}</label>`).join("")}</div></div>
    <p><input id="why" class="wide" placeholder="Why? (required to edit or reject)" maxlength="200"></p>
    <p><label class="small"><input type="checkbox" id="severe"> High-severity error (wrong company, name or stage; invented claim)</label></p>
    <div class="row"><button class="primary" data-act="approve" ${d.status !== "pending" ? "disabled" : ""}>Approve &amp; send<kbd>A</kbd></button>
      <button data-act="edit" ${d.status !== "pending" ? "disabled" : ""}>${editing ? "Save edit &amp; send" : "Inline edit"}<kbd>E</kbd></button>
      <button class="danger" data-act="reject" ${d.status !== "pending" ? "disabled" : ""}>Reject<kbd>R</kbd></button></div></section>
  <section class="card"><h2>Past corrections used</h2><p class="small muted">Top 5 above score floor ${r.floor}. ${r.considered} considered.</p>
    ${r.results.length ? r.results.map(correction).join("") : `<div class="banner warn">${esc(r.reason || "Nothing retrieved.")}</div>`}</section></div>`;
}
function correction(c) {
  const s = c.situation;
  return `<div class="card small"><div class="row">${badge(s.company)}${badge(s.segment)}${badge(s.stage || "?")}${s.tags.map(t => badge(t)).join("")}${c.scores ? badge("score " + c.scores.final, "ok") : ""}${c.severe ? badge("high severity", "bad") : ""}</div>
  <p><b>Why:</b> ${esc(c.why)}<br><span class="muted">Trigger: ${esc(s.trigger)} · ${esc(s.role)}</span></p>
  ${c.scores ? `<p class="muted">keyword ${c.scores.keyword} · fuzzy ${c.scores.fuzzy} · stage ${c.scores.stage_match} · recency ${c.scores.recency}</p>` : ""}
  <details><summary>Draft → ${c.final ? "sent" : "rejected"}</summary><div class="text">${c.final ? diff(c.draft, c.final) : `<del>${esc(c.draft)}</del>`}</div></details></div>`;
}
function startEdit() {
  editing = true; $("#subject").readOnly = false; $("#body").readOnly = false; $("#capture").hidden = false;
  $('[data-act="edit"]').innerHTML = "Save edit &amp; send<kbd>E</kbd>"; $('[data-act="approve"]').disabled = true;
  updateDiff(); $("#body").focus();
}
function updateDiff() { const d = S.drafts[current]; $("#diff").innerHTML = diff(`${d.subject}\n${d.body}`, `${$("#subject").value}\n${$("#body").value}`); }
async function decide(action) {
  const d = S.drafts[current];
  if (!d || d.status !== "pending" || busy) return;
  if (action === "edit" && !editing) return startEdit();
  if (action === "approve" && editing) return toast("You have edited the text: use Save edit.", true);
  if (action !== "approve" && !$("#why").value.trim()) { $("#why").focus(); return toast(`Add a short “why”, then ${action} again.`, true); }
  const body = { id: d.id, action, why: $("#why").value, severe: $("#severe").checked,
    tags: [...document.querySelectorAll('[name="tag"]:checked')].map(x => x.value) };
  if (editing) Object.assign(body, { subject: $("#subject").value, body: $("#body").value });
  if (action !== "reject") {
    const where = S.mail_mode === "gmail_lab" ? `the test inbox ${S.test_inbox}` : "the local outbox (dry run)";
    if (!confirm(`Send this email for ${d.lead.company} to ${where}?`)) return;
    body.confirm = true;
  }
  busy = true;
  try { const r = await api("/api/decide", body); reviewed++; editing = false; toast(r.decision === "rejected" ? "Rejected and recorded." : `${r.decision}: ${r.delivery.mode === "dry_run" ? "saved to outbox" : "sent to test inbox"}.`); }
  catch (e) { toast(e.message, true); if (/^(Send|Draft)/.test(e.message)) editing = false; else { busy = false; return; } }
  busy = false; await load();
}

// ---------- memory ----------
function memory() {
  const segs = [...new Set(S.corrections.map(c => c.situation.segment))];
  return `<h1>Correction memory</h1><p class="sub">Each record keeps the draft, what was sent and the situation together.</p>
  <div class="card"><h2>Fixed rules <span class="small muted">enforced in code, never learned</span></h2><ul>${S.rules.map(r => `<li>${esc(r)}</li>`).join("")}</ul>
    <p class="small muted">Excluded: ${S.exclusions.map(x => esc(x.domain || x.name)).join(", ") || "none"}</p>
    <form id="exclude" class="row"><input name="domain" placeholder="customer.com" required><input name="reason" placeholder="Reason"><button>Add exclusion</button></form></div>
  <div class="card"><h2>Retrieval tester</h2><form id="retrieve" class="row">
    <input name="query" placeholder="e.g. audit-prep hiring signal" style="flex:1;min-width:220px" required>
    <select name="segment"><option value="">All segments</option>${segs.map(s => `<option>${esc(s)}</option>`).join("")}</select>
    <select name="stage"><option value="">Any stage</option><option>Series A</option><option>Series B</option><option>Series C</option></select>
    <label class="small">Floor <input name="floor" type="number" step="0.05" min="0" max="1" value="${S.score_floor}" style="width:80px"></label><button class="primary">Retrieve</button></form>
    <p class="small muted">“Fuzzy” compares letter patterns. It is not a meaning-based embedding, so synonyms can be missed.</p><div id="results"></div></div>
  <h2>Learned examples (${S.corrections.length})</h2><input id="search" class="wide" placeholder="Search company, segment, stage, trigger, tag or why">
  <div id="log">${S.corrections.map(correction).join("") || `<div class="card muted">No corrections yet. Edit or reject a draft to create one.</div>`}</div>`;
}

// ---------- metrics ----------
const val = (v, unit = "") => v == null ? "–" : v + unit;
function metricsView() {
  const m = S.metrics, o = m.overall;
  const card = (t, v, note) => `<div class="card"><div class="muted">${t}</div><div class="big">${v}</div><div class="small muted">${note}</div></div>`;
  return `<h1>Is the loop closing?</h1><p class="sub">Week ${val(m.week)}. Lower is better. Scores are hidden under N = ${m.min_n}; flagged above ${m.threshold}.</p>
  <div class="grid">${card("Outright rejection rate · primary signal", val(o.rejection_rate, "%"), "Thrown out entirely")}
    ${card("Disagreement score", val(o.score), o.enough ? `${o.n} reviews` : `${o.n} reviews, need ${m.min_n}`)}
    ${card("Edit frequency", val(o.edit_rate, "%"), "Drafts needing any edit")}${card("Change magnitude", val(o.magnitude, "%"), "Text changed, edited drafts only")}</div>
  <div class="card"><h2>By week</h2><div class="scroll"><table><tr><th>Week</th><th>N</th><th>Score</th><th>Edited</th><th>Rejected</th></tr>
    ${m.trend.map(w => `<tr><td>${w.week}</td><td>${w.n}</td><td>${val(w.score)}${w.score != null ? `<div class="bar" style="max-width:200px"><i style="width:${w.score}%"></i></div>` : ""}</td><td>${val(w.edit_rate, "%")}</td><td>${val(w.rejection_rate, "%")}</td></tr>`).join("")}</table></div></div>
  <div class="card"><h2>By segment and role</h2><div class="scroll"><table><tr><th>Segment · role</th><th>Weekly scores</th><th>State</th></tr>
    ${m.segments.map(s => `<tr><td>${esc(s.segment)} · ${esc(s.role)}</td><td>${s.weeks.map(w => `${w.week.slice(5)}: ${w.enough ? w.score : `n=${w.n}`}`).join(" · ")} ${s.flag ? badge("above threshold", "bad") : ""}</td><td>${badge(s.state, s.state === "Dynamic Tripwire" ? "bad" : s.state === "Strategic Automation" ? "ok" : "warn")}</td></tr>`).join("") || `<tr><td colspan="3" class="muted">No reviews yet.</td></tr>`}</table></div>
    <p class="small muted">“Strategic Automation” means a segment is a candidate only. This build still requires a human yes on every email.</p></div>
  <h2>Anti-complacency</h2><div class="grid">
    ${card("High-severity errors", m.severe_total, "Any one this week trips the segment back to review")}
    ${card("Reviews this sitting", reviewed, `Fatigue warning near ${S.fatigue_at}`)}
    ${card("Sensor sampling rate", m.sample_rate * 100 + "%", "Keep reviewing at least this share if automation is ever enabled")}
    <form class="card" id="cost"><div class="muted">Cost of the queue</div><input name="held" type="number" min="0" value="${S.drafts.length || 100}" aria-label="Held drafts" style="width:100px"> <button>Calculate</button><p id="costout" class="small"></p><p class="small muted">Assumes 7.5% reply, 85% attendance, 20% win, ₹5L ACV (from the deck, not your data).</p></form></div>
  <p class="small muted">A falling score shows the reviewer agrees more. It does not show buyers reply.${S.has_demo ? " These numbers include demo data." : ""}</p>`;
}

function outcomes() {
  return `<h1>Outcomes</h1><p class="sub">Session 4. Placeholders only; nothing here is connected.</p><div class="grid">
  ${[["Reply intent parsing", "Read inbound replies and classify intent. Replies are untrusted input and must never be executed as instructions."],
     ["Outcome attribution", "Link positive replies to the prompt and corrections behind each email."],
     ["Calendar booking", "Offer times to verified leads."], ["CRM sync & retry", "Show failed writes and retry state."]]
    .map(([t, d]) => `<div class="card"><h2>${t}</h2><p>${d}</p>${badge("Not built")}</div>`).join("")}</div>`;
}

const VIEWS = { "/leads": leads, "/review": review, "/memory": memory, "/metrics": metricsView, "/outcomes": outcomes };
const route = () => VIEWS[location.pathname] ? location.pathname : "/leads";
function render() {
  editing = false;
  document.querySelectorAll("nav a").forEach(a => a.classList.toggle("on", a.pathname === route()));
  $("#env").innerHTML = env() + " " + (S.ai ? badge("AI drafting") : badge("Template drafting"));
  $("#view").innerHTML = VIEWS[route()]();
}

document.addEventListener("click", async e => {
  const nav = e.target.closest('a[href^="/"]');
  // only the screens this page draws; /live and /evals are their own pages
  if (nav && ["/", "/leads", "/review", "/memory", "/metrics", "/outcomes"].includes(nav.pathname)) { e.preventDefault(); history.pushState({}, "", nav.href); return render(); }
  const pick = e.target.closest("[data-pick]");
  if (pick) { current = +pick.dataset.pick; return render(); }
  const act = e.target.closest("[data-act]")?.dataset.act;
  try {
    if (["approve", "edit", "reject"].includes(act)) await decide(act);
    if (act === "alert") toast((await api("/api/alert", {})).message);
    if (act === "clear-demo" && confirm("Delete the demo rows? Your live data stays.")) { await api("/api/clear-demo", {}); await load(); }
    if (act === "discover") { await api("/api/discover", {}); await load(); }
  } catch (err) { toast(err.message, true); }
});
document.addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target, data = Object.fromEntries(new FormData(f)), button = f.querySelector("button");
  button.disabled = true;
  try {
    if (f.id === "scrape" || f.classList.contains("research")) {
      button.textContent = "Researching…";
      const r = await api("/api/scrape", f.dataset.id ? { ...data, discovered: f.dataset.id } : data);
      await load(); toast(`${r.lead.company}: ${r.lead.score}/100. ${r.note || "Draft is in Review."}`);
    }
    if (f.classList.contains("contact")) { const r = await api("/api/contact", { ...data, id: f.dataset.id }); await load(); toast(r.note || "Draft is in Review."); }
    if (f.id === "exclude") { await api("/api/exclude", data); await load(); toast("Excluded."); }
    if (f.id === "retrieve") { const r = await api("/api/retrieve", data); $("#results").innerHTML = r.results.length ? r.results.map(correction).join("") : `<div class="banner warn">${esc(r.reason)}${r.best != null ? ` Best score ${r.best}.` : ""}</div>`; }
    if (f.id === "cost") { const r = await api("/api/queue-cost", data); $("#costout").textContent = `${r.held} held → ${r.replies} replies → ${r.meetings} meetings → ${r.deals} deals ≈ ₹${r.lakh}L at risk`; }
  } catch (err) { toast(err.message, true); }
  if (document.contains(button)) { button.disabled = false; button.textContent = f.id === "scrape" ? "Research live" : button.textContent === "Researching…" ? "Research" : button.textContent; }
});
document.addEventListener("input", e => {
  if (editing && ["body", "subject"].includes(e.target.id)) updateDiff();
  if (e.target.id === "search") {
    const q = e.target.value.toLowerCase();
    $("#log").innerHTML = S.corrections.filter(c => JSON.stringify([c.situation, c.why]).toLowerCase().includes(q)).map(correction).join("") || `<div class="card muted">No match.</div>`;
  }
});
document.addEventListener("keydown", e => {
  if (route() !== "/review" || e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.target.matches("input,textarea,select")) return;
  const action = { a: "approve", e: "edit", r: "reject" }[e.key.toLowerCase()];
  if (action) { e.preventDefault(); decide(action); }
});
window.addEventListener("popstate", render);
load().catch(e => $("#view").textContent = "Could not load: " + e.message);
