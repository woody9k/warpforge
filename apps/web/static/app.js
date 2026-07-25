"use strict";
const api = (p) => fetch(`/api/v1${p}`).then(r => r.json());

// ------------------------------------------------------------- navigation
document.querySelectorAll("nav button").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("nav button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    document.querySelectorAll(".view").forEach(v => v.classList.add("hidden"));
    document.getElementById(`view-${btn.dataset.view}`).classList.remove("hidden");
    load(btn.dataset.view);
  });
});

function statusCell(s) { return `<td class="status-${s}">${s}</td>`; }

// -------------------------------------------------------------- dashboard
async function loadDashboard() {
  const [health, workers, queueWorkers, exps] = await Promise.all([
    api("/health"), api("/workers"), api("/queue-workers"), api("/experiments?limit=15"),
  ]);
  document.getElementById("health").textContent = JSON.stringify(health, null, 1);
  const fleetLines = workers.map(w =>
    `${w.display_name}  [${w.state}]  ${w.tags.join(",")}`);
  const queueLines = queueWorkers.map(w => `celery:${w.kind}  ${w.id}`);
  document.getElementById("workers").textContent =
    [...fleetLines, ...queueLines].join("\n") || "no workers registered";
  document.querySelector("#dash-experiments tbody").innerHTML = exps.map(e =>
    `<tr><td><code>${e.id.slice(0, 12)}</code></td><td>${e.metric_name}</td>` +
    statusCell(e.status) + `<td>${e.created_at}</td></tr>`).join("");
}

// ---------------------------------------------------------------- metrics
async function loadMetrics() {
  const metrics = await api("/metrics");
  document.getElementById("metric-list").innerHTML = metrics.map(m => m.error
    ? `<div class="metric-card"><h3>${m.name}</h3><p class="status-failed">${m.error}</p></div>`
    : `<div class="metric-card">
        <h3>${m.name} <span class="version">v${m.version}</span></h3>
        <p>${m.description || ""}</p>
        <p><b>Coordinates</b> (${m.coordinates.join(", ")}) · signature ${m.signature}
           · ${m.units_mode} units · hash <code>${m.hash.slice(0, 12)}</code></p>
        <p><b>Parameters</b> ${Object.entries(m.parameters).map(([k, p]) =>
            `${k} (${p.symbol}=${p.default})`).join(", ") || "none"}</p>
        <p class="cite">${m.source_citation}</p>
       </div>`).join("");
}

// ---------------------------------------------------------------- builder
let metricCache = [];
async function loadBuilder() {
  metricCache = await api("/metrics");
  const sel = document.getElementById("b-metric");
  sel.innerHTML = metricCache.filter(m => !m.error)
    .map(m => `<option value="${m.name}">${m.name}</option>`).join("");
  sel.onchange = renderBuilderFields;
  renderBuilderFields();
}

function renderBuilderFields() {
  const m = metricCache.find(x => x.name === document.getElementById("b-metric").value);
  if (!m) return;
  document.getElementById("b-params").innerHTML = "<legend>Parameters</legend>" +
    (Object.entries(m.parameters).map(([k, p]) =>
      `<label>${k} (${p.symbol}) <input type="number" step="any" data-param="${k}"
        value="${p.default}"></label>`).join("") || "<em>none</em>");
  const defaults = { t: "0", z: "0", phi: "0", theta: "1.5708" };
  document.getElementById("b-grid").innerHTML = m.coordinates.map((c, i) => {
    const varying = i === 1 || i === 2;   // default: vary 2nd and 3rd coordinates
    return `<label>${c}
      <select data-coord="${c}" class="grid-mode">
        <option value="vary" ${varying ? "selected" : ""}>vary</option>
        <option value="fix" ${varying ? "" : "selected"}>fix</option>
      </select>
      <input type="text" data-range="${c}" value="${varying ? "-2:2" : (defaults[c] ?? "0")}" size="8">
    </label>`;
  }).join("");
}

