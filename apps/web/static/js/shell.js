"use strict";
// Every JSON read goes through here. Failures surface in the error strip
// instead of dissolving into an empty page; callers that *expect* a miss
// (e.g. no results bundle yet) pass quiet to keep the strip calm. The parsed
// body is still returned either way — existing callers inspect error bodies.
const api = (p, { quiet = false } = {}) =>
  fetch(`/api/v1${p}`).then(async r => {
    // A session that expired mid-visit must return you to the login gate,
    // not scatter 401s across every panel that happens to refresh.
    if (r.status === 401) { showLoginGate(); return {}; }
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

// Platform-split (Phase 2): the shell owns the router and the registries;
// experiment sections register themselves through ForgeUI.registerSection —
// the shell has no knowledge of which domains exist. Core legacy hashes
// stay here; each plugin brings its own.

const LEGACY_ROUTES = {
  dashboard: "home",
  workers: "admin/workers",
  jobs: "admin/jobs",
};
const SECTION_GROUP = {};              // section slug -> group (registered)
const GROUP_SECTION = {};              // group -> section slug (registered)
const PANE_DEFAULT = { admin: "workers" };
const activePane = { admin: "workers" };
const TOP_LOADERS = {};                // core views assign into these
const PANE_LOADERS = { /* "group:pane" -> loader */ };
let currentTop = null;       // view shown before this route change, for arrival checks
let currentSection = null;   // experiments section last scrolled to / named in the hash

const ForgeUI = {
  _sections: [],
  _active: null,             // plugin-id set from /health; null = unknown yet

  /** Registered sections whose plugin is active, in registration order. */
  visibleSections() {
    return this._sections.filter(sc => this.pluginActive(sc.plugin));
  },

  registerSection({ plugin, section, group, defaultPane, panes, legacy, label }) {
    SECTION_GROUP[section] = group;
    GROUP_SECTION[group] = section;
    PANE_DEFAULT[group] = defaultPane;
    activePane[group] = defaultPane;
    for (const [pane, loader] of Object.entries(panes || {}))
      PANE_LOADERS[`${group}:${pane}`] = loader;
    Object.assign(LEGACY_ROUTES, legacy || {});
    // `label` is what the Experiments menu shows. Falling back to the
    // section's own <h2> keeps a plugin that predates this from having to
    // change, and falling back again to the slug keeps the menu populated
    // even if the markup is not injected yet.
    this._sections.push({ plugin, section, group, label });
  },

  pluginActive(id) {
    // Health not fetched yet (or unreachable): render everything — the API
    // layer still guards the data, this flag only trims dead chrome.
    return this._active === null || this._active.has(id);
  },

  async boot() {
    try {
      const health = await api("/health", { quiet: true });
      this._active = new Set((health.plugins || [])
        .filter(p => p.status === "active").map(p => p.id));
    } catch { this._active = null; }
    for (const s of this._sections) {
      if (this.pluginActive(s.plugin)) continue;
      // Disabled plugin: hide its section and forget its routes so deep
      // links normalize to defaults instead of scrolling to a hidden node.
      const el = document.getElementById(`xsec-${s.group}`);
      if (el) el.classList.add("hidden");
      delete SECTION_GROUP[s.section];
      delete GROUP_SECTION[s.group];
      for (const [k, v] of Object.entries(LEGACY_ROUTES))
        if (v.startsWith(`experiments/${s.section}`)) delete LEGACY_ROUTES[k];
    }
    applyRoute();
    setInterval(() => {
      if (!document.getElementById("view-home").classList.contains("hidden"))
        (TOP_LOADERS.home || (() => {}))();
    }, 5000);
  },
};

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
    // One experiment per page. They used to render stacked on a single
    // scrolling view, which meant "go to Matter" was a scroll rather than a
    // click and every section reloaded together. People navigate in pages;
    // the route already named a section, so this makes the page match it.
    const sections = ForgeUI.visibleSections();
    const named = SECTION_GROUP[parts[1]];
    const group = named || currentSection
                  || (sections.length ? sections[0].group : null);

    if (!parts[1] && group) {
      // Bare #experiments picks one and says so in the URL, so a refresh or
      // a shared link lands on the same page rather than "whichever is first".
      history.replaceState(null, "", `#experiments/${GROUP_SECTION[group]}`);
    }
    if (group && parts[2]) activePane[group] = parts[2];

    document.querySelectorAll("#view-experiments .xsection").forEach(el =>
      el.classList.toggle("hidden", el.id !== `xsec-${group}`));
    renderExperimentMenu(group);

    const empty = document.getElementById("experiments-empty");
    if (empty) empty.classList.toggle("hidden", Boolean(group));

    const sectionChanged = Boolean(group) && (arrived || group !== currentSection);
    currentSection = group || currentSection;
    // Only the visible section loads: refreshing a hidden one is work whose
    // result nobody can see, and it was the reason a tab click in geometry
    // re-fetched matter.
    if (group) setPane(group, activePane[group],
                       { load: arrived || sectionChanged || !parts[2] });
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

// Delegated, not bound per button: plugin sections inject their tab strips
// *after* this file runs, so `querySelectorAll(...).forEach(addEventListener)`
// wired up only the strips that were already in index.html. When the plugin
// markup moved out of index.html (2026-07-29) every plugin tab strip silently
// stopped responding to clicks — the tabs rendered, looked inactive, and did
// nothing. Delegation is what makes "injected later" and "works" the same
// thing.
document.addEventListener("click", (ev) => {
  const btn = ev.target.closest(".tabstrip[data-group] button");
  if (!btn) return;
  const group = btn.closest(".tabstrip").dataset.group;
  const section = GROUP_SECTION[group];
  // A plugin whose section is not registered (disabled mid-session, or a
  // strip from a plugin that failed to load) must not route into a dead hash.
  if (group !== "admin" && !section) return;
  const hash = group === "admin" ? `admin/${btn.dataset.pane}`
    : `experiments/${section}/${btn.dataset.pane}`;
  if (location.hash.slice(1) === hash) applyRoute();
  else location.hash = hash;
});

window.addEventListener("hashchange", applyRoute);

// ------------------------------------------------- the experiments menu
// Built from whatever registered, so installing a plugin adds an entry and
// nothing in the shell names a domain. The shell has never known which
// experiments exist and this must not be where that changes.

function sectionLabel(entry) {
  if (entry.label) return entry.label;
  const h = document.querySelector(`#xsec-${entry.group} h2`);
  return (h && h.textContent.trim()) || entry.section;
}

function renderExperimentMenu(activeGroup) {
  const host = document.getElementById("experiments-menu");
  if (!host) return;
  const sections = ForgeUI.visibleSections();
  host.innerHTML = sections.map(sc => `
    <button role="menuitem" data-section="${sc.section}"
      class="${sc.group === activeGroup ? "active" : ""}">${
        esc(sectionLabel(sc))}</button>`).join("")
    || `<span class="viz-meta">no experiment plugins installed</span>`;
}

// Delegated for the same reason the tab strips are: the menu is rebuilt
// whenever the section list changes.
document.addEventListener("click", (ev) => {
  const item = ev.target.closest("#experiments-menu button[data-section]");
  if (item) {
    location.hash = `experiments/${item.dataset.section}`;
    closeExperimentMenu();
    return;
  }
  const toggle = ev.target.closest('header nav button[data-view="experiments"]');
  const menu = document.getElementById("experiments-menu");
  if (!menu) return;
  if (toggle) {
    // The nav item both opens the menu and is a normal route target, so a
    // second click should close rather than toggle-and-navigate forever.
    const open = menu.classList.toggle("open");
    if (open) renderExperimentMenu(currentSection);
    ev.stopPropagation();
    return;
  }
  if (!ev.target.closest("#experiments-menu")) closeExperimentMenu();
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") closeExperimentMenu();
});

function closeExperimentMenu() {
  document.getElementById("experiments-menu")?.classList.remove("open");
}


function statusCell(s) { return `<td class="status-${s}">${s}</td>`; }

// hostile model output is stored verbatim by design and must stay inert here
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));


