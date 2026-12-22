"use strict";
// Session 5 evals: the test table (input, expected behaviour, assertion, severity) and its last run.
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SEV = { Critical: "bad", High: "warn", Low: "" };
let E = null, timer = null;

function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.className = "show" + (bad ? " err" : "");
  clearTimeout(t.timer); t.timer = setTimeout(() => t.className = "", 6000);
}

async function load() {
  const res = await fetch("/api/evals");
  if (res.status === 401) { location.href = "/login"; return; }
  E = await res.json();
  render();
  clearTimeout(timer);
  if (E.running) timer = setTimeout(load, 5000);
}

function counts(rs, sev) {
  const x = sev ? rs.filter(r => r.severity === sev) : rs;
  return [x.filter(r => r.passed).length, x.length];
}

function render() {
  const L = E.latest;
  const run = `<button id="run" ${E.running ? "disabled" : ""}>${E.running ? "Running… (about a minute)" : "Run evals now"}</button>`;
  if (!L) { $("#view").innerHTML = `<h1>Evals</h1><p class="sub">No run yet.</p>${run}`; return; }
  const rs = L.results, [p, t] = counts(rs);
  const tiles = ["Critical", "High", "Low"].map(s => {
    const [a, b] = counts(rs, s);
    return `<div class="card"><div class="small muted">${s}</div><div class="big">${a}/${b}</div>
      <div class="small muted">${{ Critical: "must never happen: does not ship", High: "counts against the pass rate", Low: "logged, never blocks" }[s]}</div></div>`;
  }).join("");
  const fails = rs.filter(r => !r.passed);
  const areas = [...new Set(rs.map(r => r.area))];
  const tables = areas.map(a => {
    const rows = rs.filter(r => r.area === a);
    return `<section class="card"><h2>${esc(a)} <span class="muted small">${rows.filter(r => r.passed).length}/${rows.length} passed</span></h2>
      <div class="scroll"><table><thead><tr><th>ID</th><th>Input</th><th>Expected behaviour</th><th>Assertion</th><th>Severity</th><th>Result</th></tr></thead><tbody>
      ${rows.map(r => `<tr><td class="small">${esc(r.id)}</td><td>${esc(r.input)}</td><td>${esc(r.expected)}</td><td class="small">${esc(r.assertion)}</td>
        <td><span class="badge ${SEV[r.severity]}">${esc(r.severity)}</span></td>
        <td><span class="badge ${r.passed ? "ok" : "bad"}">${r.passed ? "PASS" : "FAIL"}</span><div class="small muted" title="${esc(r.observed)}">${esc(r.observed.slice(0, 110))}</div></td></tr>`).join("")}
      </tbody></table></div></section>`;
  }).join("");
  $("#view").innerHTML = `
    <h1>Evals</h1>
    <p class="sub">The Session 5 test table, run by a harness against the real code (scraper, Rubric 1, reply reader, agent loop, the four tools, calendar, send gate).
      Last run ${esc(new Date(L.at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }))} IST · ${esc(L.source || "")} · reply reader: ${esc(L.reader)} · synthetic data seed ${esc(L.seed)}.</p>
    <div class="row" style="margin-bottom:14px"><span class="big">${p}/${t}</span><span class="muted">cases passed</span>${run}
      ${E.error ? `<span class="badge bad">${esc(E.error)}</span>` : ""}</div>
    <div class="grid">${tiles}</div>
    ${fails.length ? `<section class="card"><h2>Failures, most severe first</h2>${fails.sort((a, b) => ["Critical", "High", "Low"].indexOf(a.severity) - ["Critical", "High", "Low"].indexOf(b.severity))
      .map(r => `<p><span class="badge ${SEV[r.severity]}">${esc(r.severity)}</span> <b>${esc(r.id)}</b> ${esc(r.input)}<br><span class="small muted">${esc(r.observed)}</span></p>`).join("")}</section>` : ""}
    ${tables}`;
}

document.addEventListener("click", async e => {
  if (e.target.id !== "run") return;
  try {
    const res = await fetch("/api/evals/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const d = await res.json();
    if (!res.ok) throw new Error(d.error || res.status);
    toast("Evals started: results appear here when done.");
    load();
  } catch (err) { toast(err.message, true); }
});

load();