document.getElementById("exp-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const name = document.getElementById("b-metric").value;
  const params = {};
  document.querySelectorAll("#b-params [data-param]").forEach(i =>
    params[i.dataset.param] = parseFloat(i.value));
  const bounds = {}, slices = {};
  document.querySelectorAll("#b-grid [data-coord]").forEach(sel => {
    const c = sel.dataset.coord;
    const val = document.querySelector(`#b-grid [data-range="${c}"]`).value;
    if (sel.value === "vary") {
      const [lo, hi] = val.split(":").map(Number);
      bounds[c] = [lo, hi];
    } else {
      slices[c] = parseFloat(val);
    }
  });
  const res = parseInt(document.getElementById("b-res").value, 10);
  const conditions = ["nec", "wec", "sec", "dec"]
    .filter(c => document.getElementById(`b-${c}`).checked)
    .map(c => c.toUpperCase());
  const body = {
    metric_name: name, parameter_values: params,
    grid: {
      bounds,
      resolution: Object.fromEntries(Object.keys(bounds).map(k => [k, res])),
      slice_values: slices,
    },
    energy_conditions: conditions.length ? { conditions } : null,
  };
  const st = document.getElementById("b-status");
  st.textContent = "submitting…";
  const r = await fetch("/api/v1/experiments", {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const j = await r.json();
  st.textContent = r.ok ? `submitted ${j.id.slice(0, 12)} (${j.status})`
                        : `error: ${JSON.stringify(j.detail)}`;
});

// ---------------------------------------------------------------- results
async function loadResults() {
  const exps = await api("/experiments?limit=50");
  const sel = document.getElementById("r-select");
  sel.innerHTML = exps.map(e =>
    `<option value="${e.id}">${e.metric_name} · ${e.id.slice(0, 12)} · ${e.status}</option>`).join("");
  sel.onchange = renderResult;
  document.getElementById("r-refresh").onclick = renderResult;
  if (exps.length) renderResult();
}

async function renderResult() {
  const id = document.getElementById("r-select").value;
  if (!id) return;
  document.getElementById("r-export").href = `/api/v1/experiments/${id}/export`;
  const [exp, validations] = await Promise.all([
    api(`/experiments/${id}`), api(`/experiments/${id}/validations`),
  ]);
  document.getElementById("r-meta").innerHTML =
    `<p><b>${exp.metric_name}</b> v${exp.metric_version} ·
     status <span class="status-${exp.status}">${exp.status}</span> ·
     params <code>${JSON.stringify(exp.parameter_values)}</code> ·
     seed ${exp.random_seed} · metric hash <code>${exp.metric_hash.slice(0, 12)}</code>
     ${exp.error ? `<br><span class="status-failed">error: ${exp.error}</span>` : ""}</p>`;
  document.querySelector("#r-validations tbody").innerHTML = validations.map(v =>
    `<tr><td>${v.validation_type}</td>` + statusCell(v.status) +
    `<td>${v.independently_verified ? "yes" : "—"}</td>` +
    `<td>${v.residual ?? "—"}</td><td>${v.tolerance}</td><td>${v.evidence}</td></tr>`
  ).join("") || `<tr><td colspan="6">no validations recorded</td></tr>`;

  let viz = { fields: {}, warnings: [] };
  try { viz = await api(`/experiments/${id}/visualizations`); } catch (e) { /* no bundle */ }
  document.getElementById("r-warnings").innerHTML =
    (viz.warnings || []).map(w => `<p>⚠ ${w}</p>`).join("");

  const ec = viz.energy_conditions;
  document.querySelector("#r-ec tbody").innerHTML = ec
    ? Object.values(ec).map(c =>
        `<tr><td>${c.condition}</td>` + statusCell(c.status) +
        `<td>${c.min_value !== null ? Number(c.min_value).toExponential(3) : "—"}</td>` +
        `<td>${c.violation_fraction !== null
              ? (100 * c.violation_fraction).toFixed(1) + "%" : "—"}</td>` +
        `<td>${c.tolerance}</td></tr>`).join("")
    : `<tr><td colspan="5">no energy-condition analysis for this experiment</td></tr>`;

  drawHeatmap(viz.fields && viz.fields.eulerian_energy_density);
}

function drawHeatmap(field) {
  const canvas = document.getElementById("r-heatmap");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const meta = document.getElementById("r-viz-meta");
  if (!field) {
    meta.textContent = "no 2-D energy-density field available for this experiment";
    return;
  }
  const vals = field.values, ny = vals.length, nx = vals[0].length;
  let lo = Infinity, hi = -Infinity;
  for (const row of vals) for (const v of row) if (v !== null) {
    lo = Math.min(lo, v); hi = Math.max(hi, v);
  }
  const amax = Math.max(Math.abs(lo), Math.abs(hi), 1e-300);
  const axesNames = Object.keys(field.axes);
  meta.textContent =
    `axes: ${axesNames.join(" × ")} · resolution ${field.resolution.join("×")} · ` +
    `range [${lo.toExponential(3)}, ${hi.toExponential(3)}] · ${field.units} · ` +
    `solver ${field.solver_backend} · params ${JSON.stringify(field.parameter_values)} · ` +
    `blue < 0 ≤ red, gray = non-finite`;
  const img = ctx.createImageData(nx, ny);
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
    const v = vals[j][i], k = 4 * (j * nx + i);
    if (v === null) { img.data[k] = img.data[k+1] = img.data[k+2] = 128; }
    else {
      const t = Math.max(-1, Math.min(1, v / amax));  // diverging map
      img.data[k]   = t > 0 ? 200 : 255 + t * 175;
      img.data[k+1] = 235 - Math.abs(t) * 160;
      img.data[k+2] = t < 0 ? 200 : 255 - t * 175;
    }
    img.data[k+3] = 255;
  }
  const off = new OffscreenCanvas(nx, ny);
  off.getContext("2d").putImageData(img, 0, 0);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(off, 0, 0, canvas.width, canvas.height);
}

