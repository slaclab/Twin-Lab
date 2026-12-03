"""Compare two explicitly selected offline collision bundles in independent viewers."""

from __future__ import annotations

import argparse
import http.client
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .memory import MIB, available_memory_bytes, process_memory_bytes

READY_MARKER = "Press Escape in Meshcat or Ctrl-C here to stop."
PREFLIGHT = """
import sys
from pathlib import Path
import twin_lab
expected = Path(sys.argv[1]).resolve() / "src" / "twin_lab"
if Path(twin_lab.__file__).resolve().parent != expected:
    raise RuntimeError("Python imported twin_lab from a different worktree")
import pydrake.geometry
import twin_lab.collision_viewer
if not hasattr(twin_lab.collision_viewer, "comparison_page"):
    print("Browser identity labels unavailable in this viewer version; "
          "use the printed terminal identities.", file=sys.stderr)
from twin_lab.cad_catalog import read_revision, resolve_revision_runtime
record = read_revision(sys.argv[2])
if record["revision_id"] != sys.argv[2]:
    raise ValueError("Full CAD revision ID required")
root = resolve_revision_runtime(sys.argv[2], bundle_id=sys.argv[3], offline=True)
print("Verified offline runtime:", root, flush=True)
"""


@dataclass(frozen=True)
class Side:
    name: str
    worktree: Path
    python: Path
    revision: str
    bundle: str
    port: int
    software: str

    def environment(self) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("PYTHONHOME", None)
        env["PYTHONPATH"] = str(self.worktree / "src")
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["TWIN_LAB_NO_BROWSER"] = "1"
        env["TWIN_LAB_COMPARISON_SIDE"] = self.name
        env["TWIN_LAB_COMPARISON_SOFTWARE"] = self.software
        return env

    def preflight_command(self) -> list[str]:
        return [str(self.python), "-u", "-c", PREFLIGHT, str(self.worktree),
                self.revision, self.bundle]

    def viewer_command(self) -> list[str]:
        return [str(self.python), "-u", "-m", "twin_lab.collision_viewer",
                "--revision", self.revision, "--bundle", self.bundle,
                "--offline", "--port", str(self.port)]


def _git(worktree: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(worktree), *args], capture_output=True, text=True, timeout=15,
        check=True,
    )
    return result.stdout.strip()


def _side(name: str, worktree: str, python: str, revision: str, bundle: str,
          port: int) -> Side:
    root = Path(worktree).expanduser().resolve()
    executable = Path(os.path.abspath(os.path.expanduser(python)))
    if not root.is_dir() or not (root / "src" / "twin_lab").is_dir():
        raise ValueError(f"{name}: not a Twin Lab worktree: {root}")
    if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError(f"{name}: specify the worktree root")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError(f"{name}: interpreter is missing or not executable: {executable}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*-[a-f0-9]{64}", revision):
        raise ValueError(f"{name}: use the full CAD revision ID including its 64-digit hash")
    if not re.fullmatch(r"[a-f0-9]{64}", bundle):
        raise ValueError(f"{name}: use the exact 64-digit bundle ID")
    if not 1 <= port <= 65535:
        raise ValueError(f"{name}: port must be between 1 and 65535")
    commit = _git(root, "rev-parse", "HEAD")
    dirty = bool(_git(root, "status", "--porcelain", "--untracked-files=no"))
    return Side(name, root, executable, revision, bundle, port,
                commit + (" (tracked changes present)" if dirty else ""))


def _check_port(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("0.0.0.0", port))
        except OSError as error:
            raise ValueError(f"Port {port} is unavailable: {error}") from error


