# Installing experiment plugins (design note, not yet built)

**Status: proposal for review. Nothing here is implemented.** Written
2026-07-29, after the Phase 3 cutover made plugins genuinely external.

## The goal

"Science as Code": a domain is a repository. A researcher points Forge at a
plugin — a git URL or an uploaded archive — and the platform learns to
investigate that domain: what can be observed, what instruments exist, what
experiments are valid, how evidence is interpreted, what SAGE needs to know.
No pre-boot configuration, no editing the image, no redeploy.

That is the north-star outcome the platform split was for, and the contract
already supports it: a plugin is an installed distribution with a
`forge.plugins` entry point, and the registry isolates failures per plugin.
What is missing is *acquisition* — getting the code onto the box — and that
is where the difficulty lives.

## The hard problem, stated plainly

**Installing a plugin is executing arbitrary code as the Forge process.** A
plugin's `register()` hook runs at startup; its pipeline stages run with the
coordinator's database credentials, its fabric CA key, and its provider
secrets in reach. There is no sandbox in the current architecture, and the
restricted expression parser (`forge_sdk.expressions`) protects *metric
files*, not Python packages.

Two facts make this sharper than it looks:

1. ~~**The default deployment has no authentication.**~~ **Changed
   2026-07-30**: authentication is required by default and `/api/v1/plugins`
   writes already need the `admin` role. When this was written, `FORGE_BIND`
   defaulting to `0.0.0.0` meant an "install this plugin" button was an
   *unauthenticated* remote-code-execution endpoint reachable from the
   network. It is now an authenticated one — a real improvement, and not the
   same thing as safe. The transport is still plain HTTP (limitations #13),
   so a stolen session is a session; and nothing here verifies *what* is
   being installed. See "what is still missing" below.
2. **SAGE runs a model with tools.** If plugin installation were ever a
   tool, prompt-injected text could reach it. It must never be one: it is an
   operator action, categorically outside the model's reach — the same rule
   that keeps `sage-admin` off the research surface.

None of this means don't build it. It means the security design is the
feature, and the UI is the easy part.

### What is still missing (2026-07-30)

Authentication removed the *stated* blocker; these are what remain, and they
are why P-7 is still deliberately unbuilt:

* **No signature verification of a plugin artifact.** Not for an uploaded
  archive, not for a repository URL, and not for the wheel drop that already
  exists in `docker/plugins/` (backlog P-8). Installing is executing; today
  nothing establishes provenance of what gets executed.
* **No source allowlist.** "Point Forge at a repository" needs a policy for
  which repositories, decided by an operator ahead of time rather than at
  the moment of clicking.
* **No answer for schema arriving mid-flight.** A plugin brings its own
  Alembic branch (P-5). Installing one into a *running* stack means running
  migrations under live traffic, against a database other processes hold
  connections to. The safe sequence is not yet designed.

Until these have answers, `pip install` plus a restart is the honest
mechanism: it puts the act, and its timing, in an operator's hands.

## Proposed shape

**Trust model.** Installing a plugin is an *operator* action, at the same
trust level as editing the compose file or the image — never a research
action, never a SAGE tool, never reachable from the MCP surface. The
platform must therefore have real authentication before this ships, which
is currently a gap (limitations: the stack is unauthenticated by default).
That dependency is the point: this feature is what forces authentication to
stop being deferred.

**Sources, in order of increasing risk:**

| source | risk | notes |
|---|---|---|
| pre-installed distribution | none new | today's behavior — the operator installed it |
| local path / wheel already on the host | low | operator already had filesystem access |
| uploaded archive | high | arbitrary code arrives over HTTP |
| git URL | high | plus network fetch and whatever the ref resolves to |

**Staged proposal:**

1. **Visibility first, no installation.** An Admin → Plugins page that shows
   what is installed and its health: manifest fields, contributions,
   status, and the error text of anything disabled. This is pure win, has
   no new attack surface, and is genuinely useful the moment a plugin
   misbehaves. `/api/v1/health` already carries the data.
2. **Operator-supplied sources, explicitly allowlisted.** Installation only
   from sources named in server-side configuration (an allowlist of git
   remotes or a directory the operator controls) — the same
   allowlist-before-input discipline the metric parser and SAGE tool
   registry already use. The UI *selects* from that list; it cannot name a
   new source.
3. **Arbitrary upload, gated.** Only behind authentication, an explicit
   "I understand this executes code" confirmation, an audit record naming
   the operator, and a documented recommendation to run the platform
   non-root in a container. Off by default via an env flag
   (`FORGE_ALLOW_PLUGIN_UPLOAD=1`), like every other deliberate gate here.

**Installation mechanics.** Install into a per-plugin virtualenv or a
plugin directory on the `forgedata` volume (state that must survive a
rebuild — CLAUDE.md's "when you add state, add the volume"), then rebuild
the registry. The registry is already memoized and resettable
(`reset_registry`), and every contribution point already withdraws cleanly
on disable, so a *reload* path is mostly there. A failed install must leave
the previous state intact.

**Verification before trust.** A newly installed plugin should run the SDK
conformance harness (backlog P-2) before being enabled, and its version
recorded in provenance for every run it touches — which the manifest
contract already requires.

## What this does not solve

- **Sandboxing.** Real isolation (subprocess, container, or WASM per
  plugin) is a much larger change. Until then "installing a plugin" means
  "trusting its author with the platform", and the UI must say so in those
  words.
- **Agent hosts.** Worker agents need plugin code too (backlog P-3); a
  UI-installed plugin on the coordinator does not reach the fleet.
- **Supply chain.** Signature verification, pinned refs, and reproducible
  plugin builds are all open.

## Recommendation

Build step 1 (the Plugins admin page) next — it is useful immediately and
carries no new risk. Treat steps 2–3 as gated on authentication landing
first, and track them as backlog **P-7** with this note as the design
input. The alternative — shipping upload-and-execute onto an
unauthenticated default deployment — would be the least defensible thing in
a codebase whose entire posture is "fail loudly, allowlist first, policy
outside the model".