// ----------------------------------------------------------------- matter
const DEMO_GENOME = {
  name: "casimir_stack", version: "0.1.0",
  coordinate_system: { type: "cartesian", units: "SI" },
  quantum_boundaries: [{
    id: "stack", type: "parallel_plate_array",
    plate_count: 2, plate_area_m2: 1e-4, separation_m: 1e-7,
    plate_thickness_m: 1e-4, material_model: "ideal_conductor",
    plate_material_id: "gold", temperature_k: 0.0,
  }],
  observation_regions: [{ id: "center", type: "point", position: [0, 0, 0] }],
};

document.getElementById("casimir-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const r = await fetch("/api/v1/matter/casimir/analyze", {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({
      separation_m: parseFloat(document.getElementById("cz-sep").value),
      plate_area_m2: parseFloat(document.getElementById("cz-area").value),
      plate_count: parseInt(document.getElementById("cz-count").value, 10),
      temperature_k: parseFloat(document.getElementById("cz-temp").value),
    }),
  });
  const j = await r.json();
  const el = document.getElementById("cz-result");
  if (!r.ok) { el.innerHTML = `<p class="status-failed">${JSON.stringify(j.detail)}</p>`; return; }
  const a = j.energy_account;
  el.innerHTML = `
    <div class="card">
      <p><b>${j.model}</b> v${j.model_version} · validity <b>${j.validity}</b> ·
         confidence <b>${j.confidence}</b></p>
      <p>Energy density in gap: <code>${j.energy_density_j_m3.toExponential(4)} J/m³</code> ·
         Force/area: <code>${j.force_per_area_pa.toExponential(4)} Pa</code> (attractive) ·
         E/area per gap: <code>${j.energy_per_area_j_m2.toExponential(4)} J/m²</code></p>
      <p><b>Energy account</b> — integrated vacuum:
         <code>${a.integrated_vacuum_energy_j.toExponential(3)} J</code>,
         apparatus rest: <code>${a.apparatus_rest_energy_j.toExponential(3)} J</code>,
         total system: <code>${a.total_system_energy_j.toExponential(3)} J</code></p>
      <p class="viz-meta">⚠ ${a.warning}</p>
      ${(j.warnings || []).map(w => `<p class="viz-meta">⚠ ${w}</p>`).join("")}
    </div>`;
});

