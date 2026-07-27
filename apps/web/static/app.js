"use strict";
// Every JSON read goes through here. Failures surface in the error strip
// instead of dissolving into an empty page; callers that *expect* a miss
// (e.g. no results bundle yet) pass quiet to keep the strip calm. The parsed
// body is still returned either way — existing callers inspect error bodies.
const api = (p, { quiet = false } = {}) =>
  fetch(`/api/v1${p}`).then(async r => {
    if (!r.ok && !quiet) {
      let detail = "";
      try { detail = JSON.stringify((await r.clone().json()).detail ?? ""); }
      catch { /* non-JSON error body */ }
      flashError(`API ${r.status} on ${p}${detail ? ` — ${detail}` : ""}`);
    }
    return r.json();
  }, err => {
    if (!quiet) flashError(`network error on ${p} — ${err.message}`);
    throw err;
  });

let errTimer = null;
function flashError(msg) {
  const el = document.getElementById("err-strip");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(errTimer);
  errTimer = setTimeout(() => el.classList.add("hidden"), 8000);
}

// ------------------------------------------------------------- navigation
// The location hash is the single source of truth for what is showing, so a
// browser refresh returns you to the page you were on and back/forward work.
// Clicking only *sets* the hash; the hashchange handler does the actual
// switching, so both routes agree. Routes are hierarchical:
//   #home | #sage                       plain views
//   #experiments[/<section>[/<tab>]]    one stacked section per experiment
//                                       type, each with its own tab strip
//   #admin[/<tab>]                      operator surface (workers, jobs)
// Legacy one-segment hashes from the 8-tab layout (#builder, #workers, …)
// are rewritten in place so old bookmarks keep working.
// Selectors are scoped: `header nav` owns the top level and
// `.tabstrip[data-group]` the section strips — SAGE's #sg-subnav keeps its
// own handler, and an unscoped `nav button` selector would wire it to the
// router and hide every view on click.

const LEGACY_ROUTES = {
  dashboard: "home",
  metrics: "experiments/spacetime-geometry/library",
  builder: "experiments/spacetime-geometry/new-run",
  results: "experiments/spacetime-geometry/results",
  matter: "experiments/matter/configurations",
  workers: "admin/workers",
  jobs: "admin/jobs",
};
const SECTION_GROUP = { "spacetime-geometry": "geometry", "matter": "matter" };
const GROUP_SECTION = { geometry: "spacetime-geometry", matter: "matter" };
const PANE_DEFAULT = { geometry: "library", matter: "configurations", admin: "workers" };
const activePane = { ...PANE_DEFAULT };
let currentTop = null;       // view shown before this route change, for arrival checks
let currentSection = null;   // experiments section last scrolled to / named in the hash

function setPane(group, pane, { load = true } = {}) {
  if (!document.getElementById(`pane-${group}-${pane}`)) pane = PANE_DEFAULT[group];
  activePane[group] = pane;
  document.querySelectorAll(`.tabstrip[data-group="${group}"] button`).forEach(b =>
    b.classList.toggle("active", b.dataset.pane === pane));
  document.querySelectorAll(`.pane[data-group="${group}"]`).forEach(p =>
    p.classList.toggle("hidden", p.id !== `pane-${group}-${pane}`));
  // Return the loader's promise so callers can wait for the pane to fill in.
  return load ? Promise.resolve((PANE_LOADERS[`${group}:${pane}`] || (() => {}))())
              : Promise.resolve();
}

function applyRoute() {
  let raw = location.hash.slice(1);
  if (LEGACY_ROUTES[raw]) {
    history.replaceState(null, "", `#${LEGACY_ROUTES[raw]}`);
    raw = LEGACY_ROUTES[raw];
  }
  const parts = raw.split("/").filter(Boolean);
  let top = parts[0] || "home";
  if (!document.getElementById(`view-${top}`)) {
    // Unknown top-level hash: show Home and normalize the URL so refresh and
    // shareable links do not keep a dead fragment.
    if (raw) history.replaceState(null, "", "#home");
    top = "home";
  }
  document.querySelectorAll("header nav button").forEach(b =>
    b.classList.toggle("active", b.dataset.view === top));
  document.querySelectorAll(".view").forEach(v =>
    v.classList.toggle("hidden", v.id !== `view-${top}`));
  const arrived = currentTop !== top;
  currentTop = top;

  if (top === "experiments") {
    const group = SECTION_GROUP[parts[1]];
    if (group && parts[2]) activePane[group] = parts[2];
    // Both sections are on the page; refresh only what this route names —
    // a tab click in one section must not reload the other, but plain
    // #experiments (or first arrival) refreshes everything visible.
    const loads = Object.keys(GROUP_SECTION).map(g =>
      setPane(g, activePane[g], { load: arrived || g === group || !parts[1] }));
    // Deep links into a stacked section land on it, not on the page top —
    // after the loaders settle (scrolling earlier, before sections above
    // inflate, left the viewport pointing somewhere else). Scroll whenever
    // the *section* changes, not only when the top-level view arrives:
    // #experiments/geometry/... → #experiments/matter/... while already on
    // Experiments would otherwise flip the matter pane below the fold with
    // no scroll. Same-section tab clicks (library → new-run) leave the
    // viewport alone.
    const sectionChanged = Boolean(group) && (arrived || group !== currentSection);
    currentSection = group || currentSection;
    if (sectionChanged)
      Promise.allSettled(loads).then(() =>
        document.getElementById(`xsec-${group}`).scrollIntoView({ block: "start" }));
  } else if (top === "admin") {
    currentSection = null;
    if (parts[1]) activePane.admin = parts[1];
    setPane("admin", activePane.admin);
  } else {
    currentSection = null;
    (TOP_LOADERS[top] || (() => {}))();
  }
}

document.querySelectorAll("header nav button").forEach(btn => {
  btn.addEventListener("click", () => {
    // Re-clicking the current view sets no new hash, so no hashchange fires —
    // route directly so it still refreshes rather than doing nothing.
    if (location.hash.slice(1).split("/")[0] === btn.dataset.view) applyRoute();
    else location.hash = btn.dataset.view;
  });
});

document.querySelectorAll(".tabstrip[data-group] button").forEach(btn => {
  btn.addEventListener("click", () => {
    const group = btn.closest(".tabstrip").dataset.group;
    const hash = group === "admin" ? `admin/${btn.dataset.pane}`
      : `experiments/${GROUP_SECTION[group]}/${btn.dataset.pane}`;
    if (location.hash.slice(1) === hash) applyRoute();
    else location.hash = hash;
  });
});

window.addEventListener("hashchange", applyRoute);

function statusCell(s) { return `<td class="status-${s}">${s}</td>`; }

// -------------------------------------------------------------- dashboard
/** Local wall-clock rendering of a persisted UTC timestamp (which arrives
 *  with or without the Z suffix — sgTime normalises that). */
const homeTime = (s) => {
  const ms = sgTime(s);
  return ms ? new Date(ms).toLocaleString() : "—";
};

