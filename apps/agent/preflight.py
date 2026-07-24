"""Agent-host eligibility preflight.

Interactive readiness report (build-spec §8): detect the host, check it
against the minimum agent requirements, verify the coordinator is
reachable, and report ✓/✗ line by line. Exit 0 = eligible, 3 = not
eligible, 2 = usage error. Never modifies the host.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys

MINIMUMS = {
    "python": (3, 12),
    "cpu_threads": 2,
    "memory_gb": 2.0,
    "scratch_free_gb": 5.0,
}
SUPPORTED_ARCHES = {"linux-x86_64", "linux-arm64", "darwin-arm64", "windows-x86_64"}


def run_preflight(coordinator: str | None, scratch: str = "/tmp") -> tuple[bool, list[dict]]:
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str, hard: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "hard": hard})

    v = sys.version_info
    check("python_version", (v.major, v.minor) >= MINIMUMS["python"],
          f"Python {v.major}.{v.minor}.{v.micro} (need ≥ "
          f"{MINIMUMS['python'][0]}.{MINIMUMS['python'][1]})")

    try:
        from forge_fabric.resources import collect_inventory
        inv = collect_inventory(scratch)
    except Exception as exc:
        check("inventory", False, f"inventory collection failed: {exc}")
        return False, checks

    check("architecture", inv["architecture"] in SUPPORTED_ARCHES,
          f"{inv['architecture']} (supported: {', '.join(sorted(SUPPORTED_ARCHES))})")
    check("cpu_threads", inv["cpu"]["logical_threads"] >= MINIMUMS["cpu_threads"],
          f"{inv['cpu']['logical_threads']} logical threads "
          f"(need ≥ {MINIMUMS['cpu_threads']})")
    check("memory", inv["memory"]["total_gb"] >= MINIMUMS["memory_gb"],
          f"{inv['memory']['total_gb']} GB total (need ≥ {MINIMUMS['memory_gb']} GB)")
    check("scratch", inv["storage"]["available_gb"] >= MINIMUMS["scratch_free_gb"],
          f"{inv['storage']['available_gb']} GB free at {scratch} "
          f"(need ≥ {MINIMUMS['scratch_free_gb']} GB)")
    gpus = inv.get("gpu", [])
    check("gpu", True,
          ", ".join(f"{g['model']} ({g['vram_total_gb']} GB)" for g in gpus)
          or "none detected (CPU worker; CUDA capability requires F-5)", hard=False)
    daemon_tool = {"Windows": ("schtasks", "Scheduled Task daemonization"),
                   "Darwin": ("launchctl", "launchd daemonization")}.get(
        platform.system(), ("systemctl", "systemd daemonization"))
    for tool, why, hard in (("tar", "bundle extraction", True),
                            (daemon_tool[0], daemon_tool[1], False)):
        present = shutil.which(tool) is not None
        check(tool, present, "available" if present else f"missing ({why})", hard=hard)

    if coordinator:
        try:
            import httpx
            r = httpx.get(f"{coordinator.rstrip('/')}/api/v1/health", timeout=10)
            body = r.json()
            check("coordinator", r.status_code == 200 and body.get("status") in ("ok", "degraded"),
                  f"{coordinator} → {r.status_code} ({body.get('status')}, "
                  f"version {body.get('version')})")
        except Exception as exc:
            check("coordinator", False, f"{coordinator} unreachable: {exc}")
    else:
        check("coordinator", False, "no coordinator URL provided", hard=True)

    eligible = all(c["ok"] for c in checks if c["hard"])
    return eligible, checks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--coordinator", required=False)
    ap.add_argument("--scratch", default="/tmp")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    eligible, checks = run_preflight(args.coordinator, args.scratch)
    if args.json:
        print(json.dumps({"eligible": eligible, "checks": checks}, indent=2))
    else:
        print("Warp Forge agent preflight")
        print("-" * 46)
        for c in checks:
            mark = "✓" if c["ok"] else ("✗" if c["hard"] else "•")
            print(f" {mark} {c['name']:14} {c['detail']}")
        print("-" * 46)
        print(f" host is {'ELIGIBLE' if eligible else 'NOT eligible'} as a worker")
    return 0 if eligible else 3


if __name__ == "__main__":
    raise SystemExit(main())
