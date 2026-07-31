"use strict";
// Loaded last: core views have registered. Plugin view modules are fetched
// from the API — whatever is installed contributes its sections, and a
// platform with no plugins simply has none to load.
(async () => {
  wireAuth();
  // Nothing is fetched — not even the plugin module list — until we know
  // the viewer is entitled to it.
  if (!await requireSession()) return;
  try {
    const modules = await api("/ui/plugin-modules", { quiet: true });
    await Promise.all((modules || []).map(m => new Promise((resolve) => {
      const el = document.createElement("script");
      el.src = m.url;
      // A plugin whose UI fails to load must not stop the shell booting;
      // its section simply does not appear, and the failure is visible in
      // the console and /health rather than as a blank page.
      el.onload = resolve;
      el.onerror = () => { console.error(`plugin UI failed to load: ${m.url}`); resolve(); };
      document.head.appendChild(el);
    })));
  } catch (err) {
    console.error("could not fetch plugin UI modules", err);
  }
  ForgeUI.boot();
})();