async function loadDashboard() {
  const [health, workers, queueWorkers, exps] = await Promise.all([
    api("/health"), api("/workers"), api("/queue-workers"), api("/experiments?limit=15"),
  ]);

  // checks may carry optional *_error string keys alongside the booleans;
  // only treat actual booleans as ok/FAILING so a string never reads as "ok".
  const checks = Object.entries(health.checks || {})
    .filter(([, v]) => typeof v === "boolean")
    .map(([k, v]) => `${esc(k)} ${v ? "ok" : '<span class="status-failed">FAILING</span>'}`)
    .concat(Object.entries(health.checks || {})
      .filter(([, v]) => typeof v === "string")
      .map(([k, v]) => `<span class="status-failed">${esc(k)}: ${esc(v)}</span>`))
    .join(" · ");
  document.getElementById("health").innerHTML = `
    <p>status <span class="status-${health.status === "ok" ? "passed" : "failed"}"
       >${esc(health.status)}</span> · v${esc(health.version)}</p>
    <p class="viz-meta">${checks}</p>
    <p class="viz-meta">${health.eager_mode
      ? "eager mode — experiments run synchronously in-process"
      : "queue mode — experiments run on the worker fleet"}</p>`;

  const sage = health.sage || {};
  document.getElementById("home-sage").innerHTML = `
    <p>provider <code>${esc(sage.provider || "—")}</code> ·
       ${esc(sage.programs ?? 0)} program(s)</p>
    <p>${sage.pending_approvals
      ? `<a href="#sage"><b>${esc(sage.pending_approvals)} approval(s) waiting
         for your decision</b></a>`
      : `<span class="viz-meta">no approvals waiting</span>`}</p>`;

  const fleetLines = workers.map(w => `<p>${esc(w.display_name)}
      <span class="status-${w.state === "ready" ? "passed" : "inconclusive"}"
      >[${esc(w.state)}]</span>
      <span class="viz-meta">${esc(w.tags.join(", "))}</span></p>`).join("");
  const queueLines = queueWorkers.map(w =>
    `<p class="viz-meta">celery:${esc(w.kind)} ${esc(w.id)}</p>`).join("");
  document.getElementById("workers").innerHTML =
    ((fleetLines + queueLines) || "<p class='viz-meta'>no workers registered</p>")
    + `<p class="viz-meta"><a href="#admin/workers">manage →</a></p>`;

  // The feed is the cross-type activity surface: every row deep-links into
  // its result view (via the same follow used by a fresh submission).
  const empty = document.getElementById("home-empty");
  const tbody = document.querySelector("#dash-experiments tbody");
  if (!exps.length) {
    empty.classList.remove("hidden");
    empty.innerHTML = `No experiments yet. Browse the
      <a href="#experiments/spacetime-geometry/library">metric library</a>, or
      <button onclick="runMetric('schwarzschild')">run your first —
      Schwarzschild</button> (a known answer: every validation should pass).`;
    tbody.innerHTML = "";
  } else {
    empty.classList.add("hidden");
    tbody.innerHTML = exps.map(e =>
      `<tr class="rowlink" onclick='followExperiment(${JSON.stringify(e.id)})'>
       <td>${esc(e.metric_name)}</td>` + statusCell(e.status) +
      `<td>${esc(homeTime(e.created_at))}</td>
       <td><code>${e.id.slice(0, 12)}</code></td></tr>`).join("");
  }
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
        <p><button onclick='runMetric(${JSON.stringify(m.name)})'>Run this metric</button></p>
       </div>`).join("");
}

// Cross-tab handoffs within the geometry section: "Run this metric"
// preselects the builder, and a fresh submission follows itself into
// Runs & Results. Each is consumed exactly once by its target loader.
let builderPreselect = null;
let resultsPreselect = null;

function runMetric(name) {
  builderPreselect = name;
  const target = "experiments/spacetime-geometry/new-run";
  if (location.hash.slice(1) === target) applyRoute(); else location.hash = target;
}
window.runMetric = runMetric;

function followExperiment(id) {
  resultsPreselect = id;
  const target = "experiments/spacetime-geometry/results";
  if (location.hash.slice(1) === target) applyRoute(); else location.hash = target;
}

// ---------------------------------------------------------------- builder
let metricCache = [];
async function loadBuilder() {
  metricCache = await api("/metrics");
  const sel = document.getElementById("b-metric");
  sel.innerHTML = metricCache.filter(m => !m.error)
    .map(m => `<option value="${m.name}">${m.name}</option>`).join("");
  if (builderPreselect) {
    const wanted = builderPreselect;
    builderPreselect = null;
    if ([...sel.options].some(o => o.value === wanted)) sel.value = wanted;
  }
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
  // Per-metric sampling window from the definition YAML (e.g. the
  // Schwarzschild exterior). Fallback for metrics without one: vary the
  // 2nd and 3rd coordinates over a symmetric window.
  const dg = m.default_grid;
  const fallbackFix = { t: "0", z: "0", phi: "0", theta: "1.5708" };
  document.getElementById("b-grid").innerHTML = m.coordinates.map((c, i) => {
    const varying = dg ? c in dg.vary : (i === 1 || i === 2);
    const value = dg
      ? (varying ? `${dg.vary[c][0]}:${dg.vary[c][1]}` : `${dg.fix[c] ?? 0}`)
      : (varying ? "-2:2" : (fallbackFix[c] ?? "0"));
    return `<label>${c}
      <select data-coord="${c}" class="grid-mode">
        <option value="vary" ${varying ? "selected" : ""}>vary</option>
        <option value="fix" ${varying ? "" : "selected"}>fix</option>
      </select>
      <input type="text" data-range="${c}" value="${value}" size="8">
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
  if (!r.ok) { st.textContent = `error: ${JSON.stringify(j.detail)}`; return; }
  st.textContent = `submitted ${j.id.slice(0, 12)} (${j.status}) — opening results…`;
  followExperiment(j.id);
});

// ---------------------------------------------------------------- results
async function loadResults() {
  const exps = await api("/experiments?limit=50");
  const sel = document.getElementById("r-select");
  sel.innerHTML = exps.map(e =>
    `<option value="${e.id}">${e.metric_name} · ${e.id.slice(0, 12)} · ${e.status}</option>`).join("");
  if (resultsPreselect) {
    // A just-submitted experiment may not be in the listing yet (async
    // stack): pin a placeholder option so it is selectable immediately —
    // the poll below fills in the real label as soon as the record lands.
    if (![...sel.options].some(o => o.value === resultsPreselect))
      sel.insertAdjacentHTML("afterbegin", `<option value="${resultsPreselect}">
        ${resultsPreselect.slice(0, 12)} · just submitted</option>`);
    sel.value = resultsPreselect;
    resultsPreselect = null;
  }
  sel.onchange = renderResult;
  document.getElementById("r-refresh").onclick = renderResult;
  if (sel.value) renderResult();
}

// Live-follow a run: while the selected experiment is still pending, queued
// or running, re-render every 2 s. One timer only, re-armed per render; it
// dies the moment the results pane is hidden or the selection changes, so
// navigating away never leaves a background poll running.
let resultPollTimer = null;
function scheduleResultPoll(id, status) {
  clearTimeout(resultPollTimer);
  if (!["pending", "queued", "running"].includes(status)) return;
  resultPollTimer = setTimeout(() => {
    if (document.getElementById("pane-geometry-results").classList.contains("hidden")) return;
    if (document.getElementById("r-select").value !== id) return;
    renderResult();
  }, 2000);
}

async function renderResult() {
  const id = document.getElementById("r-select").value;
  if (!id) return;
  document.getElementById("r-export").href = `/api/v1/experiments/${id}/export`;
  const [exp, validations] = await Promise.all([
    api(`/experiments/${id}`), api(`/experiments/${id}/validations`),
  ]);
  if (!exp || typeof exp !== "object" || !exp.id || !exp.status) {
    document.getElementById("r-meta").textContent =
      `experiment ${id.slice(0, 12)} not available yet — retrying…`;
    // Clear the prior experiment's interpretability chrome so a stale
    // verdict/heatmap does not linger while we poll for this id.
    document.getElementById("r-verdict").classList.add("hidden");
    document.getElementById("r-verdict").textContent = "";
    drawHeatmap(null);
    scheduleResultPoll(id, "pending");  // keep polling
    return;
  }
  // Keep the picker's label in step with the status the poll just fetched.
  const opt = [...document.getElementById("r-select").options].find(o => o.value === id);
  if (opt) opt.textContent = `${exp.metric_name} · ${id.slice(0, 12)} · ${exp.status}`;
  scheduleResultPoll(id, exp.status);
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
  try { viz = await api(`/experiments/${id}/visualizations`, { quiet: true }); }
  catch (e) { /* no bundle */ }
  document.getElementById("r-warnings").innerHTML =
    (viz.warnings || []).map(w => `<p>⚠ ${esc(w)}</p>`).join("");

  const ec = viz.energy_conditions;
  document.querySelector("#r-ec tbody").innerHTML = ec
    ? Object.values(ec).map(c =>
        `<tr><td title="${esc(EC_TIP[c.condition] || "")}">${c.condition}</td>` + statusCell(c.status) +
        `<td>${c.min_value !== null ? Number(c.min_value).toExponential(3) : "—"}</td>` +
        `<td>${c.violation_fraction !== null
              ? (100 * c.violation_fraction).toFixed(1) + "%" : "—"}</td>` +
        `<td>${c.tolerance}</td></tr>`).join("")
    : `<tr><td colspan="5">no energy-condition analysis for this experiment</td></tr>`;

  renderVerdict(exp, validations, ec);
  drawHeatmap(viz.fields && viz.fields.eulerian_energy_density);
}