document.getElementById("mc-demo").addEventListener("click", async () => {
  await fetch("/api/v1/matter/configurations", {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify(DEMO_GENOME),
  });
  loadMatter();
});

async function mcSimulate(id) {
  await fetch(`/api/v1/matter/configurations/${id}/simulate`, { method: "POST" });
  mcDetail(id);
  loadMatter();
}

async function mcMutate(id) {
  await fetch(`/api/v1/matter/configurations/${id}/mutate`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ operator: "alter_separation",
                           params: { target: "stack", factor: 0.5 },
                           seed: 42, reason: "UI: halve gap" }),
  });
  loadMatter();
}

async function mcDetail(id) {
  const el = document.getElementById("mc-detail");
  let se;
  try {
    const r = await fetch(`/api/v1/matter/configurations/${id}/stress-energy`);
    if (!r.ok) throw new Error();
    se = await r.json();
  } catch { el.innerHTML = "<p class='viz-meta'>not simulated yet</p>"; return; }
  const lin = await api(`/matter/configurations/${id}/lineage`);
  const a = se.energy_account;
  let cmp = "";
  if (lin.ancestors.length) {
    try {
      const c = await api(`/matter/configurations/${id}/compare-parent`);
      const d = c.local_min_energy_density_j_m3;
      if (d) cmp = `<p><b>vs parent:</b> local min energy density
        ${d.parent.toExponential(3)} → ${d.child.toExponential(3)} J/m³</p>`;
    } catch { /* parent not simulated */ }
  }
  el.innerHTML = `<div class="card">
    <p><b>${id.slice(0, 12)}</b> · generation ${lin.generation} ·
       ${lin.mutation_history.length} mutation(s)</p>
    ${lin.mutation_history.map(m =>
      `<p class="viz-meta">${m.operator}@${m.operator_version} seed ${m.seed}:
       ${JSON.stringify(m.parameters_before)} → ${JSON.stringify(m.parameters_after)}</p>`).join("")}
    <p><b>Vacuum contributions:</b> ${se.contributions
        .filter(c => c.contribution_type === "vacuum")
        .map(c => `<code>${c.tensor_diag_si_j_m3.map(x => x.toExponential(2)).join(", ")}</code> J/m³ (diag)`)
        .join("; ") || "none"}</p>
    <p><b>Energy account:</b> vacuum ${a.integrated_vacuum_energy_j.toExponential(3)} J ·
       rest ${a.apparatus_rest_energy_j.toExponential(3)} J ·
       total ${a.total_system_energy_j.toExponential(3)} J</p>
    ${cmp}
    <p class="viz-meta">⚠ ${a.warning}</p>
  </div>`;
}

async function loadMatter() {
  const configs = await api("/matter/configurations?limit=30");
  document.querySelector("#mc-list tbody").innerHTML = configs.map(c =>
    `<tr><td><code>${c.id.slice(0, 12)}</code></td><td>${c.name}</td>
     <td>${c.generation}</td><td>${c.validation_state}</td>
     <td><button onclick="mcSimulate('${c.id}')">simulate</button>
         <button onclick="mcMutate('${c.id}')">mutate ½a</button>
         <button onclick="mcDetail('${c.id}')">detail</button></td></tr>`).join("");
}
window.mcSimulate = mcSimulate; window.mcMutate = mcMutate; window.mcDetail = mcDetail;

