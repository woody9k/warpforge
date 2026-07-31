"use strict";
// Loaded last: core views have registered. Two ways into a booted app — this
// path (a page load with a valid session) and the login gate's submit
// handler — and both go through loadPluginModules() in shell.js, so neither
// can boot a shell that is missing its plugin sections.
(async () => {
  wireAuth();
  // Nothing is fetched — not even the plugin module list — until we know
  // the viewer is entitled to it.
  if (!await requireSession()) return;
  await loadPluginModules();
  ForgeUI.boot();
})();