const EC_TIP = {
  NEC: "Null energy condition — the weakest requirement: light-ray observers never measure negative energy flux. Violating it requires exotic matter.",
  WEC: "Weak energy condition — every observer measures non-negative energy density. Implies NEC.",
  SEC: "Strong energy condition — gravity is attractive on average. The least fundamental: ordinary dark energy already violates it.",
  DEC: "Dominant energy condition — energy never flows faster than light. Implies WEC.",
};

// Plain-language verdict rendered above the evidence tables. It only
// compresses what those tables already say, and keeps the platform's honesty
// rules: sampling is never called proof, failures are named, nothing masked.
function renderVerdict(exp, validations, ec) {
  const el = document.getElementById("r-verdict");
  el.classList.remove("hidden");
  if (exp.status === "failed") {
    el.className = "banner bad";
    el.innerHTML = `<b>This run failed.</b> ${esc(exp.error || "No error was recorded.")}
      Nothing below is a result.`;
    return;
  }
  if (exp.status !== "completed") {
    el.className = "banner";
    el.innerHTML = `This experiment is <b>${esc(exp.status)}</b> — the view
      refreshes every 2 s until it finishes.`;
    return;
  }
  const lines = [];
  let cls = "ok";
  const bad = validations.filter(v =>
    v.status === "failed" || v.status === "computation_failed");
  const shaky = validations.filter(v => v.status === "inconclusive");
  if (!validations.length) {
    lines.push("No validation checks were recorded for this run.");
    cls = "warn";
  } else if (bad.length) {
    lines.push(`<b>${bad.length} of ${validations.length} validation checks
      failed</b> (${esc(bad.map(v => v.validation_type).join(", "))}) — treat
      this result as unreliable.`);
    cls = "bad";
  } else {
    lines.push(`All ${validations.length} validation checks passed`
      + (shaky.length ? ` (${shaky.length} inconclusive)` : "") + ".");
  }
  const conds = ec ? Object.values(ec) : [];
  const violated = conds.filter(c => c.status === "confirmed_violation");
  const clean = conds.filter(c => c.status === "no_violation_detected");
  if (violated.length) {
    const worst = Math.max(...violated.map(c => c.violation_fraction || 0));
    lines.push(`⚠ <b>${esc(violated.map(c => c.condition).join(", "))}
      violated</b> on up to ${(100 * worst).toFixed(1)}% of sampled grid
      points — producing this geometry would require <b>exotic matter</b>
      (locally negative energy density; blue regions in the map below).`);
    if (cls === "ok") cls = "warn";
  } else if (clean.length) {
    lines.push(`No energy-condition violations detected
      (${esc(clean.map(c => c.condition).join(", "))}) on this grid —
      sampling, not a proof.`);
  } else if (conds.length) {
    lines.push(`Energy-condition sampling was inconclusive on this grid
      (not enough clean samples to say anything either way) — details in
      the table below.`);
    if (cls === "ok") cls = "warn";
  }
  el.className = `banner ${cls}`;
  el.innerHTML = lines.join("<br>");
}

// Margins host the axes (left/bottom) and the colorbar (right).
const HEAT_M = { left: 62, top: 12, right: 96, bottom: 42 };
let heatState = null;   // geometry + data of the last drawn field, for hover

/** Diverging map shared by the field and the colorbar: t ∈ [−1, 1],
 *  blue < 0 ≤ red. */
const heatColor = (t) => [
  t > 0 ? 200 : 255 + t * 175,
  235 - Math.abs(t) * 160,
  t < 0 ? 200 : 255 - t * 175,
];

function drawHeatmap(field) {
  const canvas = document.getElementById("r-heatmap");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const meta = document.getElementById("r-viz-meta");
  document.getElementById("r-hover").innerHTML = "&nbsp;";
  heatState = null;
  if (!field) {
    meta.textContent = "no 2-D energy-density field available for this experiment";
    return;
  }
  // values[i][j]: i runs over the first varying coordinate, j over the
  // second. Drawn in the conventional reading — first axis across (min→max,
  // left→right), second axis up (min at the bottom).
  const vals = field.values, names = Object.keys(field.axes || {});
  if (!vals || !vals.length || !vals[0] || !vals[0].length
      || names.length < 2 || !field.axes[names[0]] || !field.axes[names[1]]) {
    meta.textContent = "energy-density field is present but incomplete (no 2-D grid)";
    return;
  }
  const n0 = vals.length, n1 = vals[0].length;
  const ax0 = field.axes[names[0]], ax1 = field.axes[names[1]];
  let lo = Infinity, hi = -Infinity;
  for (const row of vals) for (const v of row) if (v !== null) {
    lo = Math.min(lo, v); hi = Math.max(hi, v);
  }
  const amax = Math.max(Math.abs(lo), Math.abs(hi), 1e-300);
  meta.textContent =
    `range [${lo.toExponential(3)}, ${hi.toExponential(3)}] · ${field.units} · ` +
    `resolution ${n0}×${n1} · solver ${field.solver_backend} · ` +
    `params ${JSON.stringify(field.parameter_values)} · ` +
    `gray = non-finite (flagged, never masked) · hover for values`;

  const W = canvas.width, H = canvas.height;
  const px = HEAT_M.left, py = HEAT_M.top,
        pw = W - HEAT_M.left - HEAT_M.right, ph = H - HEAT_M.top - HEAT_M.bottom;
  const img = ctx.createImageData(n0, n1);
  for (let j = 0; j < n1; j++) for (let i = 0; i < n0; i++) {
    const v = vals[i][j], k = 4 * ((n1 - 1 - j) * n0 + i);
    if (v === null) { img.data[k] = img.data[k+1] = img.data[k+2] = 128; }
    else {
      const [r, g, b] = heatColor(Math.max(-1, Math.min(1, v / amax)));
      img.data[k] = r; img.data[k+1] = g; img.data[k+2] = b;
    }
    img.data[k+3] = 255;
  }
  const off = new OffscreenCanvas(n0, n1);
  off.getContext("2d").putImageData(img, 0, 0);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(off, px, py, pw, ph);

  // Axes: frame plus min/mid/max ticks taken from the actual coordinate
  // arrays — labels report what was computed, not a rescaled abstraction.
  const css = getComputedStyle(document.documentElement);
  const fgCol = css.getPropertyValue("--fg").trim() || "#222";
  const mutedCol = css.getPropertyValue("--muted").trim() || "#777";
  ctx.strokeStyle = mutedCol; ctx.fillStyle = fgCol;
  ctx.lineWidth = 1; ctx.font = "11px system-ui, sans-serif";
  ctx.strokeRect(px + 0.5, py + 0.5, pw, ph);
  const t3 = (a) => [a[0], a[Math.floor(a.length / 2)], a[a.length - 1]];
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  t3(ax0).forEach((v, k) => {
    const x = px + (k / 2) * pw;
    ctx.beginPath(); ctx.moveTo(x, py + ph); ctx.lineTo(x, py + ph + 4); ctx.stroke();
    ctx.fillText(sgNum(v), x, py + ph + 7);
  });
  ctx.fillText(names[0], px + pw / 2, py + ph + 24);
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  t3(ax1).forEach((v, k) => {
    const y = py + ph - (k / 2) * ph;
    ctx.beginPath(); ctx.moveTo(px, y); ctx.lineTo(px - 4, y); ctx.stroke();
    ctx.fillText(sgNum(v), px - 7, y);
  });
  ctx.save();
  ctx.translate(16, py + ph / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(names[1], 0, 0);
  ctx.restore();

  // Colorbar: the exact display mapping, labelled at +max / 0 / −max.
  const cbx = W - HEAT_M.right + 24, cbw = 14;
  for (let yy = 0; yy < ph; yy++) {
    const [r, g, b] = heatColor(1 - 2 * (yy / (ph - 1)));
    ctx.fillStyle = `rgb(${r},${g},${b})`;
    ctx.fillRect(cbx, py + yy, cbw, 1);
  }
  ctx.strokeStyle = mutedCol;
  ctx.strokeRect(cbx + 0.5, py + 0.5, cbw, ph);
  ctx.fillStyle = fgCol; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  ctx.fillText(`+${amax.toExponential(1)}`, cbx + cbw + 5, py + 6);
  ctx.fillText("0", cbx + cbw + 5, py + ph / 2);
  ctx.fillText(`−${amax.toExponential(1)}`, cbx + cbw + 5, py + ph - 6);

  heatState = { vals, ax0, ax1, names, n0, n1, px, py, pw, ph };
}

// One hover readout, bound once: canvas pixel → grid cell → coordinates and
// the actual stored value (non-finite shown as such, matching the gray cells).
{
  const canvas = document.getElementById("r-heatmap");
  const hover = document.getElementById("r-hover");
  canvas.addEventListener("mousemove", (ev) => {
    if (!heatState) return;
    const rect = canvas.getBoundingClientRect();
    const x = (ev.clientX - rect.left) * (canvas.width / rect.width);
    const y = (ev.clientY - rect.top) * (canvas.height / rect.height);
    const { vals, ax0, ax1, names, n0, n1, px, py, pw, ph } = heatState;
    const i = Math.floor(((x - px) / pw) * n0);
    const j = n1 - 1 - Math.floor(((y - py) / ph) * n1);
    if (i < 0 || i >= n0 || j < 0 || j >= n1) { hover.innerHTML = "&nbsp;"; return; }
    const v = vals[i][j];
    hover.textContent = `${names[0]} = ${sgNum(ax0[i])} · ${names[1]} = ${sgNum(ax1[j])}`
      + ` · ρ = ${v === null ? "non-finite" : Number(v).toExponential(4)}`;
  });
  canvas.addEventListener("mouseleave", () => { hover.innerHTML = "&nbsp;"; });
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
      const c = await api(`/matter/configurations/${id}/compare-parent`, { quiet: true });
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
    const actions = ["approve", "drain", "pause", "resume", "quarantine", "revoke"]
      .map(a => `<button onclick="wkAction('${w.id}','${a}')">${a}</button>`).join("");
    // Deletion is a records operation, refused server-side only while a host
    // is still serving or holds open leases. Jobs it ran keep their own
    // provenance snapshot and stay readable through the job/experiment.
    const del = `<button onclick="wkDelete('${w.id}','${esc(w.display_name)}')">delete</button>`;
    return `<tr><td><code>${w.id.slice(0,8)}</code> ${w.display_name}</td>` +
      `<td><code>${w.hostname}</code></td>` +
      statusCell(w.state) + `<td>${w.tags.join(", ")}</td><td>${w.architecture}</td>` +
      `<td>${w.cpu_threads ?? "—"}</td><td>${w.memory_gb ?? "—"}</td>` +
      `<td>${(w.gpus||[]).filter(Boolean).join(", ") || "—"}</td><td>${caps}</td>` +
      `<td>${w.agent_version || "—"}</td>` +
      `<td><button onclick="wkDetail('${w.id}')">detail</button> ${actions} ${del}</td></tr>`;
  }).join("");
}