def _responsive(port: int) -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/")
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _preflight(side: Side, timeout: float) -> None:
    process = subprocess.Popen(side.preflight_command(), cwd=side.worktree,
                               env=side.environment(), stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        process.kill()
        process.communicate()
        raise ValueError(f"{side.name}: offline preflight timed out after {timeout:g}s") from error
    except BaseException:
        process.kill()
        process.communicate()
        raise
    if process.returncode:
        detail = (stderr or stdout).strip()
        raise ValueError(f"{side.name}: offline preflight failed:\n{detail}")
    if stderr.strip():
        print(f"{side.name}: preflight notes:\n{stderr.strip()}", file=sys.stderr, flush=True)
    print(f"{side.name}: offline preflight OK\n{stdout.strip()}", flush=True)


def _stop(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        if process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 5
    for process in processes:
        if process.poll() is None:
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                process.wait()


def _check_memory(reserve_mib: int, *, expected_bytes: int = 0) -> None:
    if reserve_mib == 0:
        return
    available = available_memory_bytes()
    if available is None:
        raise ValueError(
            "Memory guard requires Linux /proc; use a supported host or explicitly disable "
            "the guard with --min-available-memory-mib 0 (unprotected)"
        )
    required = reserve_mib * MIB + expected_bytes
    if available < required:
        raise ValueError(
            f"Insufficient RAM: {available / MIB:.0f} MiB available; "
            f"need {reserve_mib} MiB headroom"
            + (f" plus {expected_bytes / MIB:.0f} MiB estimated for the next viewer"
               if expected_bytes else "")
            + ". Stopping owned viewers to protect the host; see logs. "
            "Use a host with more RAM or close other applications. "
            "Collision detection has not been reduced or disabled."
        )


def _wait_ready(side: Side, process: subprocess.Popen, prior: list[subprocess.Popen],
                log: Path, timeout: float, reserve_mib: int = 2048) -> None:
    deadline = time.monotonic() + timeout
    marker = False
    tail = ""
    with log.open(encoding="utf-8", errors="replace") as stream:
        while time.monotonic() < deadline:
            text = tail + stream.read()
            marker |= READY_MARKER in text
            tail = text[-len(READY_MARKER):]
            for other in [*prior, process]:
                if other.poll() is not None:
                    raise ValueError(
                        f"Viewer PID {other.pid} exited ({other.returncode}); see logs"
                    )
            _check_memory(reserve_mib)
            if marker and _responsive(side.port):
                print(f"{side.name}: READY http://localhost:{side.port}/", flush=True)
                return
            time.sleep(0.1)
    raise ValueError(f"{side.name}: readiness timed out after {timeout:g}s; see {log}")


def _positive(value: str) -> float:
    result = float(value)
    if not 0 < result <= 86400:
        raise argparse.ArgumentTypeError("must be greater than 0 and at most 86400 seconds")
    return result


def _memory_reserve(value: str) -> int:
    result = int(value)
    if result < 0:
        raise argparse.ArgumentTypeError("must be nonnegative (0 explicitly disables protection)")
    return result


def _interrupt(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    cad = modes.add_parser("cad", help="Compare CAD/bundles with one software worktree")
    cad.add_argument("--worktree", required=True)
    cad.add_argument("--python", required=True)
    software = modes.add_parser("software", help="Compare software in separate worktrees")
    for name in ("left", "right"):
        software.add_argument(f"--{name}-worktree", required=True)
        software.add_argument(f"--{name}-python", required=True)
    for sub in (cad, software):
        for name in ("left", "right"):
            sub.add_argument(f"--{name}-revision", required=True)
            sub.add_argument(f"--{name}-bundle", required=True)
            sub.add_argument(f"--{name}-port", type=int, required=True)
        sub.add_argument("--log-dir", type=Path, required=True,
                         help="Existing directory for separate new viewer logs")
        sub.add_argument("--preflight-timeout", type=_positive, default=600)
        sub.add_argument("--startup-timeout", type=_positive, default=600)
        sub.add_argument("--min-available-memory-mib", type=_memory_reserve, default=2048,
                         help="Keep this much available RAM; 0 disables the memory guard")
        sub.add_argument("--plan", action="store_true",
                         help="Verify both sides and ports but do not start viewers")
    args = parser.parse_args(argv)
    processes: list[subprocess.Popen] = []
    old_handler = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _interrupt)
    try:
        sides = []
        for name in ("left", "right"):
            root = args.worktree if args.mode == "cad" else getattr(args, f"{name}_worktree")
            python = args.python if args.mode == "cad" else getattr(args, f"{name}_python")
            sides.append(_side(name, root, python, getattr(args, f"{name}_revision"),
                               getattr(args, f"{name}_bundle"), getattr(args, f"{name}_port")))
        if args.mode == "software" and (
            sides[0].worktree == sides[1].worktree or sides[0].python == sides[1].python
        ):
            raise ValueError(
                "Software comparison requires separate worktrees and interpreter paths"
            )
        if sides[0].port == sides[1].port:
            raise ValueError("Choose two different ports")
        if not args.log_dir.is_dir():
            raise ValueError("Log directory must already exist")
        for side in sides:
            print(f"{side.name}: software {side.software}\n  worktree: {side.worktree}"
                  f"\n  interpreter: {side.python}\n  CAD: {side.revision}"
                  f"\n  bundle: {side.bundle}\n  port: {side.port}"
                  f"\n  command: {shlex.join(side.viewer_command())}", flush=True)
            _check_port(side.port)
        failures = []
        for side in sides:
            try:
                _preflight(side, args.preflight_timeout)
            except ValueError as error:
                failures.append(str(error))
        if failures:
            raise ValueError("\n".join(failures))
        if args.min_available_memory_mib == 0:
            print("WARNING: memory guard explicitly disabled.", file=sys.stderr, flush=True)
        else:
            print(f"Memory guard: keeping {args.min_available_memory_mib} MiB available.",
                  flush=True)
        _check_memory(args.min_available_memory_mib)
        if args.plan:
            print("Plan complete: no viewers started. "
                  + ("Memory checked for current headroom only; "
                     if args.min_available_memory_mib else "Memory guard disabled; ")
                  + "model size is not known until loading.", flush=True)
            return 0
        run_id = uuid.uuid4().hex
        for side in sides:
            _check_port(side.port)
            expected = 0
            if processes and args.min_available_memory_mib:
                # The second revision may be larger, so admission is only an estimate.
                # Continue monitoring actual headroom throughout both viewers' lifetimes.
                _, peak = process_memory_bytes(processes[0].pid)
                expected = peak * 5 // 4
            _check_memory(args.min_available_memory_mib, expected_bytes=expected)
            log = args.log_dir / f"comparison-{run_id}-{side.name}.log"
            with log.open("x", encoding="utf-8") as output:
                process = subprocess.Popen(side.viewer_command(), cwd=side.worktree,
                                           env=side.environment(), stdout=output,
                                           stderr=subprocess.STDOUT)
            prior = processes[:]
            processes.append(process)
            print(f"{side.name}: starting PID {process.pid}; log: {log}", flush=True)
            _wait_ready(side, process, prior, log, args.startup_timeout,
                        args.min_available_memory_mib)
        print("Both viewers ready. Stop either viewer or press Ctrl-C to end comparison.",
              flush=True)
        while all(process.poll() is None for process in processes):
            _check_memory(args.min_available_memory_mib)
            time.sleep(0.2)
        print("A viewer exited; stopping the other.", flush=True)
        return 1 if any(process.returncode not in (None, 0) for process in processes) else 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Comparison: {error}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print("\nStopping comparison.", flush=True)
        return 0
    finally:
        _stop(processes)
        signal.signal(signal.SIGTERM, old_handler)


if __name__ == "__main__":
    sys.exit(main())