// ------------------------------------------------------- authentication
// The gate covers the page until /auth/me says who you are. With
// FORGE_AUTH=off it never appears and the identity strip stays hidden —
// that deployment has no identities to show.

function showLoginGate(message) {
  const gate = document.getElementById("login-gate");
  if (!gate) return;
  gate.classList.remove("hidden");
  const err = document.getElementById("login-error");
  if (err) {
    err.textContent = message || "";
    err.classList.toggle("hidden", !message);
  }
  const user = document.getElementById("login-username");
  if (user) user.focus();
}

function hideLoginGate() {
  document.getElementById("login-gate")?.classList.add("hidden");
}

function showIdentity(me) {
  const strip = document.getElementById("whoami");
  if (!strip) return;
  if (!me.authenticated) { strip.classList.add("hidden"); return; }
  document.getElementById("whoami-name").textContent =
    `${me.username} (${me.role})`;
  strip.classList.remove("hidden");
}

async function whoami() {
  try { return await (await fetch("/api/v1/auth/me")).json(); }
  catch { return { authenticated: false, auth_required: false }; }
}

async function requireSession() {
  const me = await whoami();
  showIdentity(me);
  if (me.auth_required && !me.authenticated) { showLoginGate(); return false; }
  hideLoginGate();
  return true;
}

// Plugin UI modules. This lives here rather than in boot.js because there
// are *two* ways into a booted app — a page load with a valid session, and a
// login on the gate — and both must load them. When only boot.js did it, the
// second path produced a shell with no plugin sections at all: Experiments
// rendered empty, and a reload "fixed" it, which is exactly the shape of bug
// that survives testing.
let _pluginModulesLoaded = false;

async function loadPluginModules() {
  if (_pluginModulesLoaded) return;        // idempotent: never load twice
  _pluginModulesLoaded = true;
  try {
    const modules = await api("/ui/plugin-modules", { quiet: true });
    await Promise.all((modules || []).map(m => new Promise((resolve) => {
      const el = document.createElement("script");
      el.src = m.url;
      // A plugin whose UI fails to load must not stop the shell booting;
      // its section simply does not appear, and the failure is visible in
      // the console rather than as a blank page.
      el.onload = resolve;
      el.onerror = () => {
        console.error(`plugin UI failed to load: ${m.url}`);
        resolve();
      };
      document.head.appendChild(el);
    })));
  } catch (err) {
    _pluginModulesLoaded = false;          // a failed load may be retried
    console.error("could not fetch plugin UI modules", err);
  }
}


function wireAuth() {
  document.getElementById("login-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = {
      username: document.getElementById("login-username").value,
      password: document.getElementById("login-password").value,
    };
    const r = await fetch("/api/v1/auth/login", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!r.ok) { showLoginGate("Invalid username or password."); return; }
    document.getElementById("login-password").value = "";
    hideLoginGate();
    showIdentity(await whoami());
    // Plugin sections first, then boot: booting without them leaves the
    // shell with nothing under Experiments.
    await loadPluginModules();
    ForgeUI.boot();
  });

  document.getElementById("signout")?.addEventListener("click", async () => {
    await fetch("/api/v1/auth/logout", { method: "POST" });
    // Reload rather than clearing panels by hand: whatever is on screen was
    // fetched under the old session and should not linger.
    location.reload();
  });
}