// ------------------------------------------------------------------ fabric
async function loadWorkers() {
  renderOneliner(null);
  const [fleet, workers] = await Promise.all([
    api("/workers/fleet"), api("/workers"),
  ]);
  document.getElementById("fleet-cards").innerHTML = `
    <div class="card"><h3>Hosts</h3><pre>${JSON.stringify(fleet.hosts_by_state, null, 1)}</pre></div>
    <div class="card"><h3>Fabric</h3><pre>ready caps: ${fleet.capabilities_ready}
active leases: ${fleet.active_leases}
jobs pending: ${fleet.jobs_pending}
jobs running: ${fleet.jobs_running}
agents: ${fleet.agent_versions.join(", ") || "—"}</pre></div>`;
  document.querySelector("#wk-list tbody").innerHTML = workers.map(w => {
    const caps = Object.entries(w.capabilities)
      .map(([k, s]) => `<span class="status-${s === "ready" ? "passed" : "inconclusive"}">${k}:${s}</span>`)
      .join(" ") || "—";
    const actions = ["approve", "drain", "pause", "resume", "quarantine"]
      .map(a => `<button onclick="wkAction('${w.id}','${a}')">${a}</button>`).join("");
    return `<tr><td><code>${w.id.slice(0,8)}</code> ${w.display_name}</td>` +
      `<td><code>${w.hostname}</code></td>` +
      statusCell(w.state) + `<td>${w.tags.join(", ")}</td><td>${w.architecture}</td>` +
      `<td>${w.cpu_threads ?? "—"}</td><td>${w.memory_gb ?? "—"}</td>` +
      `<td>${(w.gpus||[]).filter(Boolean).join(", ") || "—"}</td><td>${caps}</td>` +
      `<td>${w.agent_version || "—"}</td>` +
      `<td><button onclick="wkDetail('${w.id}')">detail</button> ${actions}</td></tr>`;
  }).join("");
}

async function wkAction(id, action) {
  await fetch(`/api/v1/workers/${id}/${action}`, {
    method: "POST", headers: {"content-type": "application/json"}, body: "{}"});
  loadWorkers();
}
async function wkDetail(id) {
  const d = await api(`/workers/${id}`);
  document.getElementById("wk-detail").innerHTML = `<div class="card">
    <p><b>${d.display_name}</b> · host <code>${d.inventory.hostname || "unknown"}</code>
       (${d.operating_system || "?"}) ·
       cert <code>${(d.cert_fingerprint||"").slice(0,16)}</code></p>
    <p class="viz-meta">roles: ${d.roles.join(", ")} · reservations:
       ${d.reservations.control_plane_cpu_threads} cp-threads,
       ${d.reservations.os_cpu_threads} os-threads</p>
    <p>recent events: ${(d.recent_events||[]).slice(0,6)
      .map(e => `${e.category}/${e.event_type}`).join(", ") || "none"}</p></div>`;
}
window.wkAction = wkAction; window.wkDetail = wkDetail;

function onelinerText(token) {
  const base = `curl -fsSL ${location.origin}/install/agent.sh | bash`;
  return token ? `${base} -s -- --token ${token}` : base;
}
function onelinerTextWin(token) {
  const run = `powershell -ExecutionPolicy Bypass -c "irm ${location.origin}/install/agent.ps1 | iex"`;
  return token
    ? `powershell -ExecutionPolicy Bypass -c "$env:WARP_FORGE_ENROLL_TOKEN='${token}'; irm ${location.origin}/install/agent.ps1 | iex"`
    : run;
}
function renderOneliner(token) {
  document.getElementById("wk-oneliner").textContent = onelinerText(token);
  document.getElementById("wk-oneliner-win").textContent = onelinerTextWin(token);
}

document.getElementById("wk-token").addEventListener("click", async () => {
  const t = await (await fetch("/api/v1/workers/enrollment-tokens", {
    method: "POST", headers: {"content-type":"application/json"}, body: "{}"})).json();
  document.getElementById("wk-token-out").textContent =
    `token (shown once, expires ${new Date(t.expires_at).toLocaleTimeString()}): ${t.token}`;
  renderOneliner(t.token);
});

for (const [btn, src] of [["wk-copy", "wk-oneliner"], ["wk-copy-win", "wk-oneliner-win"]]) {
  document.getElementById(btn).addEventListener("click", async () => {
    const text = document.getElementById(src).textContent;
    try {
      await navigator.clipboard.writeText(text);
      document.getElementById("wk-copy-out").textContent = "copied";
    } catch {
      document.getElementById("wk-copy-out").textContent = "select and copy manually";
    }
    setTimeout(() => { document.getElementById("wk-copy-out").textContent = ""; }, 3000);
  });
}
document.getElementById("wk-dispatch").addEventListener("click", async () => {
  const r = await (await fetch("/api/v1/scheduler/dispatch", {method:"POST"})).json();
  document.getElementById("wk-token-out").textContent =
    `dispatch: ${r.length} job(s) evaluated`;
  loadWorkers();
});