async function wkAction(id, action) {
  const r = await fetch(`/api/v1/workers/${id}/${action}`, {
    method: "POST", headers: {"content-type": "application/json"}, body: "{}"});
  if (!r.ok) alert(`${action} failed: ${(await r.json()).detail || r.status}`);
  loadWorkers();
}

async function wkDelete(id, name) {
  if (!confirm(`Permanently delete worker "${name}"?\n\n` +
               `Its capabilities, leases and event history go with it — this ` +
               `cannot be undone.\n\nAny jobs it ran are unaffected: each ` +
               `attempt keeps its own provenance snapshot and stays readable ` +
               `through its experiment.\n\nRefused while the host is still ` +
               `serving or holds open leases.`)) return;
  const r = await fetch(`/api/v1/workers/${id}`, {method: "DELETE"});
  if (!r.ok) alert(`delete refused: ${(await r.json()).detail || r.status}`);
  loadWorkers();
}

async function wkPrune() {
  if (!confirm("Delete every revoked worker?\n\nHosts that are still " +
               "serving or hold open leases are skipped and reported. Jobs " +
               "these hosts ran keep their provenance and stay readable.")) return;
  const r = await fetch("/api/v1/workers/prune", {
    method: "POST", headers: {"content-type": "application/json"}, body: "{}"});
  const out = await r.json();
  const skipped = (out.skipped || []).filter(s => !/not selected/.test(s.reason));
  alert(`Deleted ${(out.deleted || []).length} worker(s).` +
        (skipped.length ? `\n\nSkipped:\n` +
          skipped.map(s => `• ${s.display_name}: ${s.reason}`).join("\n") : ""));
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
window.wkDelete = wkDelete; window.wkPrune = wkPrune;

function onelinerText(token) {
  const base = `curl -fsSL ${location.origin}/install/agent.sh | bash`;
  return token ? `${base} -s -- --token ${token}` : base;
}
function onelinerTextWin(token) {
  const run = `powershell -ExecutionPolicy Bypass -c "irm ${location.origin}/install/agent.ps1 | iex"`;
  if (!token) return run;
  // This whole line is meant to be pasted at an already-open PowerShell
  // prompt. A double-quoted -c argument is an interpolating string, so that
  // OUTER shell expands $env:WARP_FORGE_ENROLL_TOKEN itself -- to an empty
  // string, since it isn't set yet there -- before the child process ever
  // sees it. What lands in the child's -c argument is `='<token>'; irm ...`,
  // a stray leading `=` that errors out, silently dropping the token while
  // the rest of the line (the `irm ... | iex`) still runs. Single quotes
  // never interpolate, so the assignment survives to the child untouched;
  // any embedded single quote in the token (hex tokens never have one, but
  // this is the general escaping rule) is doubled per PowerShell's
  // single-quoted-string syntax.
  const escaped = token.replace(/'/g, "''");
  return `powershell -ExecutionPolicy Bypass -c '$env:WARP_FORGE_ENROLL_TOKEN=''${escaped}''; irm ${location.origin}/install/agent.ps1 | iex'`;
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

// ------------------------------------------------- provider configuration
// Admin surface only (/api/v1/sage-admin) — the research surface must never
// be able to read or rotate the credentials SAGE runs on. Secrets are
// write-only: nothing here ever receives a key back from the server, so
// there is no plaintext to leak into the DOM.

async function loadProviders() {
  const d = await api("/sage-admin/providers");
  document.getElementById("sg-provider-warning").textContent = d.warning || "";
  const sel = document.getElementById("pv-provider");
  if (!sel.dataset.filled) {
    sel.innerHTML = d.available.map(p =>
      `<option value="${esc(p)}">${esc(p)}</option>`).join("");
    sel.dataset.filled = "1";
  }
  const byName = Object.fromEntries((d.configured || []).map(c => [c.provider, c]));
  document.querySelector("#sg-providers tbody").innerHTML = d.available.map(name => {
    const c = byName[name];
    const active = name === d.active ? " ← active" : "";
    if (!c) {
      return `<tr><td><code>${esc(name)}</code>${esc(active)}</td>
        <td colspan="5" class="viz-meta">not configured${
          name === "mock" ? " (keyless; the default)" : ""}</td>
        <td><button onclick="pvTest('${esc(name)}')">test</button></td></tr>`;
    }
    const cred = c.secret.stored
      ? `··· ${esc(c.secret.last4)} <span class="viz-meta">${esc(c.secret.fingerprint)}</span>`
      : `<span class="viz-meta">none</span>`;
    return `<tr><td><code>${esc(name)}</code>${esc(active)}</td>
      <td>${esc(c.model || "—")}</td><td>${esc(c.base_url || "—")}</td>
      <td>${cred}</td><td>${c.enabled ? "yes" : "no"}</td>
      <td class="viz-meta">${esc(c.updated_at || "")} ${esc(c.updated_by || "")}</td>
      <td><button onclick="pvTest('${esc(name)}')">test</button>
          ${c.secret.stored
            ? `<button onclick="pvClearKey('${esc(name)}')">clear key</button>` : ""}
          <button onclick="pvForget('${esc(name)}')">forget</button></td></tr>`;
  }).join("");
}

function pvStatus(msg) {
  document.getElementById("pv-status").textContent = msg;
}

async function pvTest(name) {
  pvStatus(`testing ${name}…`);
  const r = await fetch(`/api/v1/sage-admin/providers/${name}/test`,
                        { method: "POST" }).then(x => x.json());
  pvStatus(r.ok ? `${name} OK — model ${r.model || "(default)"}`
                : `${name} failed: ${r.error}`);
  loadProviders();
}

async function pvClearKey(name) {
  await fetch(`/api/v1/sage-admin/providers/${name}`, {
    method: "PUT", headers: { "content-type": "application/json" },
    body: JSON.stringify({ secret: "", updated_by: directorName() }),
  });
  pvStatus(`credential cleared for ${name}`);
  loadProviders();
}

async function pvForget(name) {
  await fetch(`/api/v1/sage-admin/providers/${name}`, { method: "DELETE" });
  pvStatus(`configuration removed for ${name}`);
  loadProviders();
}
window.pvTest = pvTest; window.pvClearKey = pvClearKey; window.pvForget = pvForget;

document.getElementById("sg-provider-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const secret = document.getElementById("pv-secret").value;
  const body = {
    model: document.getElementById("pv-model").value.trim(),
    base_url: document.getElementById("pv-base").value.trim(),
    enabled: document.getElementById("pv-enabled").checked,
    updated_by: directorName(),
  };
  // Omit `secret` entirely when blank so the stored key is preserved rather
  // than cleared — clearing is a separate, explicit action.
  if (secret) body.secret = secret;
  const name = document.getElementById("pv-provider").value;
  const r = await fetch(`/api/v1/sage-admin/providers/${name}`, {
    method: "PUT", headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const j = await r.json();
  document.getElementById("pv-secret").value = "";   // never keep it in the DOM
  pvStatus(r.ok ? `saved ${name}` : `error: ${JSON.stringify(j.detail)}`);
  loadProviders();
});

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
  if (!sgData) sgRenderSub();   // show the sub-view placeholder on first paint
}

async function sgAdminAct(id, action) {
  const r = await sageAdmin(`/programs/${id}/${action}`);
  if (r.detail) sgFlash(r.detail);
  loadSage();
}
// Gate decisions must repaint the open program card too, not just the
// tables loadSage() owns — otherwise the card keeps offering approve/reject
// on a hypothesis that was already decided, with no visible feedback.
async function sgDecide(id, decision) {
  const r = await sageAdmin(`/approvals/${id}/decide`, decision);
  if (r.detail) sgFlash(r.detail);
  loadSage();
  if (sgSelected) sgDetail(sgSelected);
}
async function sgReview(id, decision) {
  await sageAdmin(`/hypotheses/${id}/review`, decision);
  loadSage();
  if (sgSelected) sgDetail(sgSelected);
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

// The whole audit surface of one program, fetched once and shared by the
// overview card and every sub-view.  Nothing here is authoritative — these are
// verbatim server reads, and every string in them may have been written by a
// model, so rendering goes through esc() without exception.
let sgSelected = null;   // program id the sub-views describe
let sgSub = "graph";     // active sub-view
let sgData = null;       // cached bundle for sgSelected

/** Tolerate an error body where a list was expected — an empty program must
 *  render empty states, never throw. */
const sgList = (v) => (Array.isArray(v) ? v : []);

async function sgFetch(id) {
  const [program, hypotheses, plans, runs, claims, critiques, approvals,
         decisions, modelRuns, toolCalls, budget, policy] = await Promise.all([
    api(`/sage/programs/${id}`), api(`/sage/programs/${id}/hypotheses`),
    api(`/sage/programs/${id}/plans`), api(`/sage/programs/${id}/runs`),
    api(`/sage/programs/${id}/claims`), api(`/sage/programs/${id}/critiques`),
    api(`/sage/programs/${id}/approvals`), api(`/sage/programs/${id}/decisions`),
    api(`/sage/programs/${id}/model-runs`), api(`/sage/programs/${id}/tool-calls`),
    api(`/sage/programs/${id}/budget`), api(`/sage/programs/${id}/policy`),
  ]);
  // Evidence links live on the claim detail, not on the claim row — the graph's
  // claim↔experiment edges come from here.
  const claimDetails = await Promise.all(
    sgList(claims).map(c => api(`/sage/claims/${c.id}`)));
  return { id, program, hypotheses: sgList(hypotheses), plans: sgList(plans),
           runs: sgList(runs), claims: sgList(claims),
           critiques: sgList(critiques), approvals: sgList(approvals),
           decisions: sgList(decisions), modelRuns: sgList(modelRuns),
           toolCalls: sgList(toolCalls), budget, policy,
           claimDetails: sgList(claimDetails) };
}

async function sgDetail(id) {
  sgSelected = id;
  sgData = await sgFetch(id);
  sgRenderOverview();
  sgRenderSub();
}

function sgRenderOverview() {
  const { program: prog, hypotheses: hyps, runs, decisions,
          claimDetails } = sgData;
  const id = sgData.id;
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
  const claimRows = claimDetails.map(d => {
    const c = d.claim;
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
  }).join("") || "<p class='viz-meta'>no claims</p>";
  document.getElementById("sg-detail").innerHTML = `<div class="card">
    <p><b>${esc(prog.name)}</b> <code>${esc(String(prog.id).slice(0,12))}</code> — ${esc(prog.status)}
       · summary v${esc(prog.summary_version)}: <span class="viz-meta">
       ${esc(prog.current_summary || "—")}</span></p>
    <h4>Hypotheses</h4>${hypRows}
    <h4>Runs</h4>${runRows}
    <h4>Claims</h4>${claimRows}
    <h4>Decision trail (${decisions.length})</h4>
    <p class="viz-meta">${esc(decisions.map(d => d.decision_type).join(" → ")) || "—"}</p>
    <p class="viz-meta">The timeline sub-view below expands this trail with the
      model runs, tool calls, approvals, critiques and promotions interleaved.</p>
  </div>`;
  document.getElementById("sg-selected").innerHTML =
    `— <b>${esc(prog.name)}</b> <code>${esc(String(prog.id).slice(0,12))}</code>`;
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

// ------------------------------------------------------- sage sub-views
// Graph, timeline, model runs and budget/policy, all composed client-side from
// the read-only audit endpoints (spec §15).  Same rule as above and it matters
// more here, because these views render *more* model-authored text than the
// director card does: nothing reaches innerHTML except through esc().

/** Timestamps arrive both with and without the UTC marker (the tool-call audit
 *  serialises naive datetimes).  An unsuffixed string would be read as *local*
 *  time and land its event hours away from its neighbours, silently corrupting
 *  the order of the timeline — so normalise before parsing, and return 0 (not
 *  NaN) for anything unparseable so sorting stays total. */
function sgTime(s) {
  if (!s) return 0;
  const ms = Date.parse(/(Z|[+-]\d\d:?\d\d)$/.test(s) ? s : `${s}Z`);
  return Number.isNaN(ms) ? 0 : ms;
}
const sgClock = (ms) => ms
  ? new Date(ms).toISOString().slice(11, 23).replace("T", " ") : "—";
const sgDay = (ms) => ms ? new Date(ms).toISOString().slice(0, 10) : "—";

/** Compact number for audit tables; non-finite values are shown, never hidden. */
function sgNum(v, digits = 3) {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v !== "number") return String(v);
  if (!Number.isFinite(v)) return String(v);
  if (v === 0) return "0";
  const a = Math.abs(v);
  return (a >= 1e-3 && a < 1e7)
    ? String(Number(v.toFixed(digits))) : v.toExponential(2);
}

const sgSubRender = {};   // filled in below, one renderer per sub-view

function sgRenderSub() {
  const host = document.getElementById("sg-sub");
  if (!sgSelected || !sgData) {
    host.innerHTML = "<p class='viz-meta'>no program selected — press "
      + "<em>detail</em> on a program above.</p>";
    return;
  }
  host.innerHTML = (sgSubRender[sgSub] || (() => ""))(sgData);
}

document.querySelectorAll("#sg-subnav button").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#sg-subnav button")
      .forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    sgSub = btn.dataset.sub;
    sgRenderSub();
  });
});

