"""Linux memory headroom and opt-in viewer allocation diagnostics."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

MIB = 1024 * 1024
PROC = Path("/proc")
CGROUP_ROOT = Path("/sys/fs/cgroup")


def available_memory_bytes() -> int | None:
    """Return available RAM, bounded by a cgroup v2 limit when present."""
    if sys.platform != "linux":
        return None
    fields = {
        key: value.strip()
        for key, value in (
            line.split(":", 1) for line in (PROC / "meminfo").read_text().splitlines()
        )
    }
    available = int(fields["MemAvailable"].split()[0]) * 1024
    # Check every ancestor: a parent cgroup can impose the effective memory limit.
    for line in (PROC / "self/cgroup").read_text().splitlines():
        if not line.startswith("0::"):
            continue
        root = CGROUP_ROOT
        group = root / line.removeprefix("0::").lstrip("/")
        if ".." in group.parts:
            raise ValueError(f"Cannot resolve cgroup memory limits: {line}")
        for directory in (group, *group.parents):
            if directory == root.parent:
                break
            limit_path = directory / "memory.max"
            if not limit_path.exists():
                continue
            limit = limit_path.read_text().strip()
            if limit != "max":
                used = int((directory / "memory.current").read_text())
                available = min(available, max(0, int(limit) - used))
    return available


def process_memory_bytes(pid: int) -> tuple[int, int]:
    """Read resident and high-water memory for a live Linux process."""
    fields = dict(
        line.split(":", 1)
        for line in (PROC / str(pid) / "status").read_text().splitlines()
        if ":" in line
    )
    if "VmRSS" not in fields or "VmHWM" not in fields:
        raise ValueError(f"Cannot measure viewer PID {pid}; it may have exited. See viewer logs.")
    return int(fields["VmRSS"].split()[0]) * 1024, int(fields["VmHWM"].split()[0]) * 1024


def report_memory(phase: str) -> None:
    """Emit machine-readable phase samples only when explicitly requested."""
    if os.environ.get("TWIN_LAB_MEMORY_PROFILE") != "1":
        return
    if sys.platform != "linux":
        print(f"Memory profile: {phase}: /proc measurements unavailable.", flush=True)
        return
    rss, peak = process_memory_bytes(os.getpid())
    available = available_memory_bytes()
    print("Memory profile: " + json.dumps({
        "phase": phase,
        "monotonic_s": round(time.monotonic(), 3),
        "rss_mib": round(rss / MIB, 1),
        "peak_mib": round(peak / MIB, 1),
        "available_mib": round(available / MIB, 1) if available is not None else None,
    }), flush=True)