async function loadJobs() {
  const jobs = await api("/jobs");
  document.querySelector("#jb-list tbody").innerHTML = jobs.map(j =>
    `<tr><td><code>${j.id.slice(0,8)}</code></td><td>${j.job_type}</td>` +
    statusCell(j.status) + `<td>${j.placement}</td><td>${j.attempts}</td>` +
    `<td><button onclick="jbDetail('${j.id}')">attempts</button></td></tr>`).join("")
    || `<tr><td colspan="6">no fabric jobs yet</td></tr>`;
  document.getElementById("jb-refresh").onclick = loadJobs;
}
async function jbDetail(id) {
  const d = await api(`/jobs/${id}`);
  const tree = (d.attempts||[]).map((a,i) =>
    `${i === d.attempts.length-1 ? "└──" : "├──"} ${a.id.slice(0,8)} on ${a.worker_host_id.slice(0,8)}
    ${a.status}${a.failure_category ? ": "+a.failure_category : ""}`).join("\n");
  document.getElementById("jb-detail").innerHTML =
    `<div class="card"><p><b>Job ${id.slice(0,8)}</b> — ${d.status}</p>
     <pre>${tree || "no attempts"}</pre></div>`;
}
window.jbDetail = jbDetail;

// -------------------------------------------------------------------- sage
// The director's view of the governed research loop.  Research-surface writes
// carry a fresh idempotency key; admin decisions go to the separate
// /sage-admin surface, exactly mirroring the API's trust split.
//
// SECURITY: this tab intentionally displays *untrusted model output*
// (hypothesis statements, rationales, claim text).  Every model- or
// user-sourced string MUST pass through esc() before reaching innerHTML —
// hostile planner output is stored verbatim by design and must stay inert
// here too.
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const directorName = () =>
  document.getElementById("sg-director").value.trim() || "ui-director";
const sagePost = (p, body) => fetch(`/api/v1/sage${p}`, {
  method: "POST",
  headers: { "content-type": "application/json",
             "x-idempotency-key": crypto.randomUUID() },
  body: body ? JSON.stringify(body) : "{}",
}).then(async r => ({ ok: r.ok, status: r.status, body: await r.json() }));
const sageAdmin = (p, decision) => fetch(`/api/v1/sage-admin${p}`, {
  method: "POST", headers: { "content-type": "application/json" },
  body: JSON.stringify({ decision: decision || "approve",
                         decided_by: directorName(), notes: "" }),
}).then(r => r.json());

async function loadSage() {
  const [programs, approvals, configs] = await Promise.all([
    api("/sage/programs"), api("/sage-admin/approvals"),
    api("/matter/configurations?limit=30"),
  ]);
  document.querySelector("#sg-approvals tbody").innerHTML = approvals.map(a =>
    `<tr><td><code>${a.program_id.slice(0,12)}</code></td><td>${esc(a.action)}</td>
     <td><code>${(a.target_hash||"").slice(0,12)}</code></td><td>R${a.risk_class}</td>
     <td class="viz-meta">${esc((a.reason||"").slice(0,80))}</td>
     <td><button onclick="sgDecide('${a.id}','approve')">approve</button>
         <button onclick="sgDecide('${a.id}','reject')">reject</button></td></tr>`)
    .join("") || `<tr><td colspan="6">no pending approvals</td></tr>`;
  document.getElementById("sg-config").innerHTML = configs
    .filter(c => c.generation === 0)
    .map(c => `<option value="${c.id}">${esc(c.name)} (${c.id.slice(0,12)})</option>`)
    .join("") || `<option value="">— create a matter configuration first —</option>`;
  document.querySelector("#sg-list tbody").innerHTML = programs.map(p =>
    `<tr><td><code>${p.id.slice(0,12)}</code></td><td>${esc(p.name)}</td>` +
    statusCell(p.status) +
    `<td>L${p.policy.level}</td>
     <td>${p.budget.usage.model_tokens}</td>
     <td>${p.budget.usage.loop_iterations}/${p.policy.max_loop_iterations}</td>
     <td><button onclick="sgAdminAct('${p.id}','activate')">activate</button>
         <button onclick="sgAdminAct('${p.id}','pause')">pause</button>
         <button onclick="sgAdminAct('${p.id}','resume')">resume</button>
         <button onclick="sgRun('${p.id}')">start run</button>
         <button onclick="sgDetail('${p.id}')">detail</button></td></tr>`)
    .join("") || `<tr><td colspan="7">no research programs yet</td></tr>`;
}