// ------------------------------------------------------- research graph
// Program → hypotheses → plans → experiments/analyses → claims → critiques,
// with the evidence links as labelled edges.  Hand-drawn SVG in the same
// spirit as drawHeatmap: no library, no build step, and every label escaped.

const SG_GRAPH_ROWS = [
  ["program", "program"],
  ["hypothesis", "hypotheses"],
  ["plan", "plans"],
  ["analysis", "experiments"],
  ["claim", "claims"],
  ["critique", "critiques"],
];
const SG_GW = 940, SG_GUTTER = 108, SG_ROW_H = 104, SG_NODE_H = 58;
let sgNodes = [];   // last rendered graph, indexed by the node's onclick arg

/** Word-wrap into at most ``maxLines`` lines of ``perLine`` characters,
 *  marking truncation with an ellipsis so a clipped label never reads as the
 *  whole statement. */
function sgWrap(text, perLine, maxLines) {
  const words = String(text ?? "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return ["—"];
  const out = [];
  let cur = "", i = 0;
  for (; i < words.length; i++) {
    const w = words[i].length > perLine ? words[i].slice(0, perLine) : words[i];
    if (!cur) { cur = w; continue; }
    if (cur.length + 1 + w.length <= perLine) { cur += ` ${w}`; continue; }
    out.push(cur); cur = w;
    if (out.length === maxLines) break;
  }
  if (out.length < maxLines && cur) { out.push(cur); i = words.length; }
  if (i < words.length && out.length) {
    const last = out[out.length - 1];
    out[out.length - 1] =
      (last.length >= perLine ? last.slice(0, perLine - 1) : last) + "…";
  }
  return out;
}

const sgTone = (s) => ({
  supported: "ok", approved: "ok", completed: "ok", active: "ok",
  reproduced: "ok",
  rejected: "bad", failed: "bad", refuted: "bad", contested: "bad",
  veto: "bad", cancelled: "bad",
  proposed: "warn", pending: "warn", under_review: "warn", open: "warn",
  draft: "warn", paused: "warn", major: "warn",
}[String(s ?? "").toLowerCase()] || "");

/** Build the node/edge lists from one program's audit reads. */
function sgBuildGraph(d) {
  const nodes = [], edges = [];
  const add = (kind, key, title, sub, tone, raw) => {
    nodes.push({ kind, key, title, sub, tone, raw,
                 row: SG_GRAPH_ROWS.findIndex(r => r[0] === kind) });
    return nodes.length - 1;
  };
  const index = new Map();   // entity id -> node index
  const link = (kind, key, i) => index.set(`${kind}:${key}`, i);
  const at = (kind, key) => index.get(`${kind}:${key}`);
  const edge = (from, to, label, cls) => {
    if (from === undefined || to === undefined) return;
    edges.push({ from, to, label: label || "", cls: cls || "" });
  };

  const prog = d.program || {};
  const pi = add("program", prog.id, prog.name || "(unnamed program)",
                 `${prog.status ?? "?"} · L${prog.policy?.level ?? "?"}`,
                 sgTone(prog.status), prog);
  link("program", prog.id, pi);

  for (const h of d.hypotheses) {
    const i = add("hypothesis", h.id, h.statement, `[${h.status}]`,
                  sgTone(h.status), h);
    link("hypothesis", h.id, i);
    edge(pi, i, "proposes");
  }
  for (const p of d.plans) {
    const i = add("plan", p.id,
                  `plan ${String(p.plan_hash || p.id).slice(0, 10)}…`,
                  `[${p.status}] R${p.risk_class} · `
                  + `${(p.experiment_specs || []).length} spec(s)`,
                  sgTone(p.status), p);
    link("plan", p.id, i);
    edge(at("hypothesis", p.hypothesis_id), i, "tests");
  }
  // Experiments/analyses are only named by the evidence links — that is the
  // point: a node exists here because a *verified artefact* points at it.
  const analyses = new Map();
  for (const det of d.claimDetails) {
    for (const e of sgList(det.evidence)) {
      if (!analyses.has(e.source_id)) analyses.set(e.source_id, e);
    }
  }
  for (const [sid, e] of analyses) {
    const i = add("analysis", sid,
                  `${e.source_type} ${String(sid).slice(0, 10)}…`,
                  `checksum ${String(e.artifact_checksum || "—").slice(0, 10)}…`,
                  "", e);
    link("analysis", sid, i);
  }
  for (const det of d.claimDetails) {
    const c = det.claim || {};
    const i = add("claim", c.id, c.statement,
                  `level ${c.level} [${c.status}]`, sgTone(c.status), c);
    link("claim", c.id, i);
    edge(at("hypothesis", c.hypothesis_id), i, "concludes");
    for (const e of sgList(det.evidence)) {
      edge(at("analysis", e.source_id), i, e.relationship, "evidence");
    }
  }
  for (const c of d.critiques) {
    const i = add("critique", c.id, c.statement,
                  `[${c.severity}] ${c.critique_type} → ${c.target_type}`,
                  sgTone(c.severity), c);
    // A critique targets a plan, a claim, or a result (= an analysis id).
    const target = at("plan", c.target_id) ?? at("claim", c.target_id)
                   ?? at("analysis", c.target_id);
    edge(i, target, c.severity, "critique");
  }
  return { nodes, edges };
}

function sgGraphSvg(d) {
  const { nodes, edges } = sgBuildGraph(d);
  sgNodes = nodes;
  const byRow = SG_GRAPH_ROWS.map((_, r) => nodes
    .map((n, i) => ({ n, i })).filter(x => x.n.row === r));
  const avail = SG_GW - SG_GUTTER - 24;
  byRow.forEach((row, r) => {
    const n = row.length || 1;
    const gap = 14;
    const w = Math.max(96, Math.min(250, (avail - gap * (n - 1)) / n));
    const span = w * n + gap * (n - 1);
    const x0 = SG_GUTTER + Math.max(0, (avail - span) / 2);
    row.forEach((x, k) => {
      x.n.w = w; x.n.h = SG_NODE_H;
      x.n.x = x0 + k * (w + gap);
      x.n.y = 26 + r * SG_ROW_H;
    });
  });
  const height = 26 + SG_GRAPH_ROWS.length * SG_ROW_H + 10;

  const rowLabels = SG_GRAPH_ROWS.map(([, label], r) =>
    `<text class="rowlabel" x="8" y="${26 + r * SG_ROW_H + 20}">${esc(label)}</text>`
    + `<line class="rowrule" x1="0" y1="${26 + r * SG_ROW_H - 12}"
        x2="${SG_GW}" y2="${26 + r * SG_ROW_H - 12}"/>`).join("");

  const paths = edges.map((e, k) => {
    const a = nodes[e.from], b = nodes[e.to];
    if (!a || !b || a.x === undefined || b.x === undefined) return "";
    const down = b.y > a.y;
    const x1 = a.x + a.w / 2, y1 = down ? a.y + a.h : a.y;
    const x2 = b.x + b.w / 2, y2 = down ? b.y : b.y + b.h;
    const dy = (y2 - y1) / 2;
    // Stagger the labels: sibling edges converging on one node would otherwise
    // stack their captions on top of each other at the midpoint.
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2 - 3 + (k % 2 ? 10 : 0);
    return `<path class="edge ${esc(e.cls)}" d="M${x1},${y1} C${x1},${y1 + dy}
             ${x2},${y2 - dy} ${x2},${y2}"/>`
      + (e.label ? `<text class="elabel" text-anchor="middle" x="${mx}"
             y="${my}">${esc(e.label)}</text>` : "");
  }).join("");

  const boxes = nodes.map((n, i) => {
    const cx = n.x + n.w / 2;
    const perLine = Math.max(10, Math.floor(n.w / 5.6));
    const lines = sgWrap(n.title, perLine, 2);
    const tspans = lines.map((l, k) =>
      `<tspan x="${cx}" y="${n.y + 21 + k * 13}">${esc(l)}</tspan>`).join("");
    return `<g class="gnode" onclick="sgNode(${i})">
      <title>${esc(n.title)}</title>
      <rect x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="5"/>
      <text text-anchor="middle">${tspans}</text>
      <text class="sub ${esc(n.tone)}" text-anchor="middle" x="${cx}"
            y="${n.y + n.h - 8}">${esc(sgWrap(n.sub, perLine, 1)[0])}</text>
    </g>`;
  }).join("");

  const empty = SG_GRAPH_ROWS.map(([kind, label], r) => byRow[r].length ? ""
    : `<text class="sub" x="${SG_GUTTER + 4}" y="${26 + r * SG_ROW_H + 22}"
        >no ${esc(label)} yet</text>`).join("");

  return `<svg class="graph" viewBox="0 0 ${SG_GW} ${height}"
      preserveAspectRatio="xMidYMin meet" role="img"
      aria-label="research graph">
      ${rowLabels}${empty}${paths}${boxes}</svg>`;
}

sgSubRender["graph"] = (d) => `
  <p class="viz-meta">Every node is a persisted record and every edge a stored
    relationship — a hypothesis links to a plan because the plan names it, and a
    claim links to an experiment because a verified <b>evidence link</b> (green,
    labelled with its relationship) says so. Red dashed edges are skeptic
    critiques pointing at what they challenge. Click any node for the record.
    Contradiction records are persisted but have no read endpoint yet, so they
    cannot be drawn (S-8 follow-on).</p>
  ${sgGraphSvg(d)}
  <div id="sg-node"></div>`;

/** Show the raw persisted record behind a graph node.  The JSON is
 *  model-authored in part, so it is escaped like any other untrusted text. */
function sgNode(i) {
  const n = sgNodes[i];
  const el = document.getElementById("sg-node");
  if (!n || !el) return;
  document.querySelectorAll("#sg-sub .gnode").forEach((g, k) =>
    g.classList.toggle("sel", k === i));
  el.innerHTML = `<div class="card">
    <p><b>${esc(n.kind)}</b> <code>${esc(String(n.key ?? "").slice(0, 16))}</code>
       · <span class="viz-meta">${esc(n.sub)}</span></p>
    <p>${esc(n.title)}</p>
    <pre>${esc(JSON.stringify(n.raw, null, 1))}</pre></div>`;
}

// ------------------------------------------------------------ timeline
// One chronological stream: model runs, decisions, tool calls, approvals,
// critiques, claims and promotions, so a director can reconstruct what
// happened when instead of reading five tables side by side.

function sgEvents(d) {
  const ev = [];
  const push = (at, kind, title, detail) =>
    ev.push({ at: sgTime(at), kind, title, detail: detail || "" });

  for (const r of d.runs) {
    push(r.created_at, "run", `run started — iteration ${esc(r.iteration)}`,
         `<code>${esc(String(r.id).slice(0, 12))}</code>`);
    if (r.stop_reason)
      push(r.updated_at, "run", `run halted in state ${esc(r.state)}`,
           esc(r.stop_reason));
  }
  for (const h of d.hypotheses)
    push(h.created_at, "hypothesis", "hypothesis proposed",
         `<span class="status-${esc(sgTone(h.status) === "ok" ? "passed"
            : "inconclusive")}">[${esc(h.status)}]</span> ${esc(h.statement)}`);
  for (const p of d.plans)
    push(p.created_at, "plan",
         `plan drafted — hash <code>${esc(String(p.plan_hash).slice(0, 12))}</code>`,
         `R${esc(p.risk_class)} · ${esc(p.comparison_strategy)}`);
  for (const m of d.modelRuns)
    push(m.created_at, "model", `model run — ${esc(m.role)}`,
         `${esc(m.provider)}/${esc(m.model)} v${esc(m.model_version)} · `
         + `${esc(m.prompt_tokens + m.completion_tokens)} tok · `
         + `${esc(m.latency_ms)} ms · <span class="status-${
             m.status === "succeeded" ? "passed" : "failed"}">${esc(m.status)}</span>`
         + (m.error ? ` — ${esc(m.error)}` : ""));
  for (const t of d.toolCalls) {
    const why = (t.detail && t.detail.policy && t.detail.policy.reason) || "";
    push(t.created_at, "tool", `tool ${esc(t.tool)} — ${esc(t.role)}`,
         `<span class="status-${t.allowed ? "passed" : "failed"}">${
            t.allowed ? "allowed" : "denied"}</span>`
         + (t.detail && t.detail.outcome ? ` · ${esc(t.detail.outcome)}` : "")
         // A denial's reason is the interesting part; "allowed · allowed" is not.
         + (why && why !== "allowed" ? ` · ${esc(why)}` : ""));
  }
  for (const a of d.approvals) {
    push(a.created_at, "approval", `approval requested — ${esc(a.action)}`,
         `R${esc(a.risk_class)} · target <code>${esc(String(a.target_hash).slice(0, 12))}</code>`
         + ` · ${esc(a.reason)}`);
    if (a.decided_at)
      push(a.decided_at, "approval", `approval ${esc(a.status)}`,
           `by ${esc(a.decision_maker || "—")}${a.notes ? ` — ${esc(a.notes)}` : ""}`);
  }
  for (const c of d.critiques)
    push(c.created_at, "critique",
         `critique [${esc(c.severity)}] on ${esc(c.target_type)}`,
         `${esc(c.statement)}${c.proposed_counter_test
            ? ` <span class="viz-meta">counter-test: ${esc(c.proposed_counter_test)}</span>` : ""}`);
  for (const c of d.claims)
    push(c.created_at, "claim", `claim recorded at level ${esc(c.level)}`,
         `<span class="viz-meta">[${esc(c.status)}]</span> ${esc(c.statement)}`);
  for (const r of d.decisions)
    push(r.created_at, "decision", `decision — ${esc(r.decision_type)}`,
         `${esc(r.summary)}`
         + (r.policy_checks && r.policy_checks.decided_by
            ? ` <span class="viz-meta">by ${esc(r.policy_checks.decided_by)}</span>` : "")
         + (r.rationale ? ` <span class="viz-meta">${esc(r.rationale)}</span>` : "")
         + ` <span class="viz-meta">hash <code>${
              esc(String(r.hash ?? "").slice(0, 10))}</code></span>`);
  return ev.sort((a, b) => a.at - b.at);
}

sgSubRender["timeline"] = (d) => {
  const ev = sgEvents(d);
  if (!ev.length)
    return "<p class='viz-meta'>nothing has happened in this program yet.</p>";
  let day = "";
  const rows = ev.map(e => {
    const head = sgDay(e.at) !== day
      ? `<li class="tl-day">${esc(day = sgDay(e.at))}</li>` : "";
    // e.title/e.detail are pre-escaped fragments assembled above.
    return `${head}<li><time>${esc(sgClock(e.at))}</time>
      <span class="kind kind-${esc(e.kind)}">${esc(e.kind)}</span>
      <span>${e.title}${e.detail ? `<br><span class="viz-meta">${e.detail}</span>` : ""}</span>
      </li>`;
  }).join("");
  return `<p class="viz-meta">${ev.length} events, oldest first. Timestamps are
    UTC as persisted. Model runs, decisions, tool calls (including denials),
    approvals, critiques, claims and run transitions are interleaved — this is
    the reconstruction surface, not a summary.</p>
    <ul class="tl">${rows}</ul>`;
};

// ---------------------------------------------------------- model runs
// The provenance surface: which model, which exact version, which prompt (path
// + hash), what it cost, how long it took, and whether it succeeded.

let sgModelCache = [];   // last rendered model-run table, by row index

sgSubRender["model-runs"] = (d) => {
  const runs = d.modelRuns.slice().sort((a, b) =>
    sgTime(a.created_at) - sgTime(b.created_at));
  const tot = runs.reduce((s, m) => ({
    tokens: s.tokens + (m.prompt_tokens || 0) + (m.completion_tokens || 0),
    cost: s.cost + (m.cost_usd || 0),
    ms: s.ms + (m.latency_ms || 0),
    bad: s.bad + (m.status === "succeeded" ? 0 : 1),
  }), { tokens: 0, cost: 0, ms: 0, bad: 0 });
  const rows = runs.map((m, i) => `<tr>
    <td><span class="viz-meta">${esc(sgClock(sgTime(m.created_at)))}</span></td>
    <td>${esc(m.role)}</td>
    <td>${esc(m.provider)}</td>
    <td>${esc(m.model)} <span class="viz-meta">v${esc(m.model_version)}</span></td>
    <td><code>${esc(m.prompt_path || "—")}</code><br>
        <span class="viz-meta">${esc(String(m.prompt_hash || "—").slice(0, 16))}…
        · schema v${esc(m.schema_version || "—")}</span></td>
    <td>${esc(m.prompt_tokens)} / ${esc(m.completion_tokens)}</td>
    <td>$${esc(sgNum(m.cost_usd, 4))}</td>
    <td>${esc(m.latency_ms)}</td>
    <td class="status-${m.status === "succeeded" ? "passed" : "failed"}">${esc(m.status)}
        ${m.error ? `<br><span class="viz-meta">${esc(m.error)}</span>` : ""}</td>
    <td><button onclick="sgModelOutput(${i})">output</button></td>
  </tr>`).join("") || `<tr><td colspan="10">no model runs recorded</td></tr>`;
  sgModelCache = runs;
  return `<p class="viz-meta">Append-only record of every model invocation:
    provider, exact model version, the prompt file and its hash, tokens, cost,
    latency and outcome. Structured output is stored; hidden chain-of-thought
    never is. Totals: ${esc(runs.length)} run(s), ${esc(tot.tokens)} tokens,
    $${esc(sgNum(tot.cost, 4))}, ${esc(tot.ms)} ms, ${esc(tot.bad)} not
    succeeded.</p>
    <table class="wide"><thead><tr><th>time</th><th>role</th><th>provider</th>
      <th>model</th><th>prompt</th><th>tok in/out</th><th>cost</th>
      <th>ms</th><th>status</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table>
    <div id="sg-model-out"></div>`;
};

/** Show one model run's structured output — the most directly untrusted blob
 *  on the page, so it is escaped and rendered as text, never as markup. */
function sgModelOutput(i) {
  const m = sgModelCache[i];
  const el = document.getElementById("sg-model-out");
  if (!m || !el) return;
  el.innerHTML = `<div class="card">
    <p><b>${esc(m.role)}</b> · <code>${esc(String(m.id).slice(0, 12))}</code>
       · run <code>${esc(String(m.research_run_id ?? "—").slice(0, 12))}</code>
       · inputs: ${esc((m.input_refs || []).join(", ") || "none")}</p>
    <pre>${esc(JSON.stringify(m.structured_output, null, 1))}</pre></div>`;
}

// ------------------------------------------------------ budget + policy
// Hard limits versus usage per dimension, plus the envelope the program is
// allowed to act inside.  Budgets are coordinator-enforced: nothing here is
// advisory, and an unset limit is shown as unset rather than as "fine".

const SG_BUDGET_DIMS = [
  ["model_tokens", "model_tokens", "model tokens", 0],
  ["model_cost_usd", "model_cost_usd", "model cost (USD)", 4],
  ["cpu_core_hours", "cpu_core_hours", "CPU core-hours", 3],
  ["wall_time_s", "wall_time_s", "wall time (s)", 1],
  ["storage_bytes", "storage_bytes", "storage (bytes)", 0],
  ["experiment_count", "experiment_count", "experiments", 0],
  ["max_loop_iterations", "loop_iterations", "loop iterations", 0],
];

function sgMeter(used, limit) {
  if (limit === null || limit === undefined)
    return `<span class="viz-meta">no limit set</span>`;
  const frac = limit > 0 ? used / limit : (used > 0 ? 1 : 0);
  const pct = Math.max(0, Math.min(100, frac * 100));
  return `<span class="meter${frac > 1 ? " over" : ""}"
    ><span style="width:${pct.toFixed(1)}%"></span></span>
    <span class="viz-meta">${(frac * 100).toFixed(1)}%${frac > 1
      ? " — <b>over limit</b>" : ""}</span>`;
}

sgSubRender["budget"] = (d) => {
  const budget = d.budget || {};
  const limits = budget.limits || {}, usage = budget.usage || {};
  const rows = SG_BUDGET_DIMS.map(([lk, uk, label, digits]) => `<tr>
    <td>${esc(label)}</td>
    <td>${esc(sgNum(usage[uk], digits))}</td>
    <td>${limits[lk] === null || limits[lk] === undefined
          ? "—" : esc(sgNum(limits[lk], digits))}</td>
    <td>${sgMeter(usage[uk] || 0, limits[lk])}</td></tr>`).join("");
  const gpuClasses = Array.from(new Set([
    ...Object.keys(limits.gpu_hours || {}), ...Object.keys(usage.gpu_hours || {})]));
  const gpuRows = gpuClasses.map(g => `<tr>
    <td>GPU hours [${esc(g)}]</td>
    <td>${esc(sgNum((usage.gpu_hours || {})[g], 3))}</td>
    <td>${esc(sgNum((limits.gpu_hours || {})[g], 3))}</td>
    <td>${sgMeter((usage.gpu_hours || {})[g] || 0,
                  (limits.gpu_hours || {})[g])}</td></tr>`).join("");
  const point = [
    ["max concurrency", limits.max_concurrency],
    ["max single job cost (USD)", limits.max_single_job_cost_usd],
  ].map(([k, v]) => `${esc(k)}: ${v === null || v === undefined
      ? "unset" : esc(sgNum(v, 4))}`).join(" · ");

  const autonomy = (d.policy && d.policy.autonomy) || {};
  const model = (d.policy && d.policy.model_policy) || {};
  const levels = ["L0 advisory (inspect and propose only)",
    "L1 approved-plan execution", "L2 bounded campaign",
    "L3 hypothesis", "L4 program"];
  const allow = (label, list, note) => `<p><b>${esc(label)}</b> —
    ${(list && list.length)
      ? list.map(x => `<code>${esc(x)}</code>`).join(" ")
      : `<span class="viz-meta">empty${note ? ` — ${esc(note)}` : ""}</span>`}</p>`;

  return `<h4>Budget — hard limits, enforced by the coordinator</h4>
    <p class="viz-meta">A model can never widen these; a charge that would
      breach any dimension is refused before the work starts. An unset limit is
      unconstrained for that dimension, not zero.</p>
    <table><thead><tr><th>dimension</th><th>used</th><th>limit</th>
      <th>consumed</th></tr></thead>
      <tbody>${rows}${gpuRows}</tbody></table>
    <p class="viz-meta">Point-in-time caps (not cumulative): ${point}</p>

    <h4>Autonomy policy</h4>
    <p><b>Level ${esc(autonomy.level)}</b> —
      ${esc(levels[autonomy.level] || "unknown level")} ·
      policy version ${esc(autonomy.version)} ·
      max loop iterations ${esc(autonomy.max_loop_iterations)}
      <span class="viz-meta">(the policy cap and the budget cap above are
      independent; whichever is lower stops the loop first)</span></p>
    <p><b>Risk classes needing a human</b> —
      ${(autonomy.approval_required_risk || []).map(r => `R${esc(r)}`).join(", ") || "none listed"}
      <span class="viz-meta">(R4 new asset and R5 public claim always require a
      human regardless of level)</span></p>
    ${allow("Allowed metric hashes", autonomy.allowed_metric_hashes,
            "nothing permitted (allowlists fail closed)")}
    ${allow("Allowed matter versions", autonomy.allowed_matter_versions,
            "nothing permitted (allowlists fail closed)")}
    ${allow("Allowed mutation operators", autonomy.allowed_mutation_operators,
            "nothing permitted (allowlists fail closed)")}
    ${allow("Allowed worker tags", autonomy.allowed_worker_tags,
            "unrestricted placement")}

    <h4>Model policy</h4>
    ${allow("Local-tier roles", model.local_roles)}
    ${allow("Frontier-tier roles", model.frontier_roles)}
    ${allow("Quorum roles", model.quorum_roles, "no quorum configured")}
    <p class="viz-meta">max output tokens ${esc(model.max_output_tokens)} ·
      request timeout ${esc(model.request_timeout_s)} s ·
      max retries ${esc(model.max_retries)}</p>

    <h4>Stop / success conditions</h4>
    ${allow("Stop conditions", (d.program || {}).stop_conditions, "none declared")}
    ${allow("Success conditions", (d.program || {}).success_conditions, "none declared")}`;
};

window.sgAdminAct = sgAdminAct; window.sgDecide = sgDecide;
window.sgReview = sgReview; window.sgRun = sgRun;
window.sgStep = sgStep; window.sgDetail = sgDetail; window.sgRepeat = sgRepeat;
window.sgNode = sgNode; window.sgModelOutput = sgModelOutput;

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
  if (!config) {
    sgFlash("create a matter configuration first (Experiments → Matter Configurations)");
    return;
  }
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
const TOP_LOADERS = { home: loadDashboard, sage: loadSage };
const PANE_LOADERS = {
  "geometry:library": loadMetrics,
  "geometry:new-run": loadBuilder,
  "geometry:results": loadResults,
  "matter:configurations": loadMatter,
  // matter:casimir is a stateless calculator — nothing to load
  "admin:workers": loadWorkers,
  "admin:jobs": loadJobs,
  "admin:providers": loadProviders,
};

// Restore the route named in the hash; anything unknown falls back to #home.
applyRoute();
setInterval(() => {
  if (!document.getElementById("view-home").classList.contains("hidden")) loadDashboard();
}, 5000);
