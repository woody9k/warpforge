# Bundled experiment plugins

Wheels dropped in this directory are installed into the image at build
time, which is how a compose stack gets its domains. The platform image
ships no physics on its own (see `docs/limitations.md` P9).

Build the experiments wheel from a sibling checkout and drop it here:

```bash
scripts/forge-plugins.sh ../forge-experiments   # builds + copies the wheel
scripts/forge-up.sh --build                     # image picks it up
```

Or by hand:

```bash
python -m pip wheel --no-deps -w docker/plugins ../forge-experiments
```

Notes:

* **The build fails loudly if a wheel here cannot be installed.** An empty
  directory is fine and means "platform only" — the build says so.
* Plugin dependencies are resolved at build time, so a plugin brings its own
  science stack (SymPy, SciPy, JSON Schema…) rather than the platform
  carrying them for it.
* Wheels are deliberately *not* committed: they are build inputs, and a
  stale one in git would silently pin a domain version. `.gitignore` keeps
  them out.