async function sgAdminAct(id, action) {
  const r = await sageAdmin(`/programs/${id}/${action}`);
  if (r.detail) sgFlash(r.detail);
  loadSage();
}
async function sgDecide(id, decision) {
  const r = await sageAdmin(`/approvals/${id}/decide`, decision);
  if (r.detail) sgFlash(r.detail);
  loadSage();
}
async function sgReview(id, decision) {
  await sageAdmin(`/hypotheses/${id}/review`, decision);
  loadSage();
}
async function sgRun(id) {
  const r = await sagePost(`/programs/${id}/runs`);
  if (!r.ok) { sgFlash(r.body.detail); return; }
  await sgStep(r.body.run.id, id);
}
async function sgStep(runId, programId) {
  const r = await fetch(`/api/v1/sage/runs/${runId}/step`, { method: "POST" })
    .then(res => res.json());
  // Surface what the run is waiting for (or how it ended) — the gates and
  // pause states must be visible, not discovered by refreshing tables.
  sgFlash(r.waiting_for
    ? `run ${runId.slice(0,8)} waiting for: ${r.waiting_for}`
    : `run ${runId.slice(0,8)} → ${r.run.state}` +
      (r.run.stop_reason ? ` — ${r.run.stop_reason}` : ""));
  sgDetail(programId);
  loadSage();
}
function sgFlash(msg) {
  document.getElementById("sg-status").textContent =
    typeof msg === "string" ? msg : JSON.stringify(msg);
}

