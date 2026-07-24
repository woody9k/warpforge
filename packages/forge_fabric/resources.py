"""Host inventory collection and schedulable-capacity accounting.

    schedulable = detected − os_reserve − control_plane_reserve
                  − interactive_reserve − Σ(active leases)

The coordinator's lease ledger is authoritative for scheduling; the agent
independently enforces limits on its own processes.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import uuid

import psutil

from forge_fabric.entities import JobLease, LeaseState, Reservations, WorkerHost


def collect_inventory(scratch_path: str = "/tmp") -> dict:
    vm = psutil.virtual_memory()
    disk = shutil.disk_usage(scratch_path)
    inv = {
        "hostname": platform.node(),
        "operating_system": f"{platform.system()} {platform.release()}",
        "architecture": _normalize_arch(platform.machine()),
        "machine_id": uuid.getnode().to_bytes(6, "big").hex(),  # masked in UI
        "cpu": {
            "model": platform.processor() or _cpu_model_linux(),
            "physical_cores": psutil.cpu_count(logical=False) or 0,
            "logical_threads": psutil.cpu_count(logical=True) or 0,
            "utilization_percent": psutil.cpu_percent(interval=0.1),
            # emulated on Windows (psutil warms up from 0); absent → zeros
            "load_average": _load_average(),
        },
        "memory": {
            "total_gb": round(vm.total / 2**30, 2),
            "available_gb": round(vm.available / 2**30, 2),
        },
        "storage": {
            "scratch_path": scratch_path,
            "total_gb": round(disk.total / 2**30, 2),
            "available_gb": round(disk.free / 2**30, 2),
        },
        "gpu": _collect_gpus(),
    }
    return inv


def _load_average() -> list[float]:
    try:
        return list(psutil.getloadavg())
    except (OSError, AttributeError):
        return [0.0, 0.0, 0.0]


def _normalize_arch(machine: str) -> str:
    return {"x86_64": "linux-x86_64", "AMD64": "windows-x86_64",
            "arm64": "darwin-arm64", "aarch64": "linux-arm64"}.get(machine, machine)


def _cpu_model_linux() -> str:
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def _collect_gpus() -> list[dict]:
    """NVIDIA only in v0.3.0; empty list means no schedulable GPU."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,uuid,memory.total,memory.free,"
             "driver_version,utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        if out.returncode != 0:
            return []
        gpus = []
        for line in out.stdout.strip().splitlines():
            name, uuid_, mem_total, mem_free, driver, util, temp = \
                [x.strip() for x in line.split(",")]
            gpus.append({
                "vendor": "nvidia", "model": name, "device_uuid": uuid_,
                "vram_total_gb": round(float(mem_total) / 1024, 2),
                "vram_available_gb": round(float(mem_free) / 1024, 2),
                "driver_version": driver,
                "utilization_percent": float(util),
                "temperature_c": float(temp),
            })
        return gpus
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []


def schedulable_capacity(host: WorkerHost, active_leases: list[JobLease]) -> dict[str, float]:
    """Capacity remaining for new leases on this host."""
    inv = host.inventory
    r = host.reservations
    leased = {"cpu_threads": 0.0, "memory_gb": 0.0, "vram_gb": 0.0, "scratch_gb": 0.0}
    for lease in active_leases:
        if lease.worker_host_id != host.id:
            continue
        if lease.status in (LeaseState.OFFERED, LeaseState.ACCEPTED,
                            LeaseState.ACTIVE, LeaseState.RENEWING):
            for k in leased:
                leased[k] += float(lease.resources.get(k, 0.0))

    cpu = (inv.get("cpu", {}).get("logical_threads", 0)
           - r.os_cpu_threads - r.control_plane_cpu_threads
           - r.interactive_cpu_threads - leased["cpu_threads"])
    mem = (inv.get("memory", {}).get("total_gb", 0.0)
           - r.os_memory_gb - r.control_plane_memory_gb
           - r.interactive_memory_gb - leased["memory_gb"])
    scratch = (inv.get("storage", {}).get("available_gb", 0.0)
               - r.scratch_reserve_gb - leased["scratch_gb"])
    vram = sum(g.get("vram_total_gb", 0.0) for g in inv.get("gpu", [])) \
        - r.interactive_vram_gb - leased["vram_gb"]
    return {
        "cpu_threads": max(0.0, cpu),
        "memory_gb": max(0.0, mem),
        "scratch_gb": max(0.0, scratch),
        "vram_gb": max(0.0, vram),
        "concurrency_free": max(0, host.max_concurrent_jobs - sum(
            1 for lease in active_leases
            if lease.worker_host_id == host.id and lease.status in
            (LeaseState.OFFERED, LeaseState.ACCEPTED, LeaseState.ACTIVE,
             LeaseState.RENEWING))),
    }