async function sgDetail(id) {
  const [prog, hyps, runs, claims, decisions] = await Promise.all([
    api(`/sage/programs/${id}`), api(`/sage/programs/${id}/hypotheses`),
    api(`/sage/programs/${id}/runs`), api(`/sage/programs/${id}/claims`),
    api(`/sage/programs/${id}/decisions`),
  ]);
  const hypRows = hyps.map(h => `<p>
    <span class="status-${h.status === "supported" ? "passed" : "inconclusive"}">[${esc(h.status)}]</span>
    ${esc(h.statement.slice(0, 110))}…
    ${h.status === "proposed"
      ? `<button onclick="sgReview('${h.id}','approve')">approve</button>
         <button onclick="sgReview('${h.id}','reject')">reject</button>` : ""}</p>`)
    .join("") || "<p class='viz-meta'>none — start a run to have the planner propose one</p>";
  const runRows = runs.map(r => `<p><code>${r.id.slice(0,12)}</code>
    [${esc(r.state)}] iter ${r.iteration}
    ${r.stop_reason ? `— <span class="viz-meta">${esc(r.stop_reason)}</span>` : ""}
    <button onclick="sgStep('${r.id}','${id}')">step</button></p>`)
    .join("") || "<p class='viz-meta'>no runs</p>";
  const claimRows = (await Promise.all(claims.map(async c => {
    const d = await api(`/sage/claims/${c.id}`);
    // The repeat outcome is a coordinator-computed record, but it is rendered
    // beside model-authored text — escape everything, no exceptions.
    const rep = d.reproduction;
    const repLine = rep
      ? `<br><span class="viz-meta">repeat (rel ${esc(rep.tolerance.relative)} /
         abs ${esc(rep.tolerance.absolute)}): ${rep.agrees
           ? "reproduced — promoted to level 2"
           : `did NOT reproduce — ${esc(rep.failure ||
               rep.mismatches.slice(0, 4).join(", "))}`}</span>`
      : (c.level === 1
        ? ` <button onclick="sgRepeat('${c.id}','${id}')">repeat → level 2</button>`
        : "");
    return `<p><b>Level ${c.level}</b> ${esc(c.statement.slice(0, 110))}…
      <span class="viz-meta">[${esc(c.status)}]</span>${repLine}<br>
      <span class="viz-meta">evidence: ${d.evidence.map(e =>
        `${esc(e.relationship)}→<code>${esc(e.source_id.slice(0,10))}</code>`).join(", ")}
      · limitations: ${esc(c.limitations.join("; "))}
      · missing for L${d.next_level}: ${esc(d.missing_for_next_level.join(", "))}</span></p>`;
  }))).join("") || "<p class='viz-meta'>no claims</p>";
  document.getElementById("sg-detail").innerHTML = `<div class="card">
    <p><b>${esc(prog.name)}</b> <code>${prog.id.slice(0,12)}</code> — ${esc(prog.status)}
       · summary v${prog.summary_version}: <span class="viz-meta">
       ${esc(prog.current_summary || "—")}</span></p>
    <h4>Hypotheses</h4>${hypRows}
    <h4>Runs</h4>${runRows}
    <h4>Claims</h4>${claimRows}
    <h4>Decision trail (${decisions.length})</h4>
    <p class="viz-meta">${esc(decisions.map(d => d.decision_type).join(" → ")) || "—"}</p>
  </div>`;
}
// Re-run the claim's plan and let the coordinator decide, in code, whether the
// observables reproduce within the declared tolerance.  The UI never asserts
// the verdict — it reports what the server computed.
async function sgRepeat(claimId, programId) {
  sgFlash(`repeating claim ${claimId.slice(0,8)} — re-running both analyses…`);
  const r = await sagePost(`/claims/${claimId}/repeat`, {});
  if (!r.ok) { sgFlash(r.body.detail); return; }
  const out = r.body.repeat;
  sgFlash(out.promoted
    ? `claim ${claimId.slice(0,8)} reproduced within tolerance → level ${out.level_after}`
    : `claim ${claimId.slice(0,8)} did NOT reproduce — ${out.failure ||
       out.mismatches.join(", ")} (recorded as counterevidence)`);
  sgDetail(programId);
}

window.sgAdminAct = sgAdminAct; window.sgDecide = sgDecide;
window.sgReview = sgReview; window.sgRun = sgRun;
window.sgStep = sgStep; window.sgDetail = sgDetail; window.sgRepeat = sgRepeat;

// Remember the director's name across sessions (client-side convenience;
// the trust model is still localhost/no-auth — see the runbook).
{
  const el = document.getElementById("sg-director");
  el.value = localStorage.getItem("sage-director") || "ui-director";
  el.addEventListener("change", () =>
    localStorage.setItem("sage-director", el.value.trim()));
}

document.getElementById("sg-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const config = document.getElementById("sg-config").value;
  if (!config) { sgFlash("create a matter configuration first (Matter tab)"); return; }
  const r = await sagePost("/programs", {
    name: document.getElementById("sg-name").value,
    objective: document.getElementById("sg-objective").value,
    autonomy_level: Number(document.getElementById("sg-level").value),
    allowed_matter_versions: [config],
    allowed_mutation_operators: ["alter_separation"],
    budget_limits: { model_tokens: 200000 },
  });
  sgFlash(r.ok ? `created ${r.body.program.id.slice(0,12)} — activate it, then start a run`
               : r.body.detail);
  loadSage();
});

// ------------------------------------------------------------------- init
const loaders = { dashboard: loadDashboard, metrics: loadMetrics,
                  builder: loadBuilder, results: loadResults, matter: loadMatter,
                  workers: loadWorkers, jobs: loadJobs, sage: loadSage };
function load(view) { (loaders[view] || (() => {}))(); }

// hash routing: #metrics, #builder, #results
const initial = location.hash.slice(1);
if (loaders[initial]) {
  document.querySelector(`nav button[data-view="${initial}"]`).click();
} else {
  load("dashboard");
}
setInterval(() => {
  if (!document.getElementById("view-dashboard").classList.contains("hidden")) loadDashboard();
}, 5000);
